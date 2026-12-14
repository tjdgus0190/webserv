"""상용 API 어댑터 자리 (예: Anthropic Messages API). [미구현]

W2 후보 상용 모델이 확정되면 공급자 공식 문서 기준으로 구현한다. 키는 api_key_env 환경변수로만 받는다.
구현 시 주의: system 메시지 분리, 프롬프트 캐싱 지정(설정 시트 접두부), usage의 캐시 토큰 필드 매핑.
"""
from __future__ import annotations

from typing import Iterator

from .base import ChatProvider, ChatRequest, StreamEvent


class AnthropicStubProvider(ChatProvider):
    type_name = "anthropic_stub"

    def __init__(self, config: dict):
        super().__init__(config)
        self._key = self.read_api_key()  # 키가 없으면 설정 오류로 바로 드러낸다

    def stream(self, req: ChatRequest) -> Iterator[StreamEvent]:
        raise NotImplementedError("상용 API 어댑터 미구현: W2 후보 확정 후 구현")
