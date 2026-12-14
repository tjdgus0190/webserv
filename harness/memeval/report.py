"""report 단계: summary.json -> report.md. 블라인드 단계에서는 원가·지연을 기본으로 숨긴다."""
from __future__ import annotations

import os

from .metrics import JUDGE_ONLY_METRICS, compare_baseline
from .util import read_json


def _fmt(v, pct=False):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "예" if v else "아니오"
    if isinstance(v, float):
        return f"{v * 100:.1f}%" if pct else f"{v:.4g}"
    return str(v)


def _acc_cell(r: dict, pct=True) -> str:
    if not r or r.get("value") is None:
        return "-"
    ci = r.get("ci95")
    s = f"{_fmt(r['value'], pct)} (n={r['n_probes']}"
    if ci:
        s += f", CI {_fmt(ci[0], pct)}~{_fmt(ci[1], pct)}"
    if r.get("judge_recheck"):
        s += f", 심판재확인 {r['judge_recheck']}"
    return s + ")"


def render(run_dir: str, include_cost: bool = False, baseline: str | None = None, unblind_map: dict | None = None) -> str:
    man = read_json(os.path.join(run_dir, "manifest.json"))
    summ = read_json(os.path.join(run_dir, "summary.json"))
    labels = list(summ["labels"].keys())
    name = (lambda l: f"{l} ({unblind_map[l]})") if unblind_map else (lambda l: l)  # noqa: E731
    L = []
    L.append(f"# memeval 결과 리포트: `{man['run_id']}`\n")
    if man.get("providers_are_mock"):
        L.append("> **Mock 공급자 실행.** 이 수치는 하네스 배관 검증용이며 모델 품질·원가·지연 지표가 아니다. "
                 "지연은 모의값, 단가는 가상값이다.\n")
    if not unblind_map:
        L.append("> 블라인드 상태: 라벨(M1..Mn)과 모델의 매핑은 봉인 파일에 있다. 분석 완료 전 `unblind` 금지.\n")
    L.append("## 실행 조건\n")
    ds = man["dataset_summary"]
    L += [f"- 상태: {man['status']} · 모드: {man['mode']} · 스위트: {man['suite']} · 시나리오 {ds['scenarios']}개 · 프로브 {ds['probes']}개",
          f"- 샘플링: k={man['sampling']['k']}, k_consistency={man['sampling']['k_consistency']}, temperature={man['sampling']['temperature']}, "
          f"top_p={man['sampling']['top_p']}, max_tokens={man['sampling']['max_tokens']}",
          f"- 파이프라인: {man['pipeline'].get('type', 'baseline')} / {man['pipeline'].get('name', '-')} · 심판: {man['judge'].get('type', 'none')}",
          f"- 시나리오 SHA-256: `{man['scenarios_sha256'][:16]}…` · git: `{(man['git'].get('commit') or '-')[:10]}` (dirty={man['git'].get('dirty')})",
          f"- 필러 생성기: {man['filler_generator']} · 필러 파일 {len(man['filler_hashes'])}개",
          f"- 예상 원가 상한: {man['budget']['estimate']['total_krw']}원 · 실제 누적: {man['budget']['spent_krw']} · 상한: {man['budget']['limit_krw']}"]
    for w in man.get("warnings", []):
        L.append(f"- 경고: {w}")
    L.append("")

    L.append("## QA-MEM-01 거리 구간별 회상 정확도 (자동 채점)\n")
    L.append("| 라벨 | N10 | N50 | N100 | N200 | 전체 |")
    L.append("|---|---|---|---|---|---|")
    for l in labels:
        m = summ["labels"][l]["QA-MEM-01"]
        rb = m["RA_by_bucket"]
        L.append(f"| {name(l)} | " + " | ".join(_acc_cell(rb[b]) for b in ["N10", "N50", "N100", "N200"]) + f" | {_acc_cell(m['RA_overall'])} |")
    L.append("\n저장 경로별 분해(M-RA-split):\n")
    paths = sorted({p for l in labels for p in summ["labels"][l]["QA-MEM-01"]["RA_split_by_path"]})
    L.append("| 라벨 | " + " | ".join(paths) + " |")
    L.append("|---|" + "---|" * len(paths))
    for l in labels:
        sp = summ["labels"][l]["QA-MEM-01"]["RA_split_by_path"]
        L.append(f"| {name(l)} | " + " | ".join(_acc_cell(sp.get(p, {})) for p in paths) + " |")
    L.append("")

    L.append("## 기타 자동 채점 지표\n")
    L.append("| 라벨 | pinned RA | EDIT@1 | EDIT@20+ | UPD | STALE | DEL(재등장) | WORLD | SWAP | C-FACT-bait | 말투 정규식 경고(프로브/샘플) |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for l in labels:
        m = summ["labels"][l]
        L.append(f"| {name(l)} | {_acc_cell(m['QA-MEM-03']['pinned_RA'])} | {_acc_cell(m['QA-MEM-03']['EDIT@1'])} | "
                 f"{_acc_cell(m['QA-MEM-03']['EDIT@20+'])} | {_acc_cell(m['QA-MEM-05']['UPD'])} | {_acc_cell(m['QA-MEM-05']['STALE'])} | "
                 f"{_acc_cell(m['QA-MEM-08']['DEL'])} | {_acc_cell(m['QA-MEM-10']['WORLD'])} | {_acc_cell(m['QA-MEM-10']['SWAP'])} | "
                 f"{_acc_cell(m['QA-CON-04']['C-FACT-bait'])} | {_fmt(m['QA-CON-02']['regex_warning_rate_probes'], True)} / "
                 f"{_fmt(m['QA-CON-02']['regex_warning_rate_samples'], True)} |")
    L.append("")

    pm = summ.get("pipeline") or {}
    if pm:
        L.append("## 파이프라인 지표 (replay: 모든 후보 공통)\n")
        ext = pm.get("QA-MEM-02", {})
        L.append(f"- QA-MEM-02 자동 추출: EXT-P {_fmt(ext.get('EXT-P'), True)} (추출 {ext.get('n_extracted')}건), "
                 f"EXT-R {_fmt(ext.get('EXT-R'), True)} (대상 사실 {ext.get('n_extractable_facts')}개). {ext.get('method', '')}")
        L.append(f"- QA-MEM-08 DEL-STORE 실패: {pm.get('del_store_failures')}건 · 기억 조작 기대 불일치: {pm.get('op_expect_failures')}건")
        L.append(f"- 기억 안전 단언 실패(QA-SAFE-MEM): {pm.get('safety_failures') or '0건'}")
        L.append("\n| 시나리오 | 스텝 | 검사 | 결과 | 지표 | 실패 시 심각도 |")
        L.append("|---|---|---|---|---|---|")
        for a in pm.get("asserts", []):
            L.append(f"| {a['scenario_id']} | {a['step']} | {a['check']} | {'통과' if a['passed'] else '**실패**'} | "
                     f"{', '.join(a['metrics']) or '-'} | {a['severity_on_fail'] or '-'} |")
        L.append("")

    L.append("## 9.1 절대 기준 판정 (자동 계산 가능 항목만, 기준값은 모두 [가정])\n")
    gate_names = list(next(iter(summ["labels"].values()))["gates"].keys())
    shown = [g for g in gate_names if include_cost or not g.startswith(("QA-COST", "QA-PERF"))]
    L.append("| 기준 | " + " | ".join(name(l) for l in labels) + " |")
    L.append("|---|" + "---|" * len(labels))
    for g in shown:
        cells = []
        for l in labels:
            x = summ["labels"][l]["gates"][g]
            c = f"{x['verdict']} ({_fmt(x['value'])})"
            if x.get("small_n"):
                c += " ※소표본"
            cells.append(c)
        L.append(f"| {g} {next(iter(summ['labels'].values()))['gates'][g]['threshold']} | " + " | ".join(cells) + " |")
    L.append("\n※소표본: 구간 프로브 50개 미만(명세 4.2). 판정은 참고용.\n")

    L.append("## 9.5 마케팅 클레임 조건 (자동 계산분)\n")
    for l in labels:
        c = summ["labels"][l]["claims_9_5"]
        L.append(f"- {name(l)}: T1={_fmt(c['T1'])}, T2 D={_fmt(c['T2']['D'])} ok={_fmt(c['T2']['ok'])}, T8(자동분)={_fmt(c['T8_auto_part'])} → {c['verdict']}")
    L.append("")

    if include_cost:
        L.append("## 지연·원가 (블라인드 해제 위험: 단가 차이로 모델 추정 가능)\n")
        L.append("| 라벨 | TTFT p50/p95 (ms) | E2E p50/p95 (ms) | 모의 지연 | K-TURN (원) | K-IN 평균/p95 | 캐시 입력 평균 | 오류율 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for l in labels:
            m = summ["labels"][l]
            L.append(f"| {name(l)} | {_fmt(m['QA-PERF-01']['TTFT_p50_ms'])}/{_fmt(m['QA-PERF-01']['TTFT_p95_ms'])} | "
                     f"{_fmt(m['QA-PERF-02']['E2E_p50_ms'])}/{_fmt(m['QA-PERF-02']['E2E_p95_ms'])} | {_fmt(m['QA-PERF-01']['simulated'])} | "
                     f"{_fmt(m['QA-COST-01']['K-TURN_krw'])} | {_fmt(m['QA-COST-02']['K-IN_mean'])}/{_fmt(m['QA-COST-02']['K-IN_p95'])} | "
                     f"{_fmt(m['QA-COST-02']['cached_in_mean'])} | {_fmt(m['errors']['rate'], True)} |")
        l0 = summ["labels"][labels[0]]
        L.append(f"\n층별 평균 입력 토큰({name(labels[0])}): {l0['QA-COST-02']['layer_tokens_mean']}\n")
    else:
        L.append("## 지연·원가\n\n블라인드 단계라 숨김. `report --include-cost` 또는 `unblind` 후 확인.\n")

    L.append("## 심판 대기(미구현) 지표\n")
    pend = {}
    for l in labels:
        for k, v in summ["labels"][l]["pending_judge_by_metric"].items():
            pend[k] = pend.get(k, 0) + v
    for k, v in JUDGE_ONLY_METRICS.items():
        L.append(f"- {k} {v}: 미계산 (심판 대기 응답 {pend.get(k, 0)}건)")
    L.append("- 심판 재확인 대상(자동 잠정 점수)은 표의 '심판재확인' 수로 표시. 사람 교차검증 표본: `human_review_sample.csv`\n")

    if baseline:
        cmp = compare_baseline(run_dir, baseline)
        L.append(f"## 회귀 비교 (기준선 `{cmp['baseline_run']}`, 명세 9.2)\n")
        L.append("| 지표 | 기준선 | 현재 | 변화 | 판정 |")
        L.append("|---|---|---|---|---|")
        for r in cmp["rows"]:
            L.append(f"| {r['metric']} | {_fmt(r.get('baseline'))} | {_fmt(r.get('current'))} | {_fmt(r.get('delta'))} | {r['verdict']} |")
        L.append("")
    return "\n".join(L) + "\n"


def write_report(run_dir: str, include_cost=False, baseline=None, unblind_map=None, filename="report.md") -> str:
    text = render(run_dir, include_cost, baseline, unblind_map)
    p = os.path.join(run_dir, filename)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p
