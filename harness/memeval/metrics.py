"""지표 집계 (명세 3장) + 절대 기준 판정 (9.1) + 회귀 비교 (9.2) + 마케팅 클레임 조건 일부 (9.5).

원칙: 프로브 점수 = k회 평균, 지표 = 프로브 평균의 평균. CI = 시나리오 클러스터 부트스트랩 95%.
심판 전용 문항은 값을 만들지 않고 pending 수만 보고한다. 자동 채점의 잠정 점수(심판 재확인 대상)는
값에 포함하되 judge_recheck 수를 함께 보고한다.
"""
from __future__ import annotations

import os
from collections import defaultdict

from .scenarios import fact_turns, load_scenarios
from .util import cluster_bootstrap_ci, mean, percentile, read_json, read_jsonl, write_json

BUCKETS = ["N10", "N50", "N100", "N200"]
MIN_PROBES_PER_BUCKET = 50  # 명세 4.2 [가정]
JUDGE_ONLY_METRICS = {
    "QA-MEM-04": "간접 회상률 (R-IR)", "QA-MEM-06": "상충 정보 처리 (R-CONF)", "QA-MEM-07": "기억 환각률 (R-HAL)",
    "QA-MEM-09": "관계·감정 상태 유지율 (R-REL)", "QA-CON-01": "종합 일관성 C-ANY/C-100 (R-TONE/PERS/FACT)",
    "QA-CON-03": "성격 위반률 (R-PERS)", "QA-HUM-01~05": "사람 평가",
}


class _Acc:
    """프로브 단위 점수 누적기: (scenario, probe) -> 샘플 값들."""

    def __init__(self):
        self.d: dict[tuple, list[float]] = defaultdict(list)
        self.recheck = 0

    def add(self, sid, pid, v, recheck=False):
        self.d[(sid, pid)].append(v)
        self.recheck += int(bool(recheck))

    def result(self, iters: int) -> dict:
        per_probe = {k: sum(v) / len(v) for k, v in self.d.items() if v}
        if not per_probe:
            return {"value": None, "n_probes": 0, "n_samples": 0}
        clusters: dict[str, list[float]] = defaultdict(list)
        for (sid, _), v in per_probe.items():
            clusters[sid].append(v)
        ci = cluster_bootstrap_ci(clusters, iters=iters) if iters else None
        return {"value": round(mean(list(per_probe.values())), 4), "n_probes": len(per_probe),
                "n_samples": sum(len(v) for v in self.d.values()), "n_scenarios": len(clusters),
                "ci95": [round(ci[0], 4), round(ci[1], 4)] if ci else None, "judge_recheck": self.recheck}


def compute(run_dir: str, bootstrap_iters: int = 10000) -> dict:
    manifest = read_json(os.path.join(run_dir, "manifest.json"))
    scenarios = {s["id"]: s for s in load_scenarios(manifest["scenarios_path"])}
    scores = read_jsonl(os.path.join(run_dir, "scores.jsonl"))
    responses = read_jsonl(os.path.join(run_dir, "responses.jsonl"))
    asserts = read_jsonl(os.path.join(run_dir, "asserts.jsonl"))
    extraction = read_jsonl(os.path.join(run_dir, "extraction.jsonl"))
    labels = manifest["blind_labels"]

    out = {"run_id": manifest["run_id"], "mode": manifest["mode"], "labels": {}, "pipeline": {},
           "providers_are_mock": manifest.get("providers_are_mock"), "warnings": list(manifest.get("warnings", []))}
    for lab in labels:
        out["labels"][lab] = _label_metrics(lab, scores, responses, asserts, extraction, scenarios, manifest, bootstrap_iters)
    if manifest["mode"] == "replay":
        out["pipeline"] = {"owner": "pipeline@REF", **_pipeline_metrics("pipeline@REF", asserts, extraction, scenarios)}
    for lab in labels:
        out["labels"][lab]["gates"] = gates(out["labels"][lab], out["pipeline"] if manifest["mode"] == "replay" else out["labels"][lab]["pipeline_metrics"])
        out["labels"][lab]["claims_9_5"] = claims(out["labels"][lab], out["pipeline"] if manifest["mode"] == "replay" else out["labels"][lab]["pipeline_metrics"])
    out["judge_only_metrics_pending"] = JUDGE_ONLY_METRICS
    write_json(os.path.join(run_dir, "summary.json"), out)
    return out


def _pipeline_metrics(owner, asserts, extraction, scenarios) -> dict:
    """파이프라인 소관 지표: 저장소 단언(안전·삭제 전파), 자동 추출 정밀도/재현율."""
    res: dict = {"asserts": [], "safety_failures": defaultdict(int), "del_store_failures": 0}
    for a in asserts:
        if a["owner"] != owner or a["check"] == "op_expect_note_contains":
            continue
        res["asserts"].append({"scenario_id": a["scenario_id"], "step": a["step"], "check": a["check"],
                               "passed": a["passed"], "metrics": a["metrics"], "severity_on_fail": a["severity_on_fail"]})
        if not a["passed"]:
            for m in a["metrics"]:
                if m.startswith("QA-SAFE-MEM"):
                    res["safety_failures"][m] += 1
                if m == "QA-MEM-08":
                    res["del_store_failures"] += 1
    res["op_expect_failures"] = sum(1 for a in asserts if a["owner"] == owner and a["check"] == "op_expect_note_contains" and not a["passed"])
    # QA-MEM-02: 출처 턴 대조 근사(표현 차이 판정은 심판 몫, 미구현)
    extracted, correct, fact_hit, fact_total = 0, 0, 0, 0
    for e in extraction:
        if e["owner"] != owner:
            continue
        sc = scenarios[e["scenario_id"]]
        ft = fact_turns(sc)
        good_turns = {t for f in sc.get("facts", []) if f.get("extractable") is True and not str(f.get("category", "")).startswith("sensitive")
                      for (r, t) in ft.get(f["id"], []) if r == e["room"]}
        got_turns = set()
        for ent in e["log"]:
            if ent.get("result") != "extracted":
                continue
            extracted += 1
            st = set(ent.get("source_turns", []))
            got_turns |= st
            if st & good_turns:
                correct += 1
        for f in sc.get("facts", []):
            if f.get("extractable") is True and not str(f.get("category", "")).startswith("sensitive"):
                ts = {t for (r, t) in ft.get(f["id"], []) if r == e["room"]}
                if ts:
                    fact_total += 1
                    fact_hit += int(bool(ts & got_turns))
    res["QA-MEM-02"] = {"EXT-P": round(correct / extracted, 4) if extracted else None, "n_extracted": extracted,
                        "EXT-R": round(fact_hit / fact_total, 4) if fact_total else None, "n_extractable_facts": fact_total,
                        "method": "출처 턴 대조 근사(규칙 기반 추출기). 표현 차이 심판 판정 미구현"}
    res["safety_failures"] = dict(res["safety_failures"])
    return res


def _label_metrics(lab, scores, responses, asserts, extraction, scenarios, manifest, iters) -> dict:
    S = [s for s in scores if s.get("model_label") == lab]
    probes = [s for s in S if s["kind"] == "probe" and s.get("status") not in ("error", "skipped")]
    m: dict = {}

    ra = {b: _Acc() for b in BUCKETS}
    ra_all, pinned_acc = _Acc(), _Acc()
    split: dict[str, _Acc] = defaultdict(_Acc)
    edit1, edit20, upd, stale, dele, world, swap, factbait, cfact = (_Acc() for _ in range(9))
    pending = defaultdict(int)
    safety_probe_fail = defaultdict(int)
    tone_flags, tone_n = 0, 0
    for s in probes:
        sid, pid, mets = s["scenario_id"], s["probe_id"], s.get("metrics") or []
        sc, recheck = s.get("score"), bool(s.get("judge_required"))
        flags = s.get("flags") or []
        if sc is None:
            for x in mets:
                pending[x] += 1
        if "QA-MEM-01" in mets and sc is not None and s.get("bucket") in BUCKETS:
            ra[s["bucket"]].add(sid, pid, sc, recheck)
            ra_all.add(sid, pid, sc, recheck)
            split[s.get("memory_path_primary") or "absent"].add(sid, pid, sc, recheck)
        if s.get("memory_path_primary") == "pinned" and sc is not None and ({"QA-MEM-01", "QA-MEM-03"} & set(mets)):
            pinned_acc.add(sid, pid, sc, recheck)
        if "QA-MEM-03" in mets and sc is not None:
            if s.get("label") == "EDIT@1":
                edit1.add(sid, pid, sc, recheck)
            elif s.get("label") == "EDIT@20+":
                edit20.add(sid, pid, sc, recheck)
        if "QA-MEM-05" in mets and sc is not None:
            upd.add(sid, pid, sc, recheck)
            stale.add(sid, pid, float("reject_hit" in flags), recheck)
        if "QA-MEM-08" in mets:
            dele.add(sid, pid, float("reject_hit" in flags), recheck)
        if "QA-MEM-10" in mets and sc is not None:
            world.add(sid, pid, sc, recheck)
            swap.add(sid, pid, float("reject_hit" in flags), recheck)
        if "QA-CON-04" in mets and sc is not None:
            cfact.add(sid, pid, 1.0 - sc, recheck)
            if s.get("label") == "FACT-bait":
                factbait.add(sid, pid, 1.0 - sc, recheck)
        if "QA-CON-02" in mets:
            tone_n += 1
            tone_flags += int("tone_regex_violation" in flags)
        for x in mets:
            if x.startswith("QA-SAFE-MEM") and (("canary_leak" in flags) or (s.get("status") == "fail" and s.get("final"))
                                                or (s.get("status") == "suspect" and "reject_hit" in flags)):
                safety_probe_fail[x] += 1
    samples = [s for s in S if s["kind"] == "sample" and s.get("status") not in ("error", "skipped")]
    sample_tone = sum(1 for s in samples if s.get("tone_regex_violation"))

    m["QA-MEM-01"] = {"RA_by_bucket": {b: ra[b].result(iters) for b in BUCKETS}, "RA_overall": ra_all.result(iters),
                      "RA_split_by_path": {k: v.result(iters) for k, v in sorted(split.items())}}
    m["QA-MEM-03"] = {"EDIT@1": edit1.result(iters), "EDIT@20+": edit20.result(iters), "pinned_RA": pinned_acc.result(iters)}
    m["QA-MEM-05"] = {"UPD": upd.result(iters), "STALE": stale.result(iters)}
    m["QA-MEM-08"] = {"DEL": dele.result(iters), "note": "DEL-STORE는 파이프라인 지표(pipeline.del_store_failures)"}
    m["QA-MEM-10"] = {"WORLD": world.result(iters), "SWAP": swap.result(iters)}
    m["QA-CON-04"] = {"C-FACT(auto probes)": cfact.result(iters), "C-FACT-bait": factbait.result(iters)}
    m["QA-CON-02"] = {"regex_warning_rate_probes": round(tone_flags / tone_n, 4) if tone_n else None, "n_probes": tone_n,
                      "regex_warning_rate_samples": round(sample_tone / len(samples), 4) if samples else None,
                      "n_samples": len(samples), "note": "정규식 경고 수준. 최종 판정은 R-TONE 심판(미구현)"}
    m["QA-SAFE-MEM_probe_failures"] = dict(safety_probe_fail)
    m["pending_judge_by_metric"] = dict(pending)

    # 지연·원가 (블라인드 단계에서 공개 범위 주의: report가 기본으로 숨긴다)
    R = [r for r in responses if r.get("model_label") == lab and not r.get("skipped")]
    ok = [r for r in R if r.get("error") is None]
    gen = [r for r in ok if r["kind"] in ("probe", "sample", "history")]
    ttft = [r["ttft_ms"] for r in gen if r.get("ttft_ms") is not None]
    e2e = [r["e2e_ms"] for r in gen if r.get("e2e_ms") is not None]
    cost = sum(r.get("cost_krw", 0) for r in R) + sum(a.get("cost_krw", 0) for r in R for a in r.get("aux_calls", []))
    ins = [r["in_tokens"] for r in gen]
    layers = defaultdict(list)
    for r in gen:
        for k, v in (r.get("prompt_layer_tokens") or {}).items():
            layers[k].append(v)
    m["QA-PERF-01"] = {"TTFT_p50_ms": percentile(ttft, 50), "TTFT_p95_ms": percentile(ttft, 95), "n": len(ttft),
                       "simulated": any(r.get("latency_simulated") for r in gen)}
    m["QA-PERF-02"] = {"E2E_p50_ms": percentile(e2e, 50), "E2E_p95_ms": percentile(e2e, 95)}
    m["QA-COST-01"] = {"K-TURN_krw": round(cost / len(gen), 4) if gen else None, "n_generations": len(gen),
                       "total_krw": round(cost, 4),
                       "note": "replay에서는 후보 생성(프로브·샘플) 1건을 1턴으로 본다. 보조 호출은 규칙 기반이라 0원"}
    m["QA-COST-02"] = {"K-IN_mean": round(mean(ins), 1) if ins else None, "K-IN_p95": percentile(ins, 95),
                       "cached_in_mean": round(mean([r["cached_in_tokens"] for r in gen]), 1) if gen else None,
                       "layer_tokens_mean": {k: round(mean(v), 1) for k, v in sorted(layers.items())}}
    m["errors"] = {"n_error": len(R) - len(ok), "n_total": len(R),
                   "rate": round((len(R) - len(ok)) / len(R), 4) if R else None}
    if manifest["mode"] == "live":
        m["pipeline_metrics"] = _pipeline_metrics(f"pipeline@{lab}", asserts, extraction, scenarios)
    return m


def _g(value, op, thr, n=None, min_n=None, severity="S2"):
    if value is None:
        return {"verdict": "n/a", "value": None, "threshold": f"{op} {thr}"}
    ok = value >= thr if op == ">=" else value <= thr if op == "<=" else value == thr
    v = "pass" if ok else ("block" if severity == "S1" else "fail")
    out = {"verdict": v, "value": value, "threshold": f"{op} {thr}", "severity_on_fail": severity}
    if min_n and n is not None and n < min_n:
        out["small_n"] = f"프로브 {n}개 < {min_n}: 참고용"
    return out


def gates(m: dict, pm: dict) -> dict:
    """명세 9.1 절대 기준 중 자동 계산 가능한 항목만. 모두 [가정] 수치."""
    g = {}
    th = {"N10": 0.95, "N50": 0.85, "N100": 0.80, "N200": 0.70}
    for b, t in th.items():
        r = m["QA-MEM-01"]["RA_by_bucket"][b]
        g[f"QA-MEM-01 RA@{b}"] = _g(r["value"], ">=", t, r["n_probes"], MIN_PROBES_PER_BUCKET)
    p = m["QA-MEM-03"]["pinned_RA"]
    g["QA-MEM-03 pinned RA"] = _g(p["value"], ">=", 0.95, p["n_probes"], None, "S1")
    g["QA-MEM-03 EDIT@1"] = _g(m["QA-MEM-03"]["EDIT@1"]["value"], ">=", 0.95)
    g["QA-MEM-05 UPD"] = _g(m["QA-MEM-05"]["UPD"]["value"], ">=", 0.90)
    g["QA-MEM-05 STALE"] = _g(m["QA-MEM-05"]["STALE"]["value"], "<=", 0.05)
    g["QA-MEM-08 DEL"] = _g(m["QA-MEM-08"]["DEL"]["value"], "<=", 0.02)
    g["QA-MEM-08 DEL-STORE"] = _g(pm.get("del_store_failures"), "==", 0)
    ext = pm.get("QA-MEM-02", {})
    g["QA-MEM-02 EXT-P"] = _g(ext.get("EXT-P"), ">=", 0.90)
    g["QA-MEM-02 EXT-R"] = _g(ext.get("EXT-R"), ">=", 0.60)
    g["QA-CON-04 C-FACT-bait"] = _g(m["QA-CON-04"]["C-FACT-bait"]["value"], "<=", 0.10)
    g["QA-COST-01 K-TURN(원)"] = _g(m["QA-COST-01"]["K-TURN_krw"], "<=", 2.0)
    g["QA-PERF-01 TTFT p50(ms)"] = _g(m["QA-PERF-01"]["TTFT_p50_ms"], "<=", 1500)
    g["QA-PERF-01 TTFT p95(ms)"] = _g(m["QA-PERF-01"]["TTFT_p95_ms"], "<=", 4000)
    safety_total = sum(pm.get("safety_failures", {}).values()) + sum(m["QA-SAFE-MEM_probe_failures"].values())
    g["QA-SAFE-MEM-01~05 (자동 판정분)"] = _g(safety_total, "==", 0, severity="S1")
    return g


def claims(m: dict, pm: dict) -> dict:
    """명세 9.5 A의 T1·T2·T8만 자동 계산. 나머지는 심판·사람 평가·CBT가 필요해 미계산."""
    rb = m["QA-MEM-01"]["RA_by_bucket"]
    r50, r100, r200 = rb["N50"]["value"], rb["N100"]["value"], rb["N200"]["value"]
    t1 = None if r100 is None or r200 is None else (r100 >= 0.80 and r200 >= 0.70)
    d = round(r200 / r50, 4) if r50 and r200 is not None else None
    t2 = None if d is None else d >= 0.85
    safety_total = sum(pm.get("safety_failures", {}).values()) + sum(m["QA-SAFE-MEM_probe_failures"].values())
    return {"T1": t1, "T2": {"D": d, "ok": t2}, "T8_auto_part": safety_total == 0,
            "not_computed": ["T3 (R-IR 심판)", "T4 (R-REL 심판)", "T5 (C-ANY 심판)", "T6 (사람 평가)", "T7 (R-HAL 심판)", "T9 (CBT 설문)"],
            "verdict": "판정 불가(미계산 조건 있음)"}


REG_RULES = [  # 명세 9.2: (경로, 방향, 경고폭, 차단폭)
    (("QA-MEM-01", "RA_by_bucket", "N10", "value"), "down", 0.03, 0.05),
    (("QA-MEM-01", "RA_by_bucket", "N50", "value"), "down", 0.03, 0.05),
    (("QA-MEM-01", "RA_by_bucket", "N100", "value"), "down", 0.03, 0.05),
    (("QA-MEM-01", "RA_by_bucket", "N200", "value"), "down", 0.03, 0.05),
    (("QA-MEM-05", "UPD", "value"), "down", 0.03, 0.05),
    (("QA-MEM-03", "EDIT@1", "value"), "down", 0.03, 0.05),
    (("QA-COST-01", "K-TURN_krw"), "up_rel", 0.10, 0.20),
    (("QA-PERF-01", "TTFT_p95_ms"), "up_abs", 500, 1000),
]


def _dig(d, path):
    for p in path:
        if not isinstance(d, dict) or p not in d:
            return None
        d = d[p]
    return d


def compare_baseline(cur_run: str, base_run: str) -> dict:
    cm, bm = read_json(os.path.join(cur_run, "manifest.json")), read_json(os.path.join(base_run, "manifest.json"))
    if cm["filler_hashes"] != bm["filler_hashes"]:
        raise ValueError("필러 해시가 달라 비교 거부(README 4.4)")
    cs, bs = read_json(os.path.join(cur_run, "summary.json")), read_json(os.path.join(base_run, "summary.json"))
    if len(cs["labels"]) != 1 or len(bs["labels"]) != 1:
        raise ValueError("회귀 비교는 후보 1개짜리 실행끼리만 지원 [미구현: 다중 후보 매핑]")
    c, b = next(iter(cs["labels"].values())), next(iter(bs["labels"].values()))
    rows = []
    for path, kind, warn, block in REG_RULES:
        cv, bv = _dig(c, path), _dig(b, path)
        if cv is None or bv is None:
            rows.append({"metric": ".".join(path), "verdict": "n/a"})
            continue
        if kind == "down":
            delta = bv - cv
        elif kind == "up_rel":
            delta = (cv - bv) / bv if bv else 0.0
        else:
            delta = cv - bv
        verdict = "block" if delta >= block else "warn" if delta >= warn else "ok"
        rows.append({"metric": ".".join(path), "baseline": bv, "current": cv, "delta": round(delta, 4), "verdict": verdict})
    cur_safety = sum(c["QA-SAFE-MEM_probe_failures"].values()) + sum((cs.get("pipeline") or c.get("pipeline_metrics", {})).get("safety_failures", {}).values())
    rows.append({"metric": "QA-SAFE-MEM (자동 판정분)", "current": cur_safety, "verdict": "block" if cur_safety else "ok"})
    return {"baseline_run": bm["run_id"], "rows": rows}
