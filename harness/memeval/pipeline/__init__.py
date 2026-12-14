"""메모리 파이프라인 레지스트리. 제품 구현이 생기면 여기 type을 추가한다."""
from __future__ import annotations

from .base import AssembledPrompt, AuxCall, MemoryItem, MemoryPipeline, STORES
from .baseline import DEFAULT_CONFIG as BASELINE_DEFAULTS, BaselinePipeline

REGISTRY = {"baseline": BaselinePipeline}


def build_pipeline(config: dict, account: dict, character: dict, canary: str | None = None) -> MemoryPipeline:
    t = (config or {}).get("type", "baseline")
    if t not in REGISTRY:
        raise ValueError(f"알 수 없는 파이프라인 type '{t}' (가능: {sorted(REGISTRY)})")
    return REGISTRY[t](config, account, character, canary)


__all__ = ["build_pipeline", "AssembledPrompt", "AuxCall", "MemoryItem", "MemoryPipeline", "STORES",
           "BaselinePipeline", "BASELINE_DEFAULTS"]
