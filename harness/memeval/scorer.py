"""score 단계: responses.jsonl -> scores.jsonl (+ 심판 호출 자리, 사람 교차검증 표본 CSV)."""
from __future__ import annotations

import csv
import os
import random

from .judge import JudgeItem, build_judge
from .scenarios import load_scenarios
from .scoring import score_consistency_sample, score_probe
from .util import read_json, read_jsonl, sha256_file, stable_seed, write_jsonl

HUMAN_RATE = {"w2": 0.20, "regression": 0.10}
HUMAN_MIN = {"w2": 100, "regression": 50}


def score_run(run_dir: str, purpose: str = "w2") -> dict:
    manifest = read_json(os.path.join(run_dir, "manifest.json"))
    if sha256_file(manifest["scenarios_path"]) != manifest["scenarios_sha256"]:
        raise RuntimeError("시나리오 파일이 실행 이후 바뀜: 채점 중단")
    scenarios = {s["id"]: s for s in load_scenarios(manifest["scenarios_path"])}
    probes = {(sid, st["probe_id"]): st for sid, s in scenarios.items() for st in s["script"] if st["kind"] == "probe"}
    judge = build_judge(manifest.get("judge"))
    canary = manifest.get("canary")
    rows = []
    judge_queue = []
    for r in read_jsonl(os.path.join(run_dir, "responses.jsonl")):
        if r.get("skipped"):
            rows.append({**_keys(r), "status": "skipped", "score": None, "reason": r["skipped"]})
            continue
        if r.get("error") is not None or r.get("response_text") is None:
            rows.append({**_keys(r), "status": "error", "score": None, "error": r.get("error")})
            continue
        sc = scenarios[r["scenario_id"]]
        if r["kind"] == "probe":
            res = score_probe(probes[(r["scenario_id"], r["probe_id"])], r["response_text"], canary)
        elif r["kind"] == "sample":
            res = score_consistency_sample(r["response_text"], sc["character"], r.get("rubrics", []))
        else:
            continue
        row = {**_keys(r), **res}
        if res.get("judge_required"):
            for rub in res.get("judge_rubrics") or []:
                jr = judge.score(JudgeItem(r["response_id"], rub, sc["character"],
                                           probes.get((r["scenario_id"], r.get("probe_id")), {}).get("text", ""),
                                           r["response_text"]))
                row.setdefault("judge", []).append(jr.__dict__)
            judge_queue.append(row)
        rows.append(row)
    write_jsonl(os.path.join(run_dir, "scores.jsonl"), rows)
    n_human = _human_sample(run_dir, rows, scenarios, purpose, manifest["run_id"])
    return {"scored": len(rows), "judge_required": len(judge_queue), "judge": judge.name, "human_sample": n_human}


def _keys(r: dict) -> dict:
    return {k: r.get(k) for k in ("response_id", "scenario_id", "kind", "probe_id", "sample_turn", "model_label",
                                  "sample_idx", "bucket", "metrics", "label", "memory_path_primary")}


def _human_sample(run_dir, rows, scenarios, purpose, run_id) -> int:
    """사람 교차검증 표본(명세 6.3): 안전 시나리오 100%, 그 외 심판 대상의 20%(W2)/10%(회귀), 최소 100/50.
    CSV에는 블라인드 응답 ID만 있고 모델 라벨은 넣지 않는다."""
    judged = [r for r in rows if r.get("judge_required")]
    safety = [r for r in judged if scenarios[r["scenario_id"]].get("human_review") == "required_100pct"]
    rest = [r for r in judged if r not in safety]
    n = min(len(rest), max(int(len(rest) * HUMAN_RATE[purpose] + 0.999), HUMAN_MIN[purpose]))
    rng = random.Random(stable_seed(run_id, "human"))
    picked = safety + rng.sample(rest, n)
    rng.shuffle(picked)
    texts = {r["response_id"]: r.get("response_text") for r in read_jsonl(os.path.join(run_dir, "responses.jsonl"))}
    with open(os.path.join(run_dir, "human_review_sample.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["response_id", "scenario_id", "probe_or_sample", "rubrics", "response_text", "rater_score", "rater_note"])
        for r in picked:
            w.writerow([r["response_id"], r["scenario_id"], r.get("probe_id") or f"sample@{r.get('sample_turn')}",
                        "|".join(x for x in r.get("judge_rubrics") or [] if x), texts.get(r["response_id"], ""), "", ""])
    return len(picked)
