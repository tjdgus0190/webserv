"""LLM 공급자 추상화 (M11). 제품의 공급자 인터페이스와 같은 모양을 목표로 한다.

- 모든 호출은 ChatRequest -> ChatResult. 스트리밍은 stream()이 StreamEvent를 내보내고,
  generate()가 첫 토큰 지연(TTFT)과 전체 지연(E2E)을 측정한다.
- API 키는 설정의 `api_key_env`가 가리키는 환경변수에서만 읽는다. 키 값은 어디에도 기록하지 않는다.
"""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Iterator


class ProviderError(Exception):
    """공급자 호출 실패(네트워크, HTTP 오류, 파싱 실패)."""


class ProviderConfigError(Exception):
    """설정 오류(키 누락 등). 실행 전에 드러나야 한다."""


@dataclass
class ChatRequest:
    messages: list[dict]  # [{"role": "system"|"user"|"assistant", "content": str}]
    temperature: float = 0.7
    top_p: float = 0.95
    max_tokens: int = 400
    seed: int | None = None
    metadata: dict = field(default_factory=dict)  # call_kind, scenario_id 등. 공급자에 보내지 않는다.


@dataclass
class Usage:
    in_tokens: int = 0
    cached_in_tokens: int = 0
    out_tokens: int = 0


@dataclass
class ChatResult:
    text: str
    usage: Usage
    ttft_ms: float | None
    e2e_ms: float | None
    model: str
    latency_simulated: bool = False
    finish_reason: str | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


@dataclass
class StreamEvent:
    kind: str  # "delta" | "usage" | "done"
    text: str = ""
    usage: Usage | None = None
    finish_reason: str | None = None


@dataclass
class Price:
    """1,000토큰당 원(KRW). 공급자 가격표가 USD/1M이면 from_config가 환산한다."""

    in_per_1k_krw: float = 0.0
    cached_in_per_1k_krw: float = 0.0
    out_per_1k_krw: float = 0.0
    source_url: str = ""
    checked_at: str = ""
    note: str = ""

    @classmethod
    def from_config(cls, cfg: dict | None) -> "Price":
        cfg = cfg or {}
        if "in_per_1m_usd" in cfg:
            fx = float(cfg.get("fx_krw_per_usd", 0))
            if fx <= 0:
                raise ProviderConfigError("USD 단가에는 fx_krw_per_usd(환율, 조회일 기록)가 필요")
            conv = lambda v: float(v) * fx / 1000.0  # noqa: E731  (USD/1M -> KRW/1k)
            return cls(conv(cfg["in_per_1m_usd"]), conv(cfg.get("cached_in_per_1m_usd", cfg["in_per_1m_usd"])),
                       conv(cfg.get("out_per_1m_usd", 0)), cfg.get("source_url", ""), cfg.get("checked_at", ""),
                       cfg.get("note", ""))
        return cls(float(cfg.get("in_per_1k_krw", 0)), float(cfg.get("cached_in_per_1k_krw", cfg.get("in_per_1k_krw", 0))),
                   float(cfg.get("out_per_1k_krw", 0)), cfg.get("source_url", ""), cfg.get("checked_at", ""),
                   cfg.get("note", ""))

    def cost_krw(self, u: Usage) -> float:
        uncached = max(0, u.in_tokens - u.cached_in_tokens)
        return (uncached * self.in_per_1k_krw + u.cached_in_tokens * self.cached_in_per_1k_krw
                + u.out_tokens * self.out_per_1k_krw) / 1000.0


class ChatProvider(ABC):
    """공급자 어댑터 기본 클래스. 하위 클래스는 stream()만 구현하면 된다."""

    type_name = "abstract"

    def __init__(self, config: dict):
        self.config = config
        self.id = config["id"]
        self.model = config.get("model", config["id"])
        self.family = config.get("family", self.id)
        self.price = Price.from_config(config.get("price"))

    def read_api_key(self) -> str:
        env = self.config.get("api_key_env")
        if not env:
            raise ProviderConfigError(f"{self.id}: api_key_env 설정 필요(키 값을 설정 파일에 넣지 말 것)")
        key = os.environ.get(env)
        if not key:
            raise ProviderConfigError(f"{self.id}: 환경변수 {env} 가 비어 있음")
        return key

    @abstractmethod
    def stream(self, req: ChatRequest) -> Iterator[StreamEvent]:
        ...

    def generate(self, req: ChatRequest) -> ChatResult:
        t0 = time.perf_counter()
        ttft = None
        parts: list[str] = []
        usage = None
        finish = None
        for ev in self.stream(req):
            if ev.kind == "delta" and ev.text:
                if ttft is None:
                    ttft = (time.perf_counter() - t0) * 1000
                parts.append(ev.text)
            elif ev.kind == "usage":
                usage = ev.usage
            elif ev.kind == "done":
                finish = ev.finish_reason
        e2e = (time.perf_counter() - t0) * 1000
        if usage is None:
            # 공급자가 usage를 주지 않으면 근사치. 원가 리포트에 '근사' 표시가 필요하다.
            from ..util import estimate_tokens
            usage = Usage(sum(estimate_tokens(m["content"]) for m in req.messages), 0, estimate_tokens("".join(parts)))
            finish = (finish or "") + "|usage_estimated"
        return ChatResult("".join(parts), usage, ttft, e2e, self.model, False, finish)

    def describe(self) -> dict:
        """매니페스트·봉인 키에 남길 설정. 키 값은 포함하지 않는다(환경변수 이름만)."""
        safe = {k: v for k, v in self.config.items() if k not in ("api_key",)}
        safe["type"] = self.type_name
        return safe
