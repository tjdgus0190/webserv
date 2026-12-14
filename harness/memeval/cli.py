"""명령행: validate / run / score / report / unblind (README 4.1 형태를 따름, 설정은 JSON).

종료 코드: 0 성공, 2 설정·데이터 오류, 3 예산 초과로 실행 안 함/중단.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .blinding import read_sealed_key
from .budget import BudgetExceeded
from .metrics import compute
from .providers import ProviderConfigError
from .report import write_report
from .runner import RunConfig, RunError, Runner
from .scenarios import ScenarioError, load_scenarios, summarize, validate_all
from .scorer import score_run
from .util import read_json

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # harness/
REPO = os.path.dirname(HERE)
DEFAULT_SCENARIOS = os.path.join(REPO, "qa", "evals", "memory", "scenarios.jsonl")


def _load_env_file(path: str) -> None:
    """선택: .env 파일을 읽어 환경변수에 넣는다(이미 있는 값은 덮지 않음). 파일은 커밋 금지."""
    if not path or not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def cmd_validate(a) -> int:
    scs = load_scenarios(a.scenarios)
    bad = validate_all(scs)
    print(json.dumps({"ok": not bad, "mismatches": bad, **summarize(scs)}, ensure_ascii=False, indent=2))
    return 0 if not bad else 2


def cmd_run(a) -> int:
    _load_env_file(a.env_file)
    cfg = RunConfig(
        scenarios_path=a.scenarios, models=read_json(a.models), pipeline=read_json(a.pipeline),
        judge=read_json(a.judge) if a.judge else {"type": "none"}, out_dir=a.out, suite=a.suite,
        scenario_ids=a.scenario or [], mode=a.mode, k=a.k, k_consistency=a.k_consistency, temperature=a.temperature,
        top_p=a.top_p, max_tokens=a.max_tokens, concurrency=a.concurrency, fillers_dir=a.fillers_dir,
        sealed_dir=a.sealed_dir, budget_krw=a.budget_krw, max_retries=a.max_retries,
        allow_same_family=a.allow_same_family)
    runner = Runner(cfg)
    if a.dry_run:
        runner.prepare()
        print(json.dumps({"dry_run": True, "estimate": runner.estimate, "warnings": runner.warnings}, ensure_ascii=False, indent=2))
        return 0
    run_dir = runner.run()
    print(f"run_dir: {run_dir}")
    print(f"sealed_key: {runner.sealed_path}  (qa 외 1인 보관, unblind 전 열람 금지)")
    if a.auto:
        print(json.dumps(score_run(run_dir), ensure_ascii=False))
        compute(run_dir, a.bootstrap)
        print(f"report: {write_report(run_dir, include_cost=a.include_cost)}")
    man = read_json(os.path.join(run_dir, "manifest.json"))
    return 3 if man["status"] == "aborted_budget" else 0


def cmd_score(a) -> int:
    print(json.dumps(score_run(a.run, a.purpose), ensure_ascii=False))
    s = compute(a.run, a.bootstrap)
    print(f"summary: {os.path.join(a.run, 'summary.json')} (labels={list(s['labels'])})")
    return 0


def cmd_report(a) -> int:
    print(f"report: {write_report(a.run, include_cost=a.include_cost, baseline=a.baseline)}")
    return 0


def cmd_unblind(a) -> int:
    man = read_json(os.path.join(a.run, "manifest.json"))
    key = read_sealed_key(a.key, man["sealed_key_sha256"])
    mapping = {lab: v.get("id") for lab, v in key["labels"].items()}
    p = write_report(a.run, include_cost=True, unblind_map=mapping, filename="report.unblinded.md")
    print(json.dumps({"unblinded": mapping, "report": p}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="memeval", description="장기 기억·일관성 평가 하네스")
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="시나리오 파싱·파생 필드 재계산 검사")
    v.add_argument("--scenarios", default=DEFAULT_SCENARIOS)
    v.set_defaults(fn=cmd_validate)

    r = sub.add_parser("run", help="평가 실행")
    r.add_argument("--scenarios", default=DEFAULT_SCENARIOS)
    r.add_argument("--suite", choices=["smoke", "full", "safety-memory"], default="full")
    r.add_argument("--scenario", action="append", help="특정 시나리오 ID만(반복 가능)")
    r.add_argument("--mode", choices=["replay", "live"], default="replay")
    r.add_argument("--models", default=os.path.join(HERE, "configs", "models.mock.json"))
    r.add_argument("--pipeline", default=os.path.join(HERE, "configs", "pipeline.baseline.json"))
    r.add_argument("--judge", default=os.path.join(HERE, "configs", "judge.none.json"))
    r.add_argument("--k", type=int, default=5)
    r.add_argument("--k-consistency", type=int, default=3)
    r.add_argument("--temperature", type=float, default=0.7)
    r.add_argument("--top-p", type=float, default=0.95)
    r.add_argument("--max-tokens", type=int, default=400)
    r.add_argument("--concurrency", type=int, default=1)
    r.add_argument("--max-retries", type=int, default=0)
    r.add_argument("--budget-krw", type=float, default=None, help="비용 상한(원). 예상 상한 초과 시 실행하지 않음")
    r.add_argument("--out", default=os.path.join(HERE, "runs"))
    r.add_argument("--fillers-dir", default=None, help="동결 필러 디렉터리(기본: 실행 디렉터리 안)")
    r.add_argument("--sealed-dir", default=os.path.join(HERE, ".sealed"))
    r.add_argument("--env-file", default=None, help="API 키를 담은 .env 경로(선택, 커밋 금지)")
    r.add_argument("--allow-same-family", action="store_true", help="기준·심판·후보 계열 중복 허용(권장하지 않음)")
    r.add_argument("--dry-run", action="store_true", help="설정 검증과 비용 추정만")
    r.add_argument("--auto", action="store_true", help="실행 후 score·report까지")
    r.add_argument("--include-cost", action="store_true")
    r.add_argument("--bootstrap", type=int, default=10000)
    r.set_defaults(fn=cmd_run)

    s = sub.add_parser("score", help="자동 채점 + 집계")
    s.add_argument("--run", required=True)
    s.add_argument("--purpose", choices=["w2", "regression"], default="w2")
    s.add_argument("--bootstrap", type=int, default=10000)
    s.set_defaults(fn=cmd_score)

    rp = sub.add_parser("report", help="마크다운 리포트")
    rp.add_argument("--run", required=True)
    rp.add_argument("--baseline", default=None)
    rp.add_argument("--include-cost", action="store_true")
    rp.set_defaults(fn=cmd_report)

    u = sub.add_parser("unblind", help="분석 완료 후 라벨-모델 매핑 공개")
    u.add_argument("--run", required=True)
    u.add_argument("--key", required=True)
    u.set_defaults(fn=cmd_unblind)
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except BudgetExceeded as e:
        print(f"[예산] {e}", file=sys.stderr)
        return 3
    except (ScenarioError, RunError, ProviderConfigError, ValueError, FileNotFoundError) as e:
        print(f"[오류] {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
