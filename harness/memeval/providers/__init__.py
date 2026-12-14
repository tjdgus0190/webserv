"""공급자 레지스트리. 설정의 type으로 어댑터를 고른다."""
from __future__ import annotations

from .anthropic_stub import AnthropicStubProvider
from .base import ChatProvider, ChatRequest, ChatResult, Price, ProviderConfigError, ProviderError, Usage
from .mock import MockProvider
from .openai_compat import OpenAICompatibleProvider

REGISTRY = {
    "mock": MockProvider,
    "openai_compatible": OpenAICompatibleProvider,
    "anthropic_stub": AnthropicStubProvider,
}


def build_provider(config: dict) -> ChatProvider:
    t = config.get("type")
    if t not in REGISTRY:
        raise ProviderConfigError(f"알 수 없는 공급자 type '{t}' (가능: {sorted(REGISTRY)})")
    return REGISTRY[t](config)


__all__ = ["build_provider", "ChatProvider", "ChatRequest", "ChatResult", "Price", "ProviderConfigError",
           "ProviderError", "Usage", "REGISTRY"]
