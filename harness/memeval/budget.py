"""비용 상한 (README 4.7 --budget-krw).

- 실행 전: 호출 수 × (입력 예산 토큰, max_tokens) × 단가로 **상한 추정**을 내고, 상한을 넘으면 실행하지 않는다.
- 실행 중: 실제 누적 원가가 상한을 넘으면 즉시 중단하고 매니페스트에 status=aborted_budget을 남긴다.
추정은 보수적(입력은 파이프라인 예산 합계, 출력은 max_tokens 전부 사용)으로 잡는다.
"""
from __future__ import annotations

from .providers.base import Price, Usage
from .scenarios import probes


class BudgetExceeded(Exception):
    pass


def est_input_tokens(pipeline_cfg: dict) -> int:
    keys = ["recent_window_tokens", "pinned_token_budget", "note_token_budget", "vector_token_budget", "summary_token_budget"]
    sheet_and_system = int(pipeline_cfg.get("est_sheet_system_tokens", 900))
    return sum(int(pipeline_cfg.get(k, 0)) for k in keys) + sheet_and_system + 300  # +현재 입력


def count_calls(scenarios: list[dict], mode: str, k: int, k_consistency: int) -> dict:
    turns = sum(s.get("total_turns", 0) for s in scenarios)
    probe_calls = sum(len(probes(s)) for s in scenarios) * k
    samples = 0
    for s in scenarios:
        cs = s.get("consistency_sampling")
        if cs:
            samples += s.get("total_turns", 0) // int(cs.get("every_n_turns", 10))
    sample_calls = samples * k_consistency
    if mode == "replay":
        return {"reference": turns, "per_candidate": probe_calls + sample_calls}
    return {"reference": 0, "per_candidate": turns + probe_calls + sample_calls}


def estimate_cost(scenarios, mode, k, k_consistency, pipeline_cfg, max_tokens, reference_price: Price | None,
                  candidate_prices: list[Price]) -> dict:
    calls = count_calls(scenarios, mode, k, k_consistency)
    usage = Usage(in_tokens=est_input_tokens(pipeline_cfg), cached_in_tokens=0, out_tokens=max_tokens)
    ref_cost = calls["reference"] * reference_price.cost_krw(usage) if reference_price else 0.0
    cand = [calls["per_candidate"] * p.cost_krw(usage) for p in candidate_prices]
    return {"calls": calls, "est_in_tokens_per_call": usage.in_tokens, "est_out_tokens_per_call": max_tokens,
            "reference_krw": round(ref_cost, 2), "candidates_krw": [round(c, 2) for c in cand],
            "total_krw": round(ref_cost + sum(cand), 2)}


class BudgetGuard:
    def __init__(self, budget_krw: float | None):
        self.budget = budget_krw
        self.spent = 0.0

    def add(self, krw: float) -> None:
        self.spent += krw
        if self.budget is not None and self.spent > self.budget:
            raise BudgetExceeded(f"누적 원가 {self.spent:.2f}원이 상한 {self.budget}원을 넘음")
