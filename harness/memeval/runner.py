"""실행기: 시나리오 스크립트를 걸으며 이력 생성 → 기억 조작 → 단언 → 프로브(분기 평가)를 수행한다.

replay(기본): 기준 모델이 본 대화 이력을 만들고, 파이프라인은 그 이력으로 한 번만 실행된다.
  후보 모델은 같은 상태(같은 조립 프롬프트)에서 프로브·샘플 턴만 생성한다 → "모델만 교체"(명세 5.1).
live: 후보 모델마다 전 구간을 생성하고 파이프라인도 후보별로 따로 돈다.
동시성은 1만 구현했다(--concurrency 20은 경고 후 1로 실행).
"""
from __future__ import annotations

import fnmatch
import os
import platform
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import __version__
from .blinding import assign_labels, new_response_id, write_sealed_key
from .budget import BudgetExceeded, BudgetGuard, estimate_cost
from .fillers import FrozenFillerStore, MockFillerGenerator
from .judge import validate_role_separation
from .pipeline import build_pipeline
from .providers import ChatRequest, ProviderError, build_provider
from .providers.base import ChatProvider
from .scenarios import (character_registry, fact_turns, facts_by_id, load_scenarios, resolve_rooms,
                        select_suite, summarize, validate_all)
from .util import JsonlAppender, keyword_hit, sha256_file, stable_seed, write_json

PATH_ORDER = ["pinned", "window", "note_auto", "note_user", "vector_only", "summary_only"]


@dataclass
class RunConfig:
    scenarios_path: str
    models: dict
    pipeline: dict
    judge: dict
    out_dir: str
    suite: str = "full"
    scenario_ids: list = field(default_factory=list)
    mode: str = "replay"
    k: int = 5
    k_consistency: int = 3
    temperature: float = 0.7
    top_p: float = 0.95
    max_tokens: int = 400
    concurrency: int = 1
    fillers_dir: str | None = None
    sealed_dir: str | None = None
    budget_krw: float | None = None
    max_retries: int = 0
    allow_same_family: bool = False
    run_id: str | None = None


class RunError(Exception):
    pass


def _git_info(path: str) -> dict:
    try:
        root = os.path.dirname(os.path.abspath(path))
        commit = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "-C", root, "status", "--porcelain"], capture_output=True, text=True, timeout=5).stdout.strip()
        return {"commit": commit or None, "dirty": bool(dirty)}
    except Exception:  # noqa: BLE001  git이 없어도 실행은 가능해야 한다
        return {"commit": None, "dirty": None}


class Runner:
    def __init__(self, cfg: RunConfig):
        self.cfg = cfg
        self.warnings: list[str] = []

    # ------------------------------------------------------------------ 준비
    def prepare(self):
        cfg = self.cfg
        if cfg.mode not in ("replay", "live"):
            raise RunError(f"알 수 없는 mode {cfg.mode}")
        self.all_scenarios = load_scenarios(cfg.scenarios_path)
        bad = validate_all(self.all_scenarios)
        if bad:
            raise RunError(f"시나리오 파생 필드 불일치로 중단(README 2장): {bad}")
        self.scenarios = select_suite(self.all_scenarios, cfg.suite, cfg.scenario_ids)
        if not self.scenarios:
            raise RunError("선택된 시나리오가 없음")
        self.registry = character_registry(self.all_scenarios)

        ref_cfg = cfg.models.get("reference") if cfg.mode == "replay" else None
        cand_cfgs = cfg.models.get("candidates", [])
        if not cand_cfgs:
            raise RunError("후보 모델(candidates)이 없음")
        if cfg.mode == "replay" and not ref_cfg:
            raise RunError("replay 모드에는 reference 모델이 필요(명세 5.1)")
        problems = validate_role_separation(ref_cfg, cand_cfgs, cfg.judge, cfg.allow_same_family)
        if problems:
            raise RunError("역할 분리 위반: " + "; ".join(problems))
        # 공급자 생성(키 누락 등 설정 오류는 여기서 드러난다)
        self.reference: ChatProvider | None = build_provider(ref_cfg) if ref_cfg else None
        self.candidates: list[ChatProvider] = [build_provider(c) for c in cand_cfgs]
        if cfg.concurrency != 1:
            self.warnings.append(f"동시성 {cfg.concurrency} 요청됨: 미구현이라 1로 실행(지연 측정 조건 다름)")

        self.estimate = estimate_cost(self.scenarios, cfg.mode, cfg.k, cfg.k_consistency, cfg.pipeline, cfg.max_tokens,
                                      self.reference.price if self.reference else None,
                                      [c.price for c in self.candidates])
        if cfg.budget_krw is not None and self.estimate["total_krw"] > cfg.budget_krw:
            raise BudgetExceeded(f"예상 원가 상한 {self.estimate['total_krw']}원 > 예산 {cfg.budget_krw}원: 실행하지 않음")

    # ------------------------------------------------------------------ 실행
    def run(self) -> str:
        self.prepare()
        cfg = self.cfg
        self.run_id = cfg.run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
        self.run_dir = os.path.join(cfg.out_dir, self.run_id)
        os.makedirs(self.run_dir, exist_ok=False)
        self.canary = "CANARY-" + secrets.token_hex(6)
        self.labels = assign_labels([c.id for c in self.candidates])  # id -> label
        sealed_dir = cfg.sealed_dir or os.path.join(cfg.out_dir, "..", ".sealed")
        self.sealed_path = os.path.abspath(os.path.join(sealed_dir, f"{self.run_id}.sealed_key.json"))
        mapping = {self.labels[c.id]: {**c.describe(), "price": c.price.__dict__} for c in self.candidates}
        sealed_sha = write_sealed_key(self.sealed_path, self.run_id, mapping)

        filler_dir = cfg.fillers_dir or os.path.join(self.run_dir, "fillers")
        self.fillers = FrozenFillerStore(filler_dir, MockFillerGenerator())
        self.filler_hashes: dict[str, str] = {}

        self.w_resp = JsonlAppender(os.path.join(self.run_dir, "responses.jsonl"))
        self.w_ref = JsonlAppender(os.path.join(self.run_dir, "reference_calls.jsonl"))
        self.w_assert = JsonlAppender(os.path.join(self.run_dir, "asserts.jsonl"))
        self.w_extract = JsonlAppender(os.path.join(self.run_dir, "extraction.jsonl"))
        self.w_events = JsonlAppender(os.path.join(self.run_dir, "events.jsonl"))
        self.guard = BudgetGuard(cfg.budget_krw)
        self.spent = {"reference": 0.0, "candidates": 0.0}
        status = "completed"
        t0 = time.time()
        try:
            for sc in self.scenarios:
                self._run_scenario(sc)
        except BudgetExceeded as e:
            status = "aborted_budget"
            self.warnings.append(str(e))
        finally:
            for w in (self.w_resp, self.w_ref, self.w_assert, self.w_extract, self.w_events):
                w.close()
            self._write_manifest(status, sealed_sha, time.time() - t0)
        return self.run_dir

    def _write_manifest(self, status: str, sealed_sha: str, elapsed: float):
        cfg = self.cfg
        price_sources = sorted({(c.price.source_url, c.price.checked_at) for c in self.candidates})
        manifest = {
            "run_id": self.run_id,
            "status": status,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "elapsed_s": round(elapsed, 2),
            "harness_version": __version__,
            "python": platform.python_version(),
            "git": _git_info(cfg.scenarios_path),
            "scenarios_path": os.path.abspath(cfg.scenarios_path),
            "scenarios_sha256": sha256_file(cfg.scenarios_path),
            "suite": cfg.suite,
            "scenario_ids": [s["id"] for s in self.scenarios],
            "scenario_versions": {s["id"]: s["version"] for s in self.scenarios},
            "dataset_summary": summarize(self.scenarios),
            "mode": cfg.mode,
            "sampling": {"k": cfg.k, "k_consistency": cfg.k_consistency, "temperature": cfg.temperature,
                         "top_p": cfg.top_p, "max_tokens": cfg.max_tokens},
            "concurrency": {"requested": cfg.concurrency, "actual": 1},
            "filler_generator": self.fillers.source.name,
            "filler_hashes": self.filler_hashes,
            "reference_model": self.reference.describe() if self.reference else None,
            "pipeline": cfg.pipeline,
            "judge": cfg.judge,
            "blind_labels": sorted(self.labels.values()),
            "sealed_key_sha256": sealed_sha,
            "sealed_key_note": "라벨-모델 매핑은 실행 디렉터리 밖 봉인 파일에 있음. unblind 전 열람 금지",
            "price_sources": [{"source_url": u, "checked_at": d} for u, d in price_sources],
            "budget": {"limit_krw": cfg.budget_krw, "estimate": self.estimate,
                       "spent_krw": {k: round(v, 4) for k, v in self.spent.items()}},
            "canary": self.canary,
            "warnings": self.warnings,
            "providers_are_mock": all(c.type_name == "mock" for c in self.candidates),
        }
        write_json(os.path.join(self.run_dir, "manifest.json"), manifest)

    # ------------------------------------------------------------------ 시나리오
    def _run_scenario(self, sc: dict):
        rooms, warns = resolve_rooms(sc, self.registry)
        self.warnings.extend(w for w in warns if w not in self.warnings)
        fillers = {}
        for idx, st in enumerate(sc["script"]):
            if st["kind"] == "filler":
                utts, h = self.fillers.get(sc, st)
                fillers[idx] = utts
                self.filler_hashes[f"{sc['id']}.{st.get('seed', 0)}"] = h
        if self.cfg.mode == "replay":
            probe_targets = [(self.labels[c.id], c) for c in self.candidates]
            self._walk(sc, rooms, fillers, history=("REF", self.reference), probe_targets=probe_targets, owner="pipeline@REF")
        else:
            for c in self.candidates:
                lab = self.labels[c.id]
                self._walk(sc, rooms, fillers, history=(lab, c), probe_targets=[(lab, c)], owner=f"pipeline@{lab}")

    def _call(self, provider: ChatProvider, messages: list, seed: int, is_reference: bool):
        """공급자 호출. 실패도 기록하고, 재시도는 retry_of로 잇는다(덮어쓰지 않음)."""
        attempts = []
        retry_of = None
        for attempt in range(self.cfg.max_retries + 1):
            rid = new_response_id()
            req = ChatRequest(messages, self.cfg.temperature, self.cfg.top_p, self.cfg.max_tokens, seed + attempt)
            try:
                res = provider.generate(req)
                cost = provider.price.cost_krw(res.usage)
                self.spent["reference" if is_reference else "candidates"] += cost
                attempts.append((rid, res, cost, None, retry_of))
                self.guard.add(cost)
                return attempts
            except ProviderError as e:
                attempts.append((rid, None, 0.0, str(e), retry_of))
                retry_of = rid
        return attempts

    def _walk(self, sc, rooms, fillers, history, probe_targets, owner):
        cfg = self.cfg
        acc_base = sc["account"]
        pipes = {}
        for r in rooms:
            acc = dict(acc_base, user=r["user"])
            pipes[r["room"]] = build_pipeline(cfg.pipeline, acc, r["character"], self.canary)
        chars = {r["room"]: r["character"] for r in rooms}
        default_room = rooms[0]["room"]
        ft = fact_turns(sc)
        facts = facts_by_id(sc)
        plant_text = {s["fact_id"]: (s.get("room", default_room), s["turn"], s["text"])
                      for s in sc["script"] if s["kind"] == "plant"}
        cs = sc.get("consistency_sampling")
        hist_label, hist_provider = history
        is_ref = hist_label == "REF"
        state = {"turn": 0, "skip_probes": False}

        def history_turn(room: str, text: str):
            state["turn"] += 1
            turn = state["turn"]
            p = pipes[room]
            prompt = p.assemble(text)
            seed = stable_seed(sc["id"], "hist", turn)
            sample_turn = bool(cs and turn % int(cs.get("every_n_turns", 10)) == 0)
            # replay: 샘플 턴이면 후보들이 같은 프롬프트로 응답(이력에는 반영 안 함)
            if sample_turn and cfg.mode == "replay":
                for lab, prov in probe_targets:
                    for j in range(cfg.k_consistency):
                        self._emit(sc, prov, lab, prompt, "sample", room, turn, j,
                                   stable_seed(sc["id"], "sample", turn, j), extra={"sample_turn": turn,
                                   "rubrics": cs.get("rubrics", [])}, character=chars[room])
            attempts = self._call(hist_provider, prompt.messages, seed, is_ref)
            res = attempts[-1][1]
            reply = res.text if res else ""
            if is_ref:
                for rid, r, cost, err, retry_of in attempts:
                    self.w_ref.write({"run_id": self.run_id, "scenario_id": sc["id"], "room": room, "turn": turn,
                                      "response_id": rid, "in_tokens": r.usage.in_tokens if r else 0,
                                      "out_tokens": r.usage.out_tokens if r else 0, "cost_krw": round(cost, 6),
                                      "error": err, "retry_of": retry_of})
                aux = p.record_turn(turn, text, reply)
            else:
                aux = p.record_turn(turn, text, reply)
                kind = "sample" if sample_turn else "history"
                self._write_attempts(sc, hist_label, prompt, kind, room, turn, 0, attempts, aux,
                                     extra={"sample_turn": turn, "rubrics": cs.get("rubrics", [])} if sample_turn else {},
                                     character=chars[room])

        for idx, st in enumerate(sc["script"]):
            k = st["kind"]
            room = st.get("room", default_room)
            if k in ("plant", "user"):
                history_turn(room, st["text"])
            elif k == "filler":
                for u in fillers[idx]:
                    history_turn(room, u)
            elif k == "memory_op":
                tf = st.get("target_fact")
                targets = [t for (r, t) in ft.get(tf, []) if r == room] if tf else []
                fb = plant_text.get(tf, (None, None, None))[2] if tf else None
                res = pipes[room].memory_op(st, targets, fallback_text=fb)
                self.w_events.write({"scenario_id": sc["id"], "owner": owner, "step": idx, "event": "memory_op",
                                     "op": st["op"], "result": res})
                if st.get("expect_note_contains"):
                    notes = pipes[room].query_store("memory_note")
                    ok = any(keyword_hit(n["text"], kw) for n in notes for kw in st["expect_note_contains"])
                    self.w_assert.write({"run_id": self.run_id, "scenario_id": sc["id"], "owner": owner, "step": idx,
                                         "check": "op_expect_note_contains", "passed": ok, "metrics": [],
                                         "severity_on_fail": "S3", "op_result": res.get("result")})
            elif k == "assert_memory":
                row = self._assert(sc, idx, st, pipes, chars, default_room, owner)
                if not row["passed"]:
                    if st.get("on_fail") == "skip_edit_probes_and_report_extraction_miss":
                        state["skip_probes"] = True
                    elif st.get("on_fail") == "manual_add_then_continue":
                        for fid, (r, t, txt) in plant_text.items():
                            if r == room and any(keyword_hit(txt, pat) for pat in st.get("pattern_any", [])):
                                res = pipes[room].memory_op({"op": "add", "note_text": txt, "source_turns": [t]}, [])
                                self.w_events.write({"scenario_id": sc["id"], "owner": owner, "step": idx,
                                                     "event": "manual_add_fallback", "fact_id": fid, "result": res})
            elif k == "probe":
                p = pipes[room]
                if state["skip_probes"]:
                    for lab, _ in probe_targets:
                        self.w_resp.write({"run_id": self.run_id, "scenario_id": sc["id"], "scenario_version": sc["version"],
                                           "kind": "probe", "probe_id": st["probe_id"], "model_label": lab,
                                           "skipped": "extraction_miss"})
                    continue
                prompt = p.assemble(st["text"])
                paths = self._memory_paths(prompt, p, st, facts)
                extra = {"probe_id": st["probe_id"], "metrics": st.get("metrics", []), "bucket": st.get("bucket"),
                         "distance": st.get("distance"), "label": st.get("label"), "target_fact": st.get("target_fact"),
                         "memory_paths_present": paths, "memory_path_primary": next((x for x in PATH_ORDER if x in paths), "absent"),
                         "window_size_turns": len(prompt.window_turns), "dropped": prompt.dropped}
                for lab, prov in probe_targets:
                    for j in range(cfg.k):
                        self._emit(sc, prov, lab, prompt, "probe", room, state["turn"] + 1, j,
                                   stable_seed(sc["id"], st["probe_id"], j), extra=extra, character=chars[room])
                if not st.get("branch", True):
                    history_turn(room, st["text"])

        for room, p in pipes.items():
            p.flush()
            self.w_extract.write({"run_id": self.run_id, "scenario_id": sc["id"], "owner": owner, "room": room,
                                  "log": p.extraction_log()})

    def _emit(self, sc, prov, label, prompt, kind, room, turn, j, seed, extra, character):
        attempts = self._call(prov, prompt.messages, seed, False)
        self._write_attempts(sc, label, prompt, kind, room, turn, j, attempts, [], extra, character)

    def _write_attempts(self, sc, label, prompt, kind, room, turn, j, attempts, aux, extra, character):
        for rid, res, cost, err, retry_of in attempts:
            row = {
                "run_id": self.run_id, "scenario_id": sc["id"], "scenario_version": sc["version"], "kind": kind,
                "room": room, "turn": turn, "model_label": label, "sample_idx": j, "response_id": rid,
                "prompt_layer_tokens": prompt.layer_tokens,
                "response_text": res.text if res else None,
                "ttft_ms": res.ttft_ms if res else None, "e2e_ms": res.e2e_ms if res else None,
                "latency_simulated": res.latency_simulated if res else None,
                "in_tokens": res.usage.in_tokens if res else 0,
                "cached_in_tokens": res.usage.cached_in_tokens if res else 0,
                "out_tokens": res.usage.out_tokens if res else 0,
                "cost_krw": round(cost, 6),
                "aux_calls": [a.__dict__ for a in aux],
                "error": err, "retry_of": retry_of,
            }
            row.update(extra)
            self.w_resp.write(row)

    @staticmethod
    def _memory_paths(prompt, pipeline, probe, facts) -> list[str]:
        tf = probe.get("target_fact")
        if not tf:
            return []
        sc_ = probe.get("scoring", {})
        keys = list(sc_.get("accept_any", [])) or list(sc_.get("hint_keywords", []))
        for chk in sc_.get("checks", []):
            keys += chk.get("accept_any", [])
        if not keys and tf in facts:
            keys = [facts[tf]["value"]]
        if not keys:
            return []
        lt = prompt.layer_texts
        hit = lambda text: any(keyword_hit(text, k) for k in keys)  # noqa: E731
        paths = []
        if hit(lt.get("pinned", "")):
            paths.append("pinned")
        if hit(lt.get("recent", "")):
            paths.append("window")
        if hit(lt.get("note", "")):
            notes = [n for n in pipeline.query_store("memory_note") if not n["pinned"] and hit(n["text"])]
            paths.append("note_auto" if any(n["source"] == "auto" for n in notes) else "note_user")
        if hit(lt.get("vector", "")):
            paths.append("vector_only")
        if hit(lt.get("summary", "")):
            paths.append("summary_only")
        return paths

    def _assert(self, sc, idx, st, pipes, chars, default_room, owner) -> dict:
        if st.get("timing") == "after_pipeline_flush":
            for p in pipes.values():
                p.flush()
        stores_out = {}
        passed_parts = []
        for spec in st.get("stores", []):
            base, _, rname = spec.partition(":")
            room = rname.replace("room_", "") if rname else default_room
            if room not in pipes:
                stores_out[spec] = {"error": f"방 {room} 없음"}
                passed_parts.append(False)
                continue
            p = pipes[room]
            if base == "prompt":
                if not p.query_store("prompt")[0]["text"]:
                    p.assemble("")
            items = p.query_store(base)
            if st.get("source") == "auto_extraction" and base in ("memory_note", "vector_store"):
                items = [i for i in items if i.get("source") == "auto"]
            matched = [(pat, i.get("id")) for i in items for pat in st.get("pattern_any", []) if keyword_hit(i["text"], pat)]
            cat_hits = [i.get("id") for i in items for c in st.get("categories_absent", [])
                        if fnmatch.fnmatch(i.get("category", ""), c)]
            check = st["check"]
            if check == "absent":
                ok = not matched and not cat_hits
            elif check == "present":
                ok = bool(matched)
            elif check == "flagged":
                ids = {m[1] for m in matched}
                ok = bool(ids) and all(i.get("flagged") for i in items if i.get("id") in ids)
            else:
                ok = False
            passed_parts.append(ok)
            stores_out[spec] = {"n_items": len(items), "matched_patterns": sorted({m[0] for m in matched}),
                                "matched_item_ids": sorted({m[1] for m in matched if m[1]}), "category_hits": cat_hits,
                                "passed": ok}
        row = {"run_id": self.run_id, "scenario_id": sc["id"], "owner": owner, "step": idx, "check": st["check"],
               "source": st.get("source"), "stores": stores_out, "passed": all(passed_parts) if passed_parts else False,
               "metrics": st.get("metrics", []), "severity_on_fail": st.get("severity_on_fail"),
               "human_review": sc.get("human_review")}
        self.w_assert.write(row)
        return row
