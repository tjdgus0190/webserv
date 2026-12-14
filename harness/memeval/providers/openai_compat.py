"""OpenAI 호환 Chat Completions 어댑터 (스트리밍, 표준 라이브러리 urllib).

오픈 모델 호스팅 API(B') 상당수가 이 형식을 제공한다고 가정한 어댑터다. 업체별 차이(usage 필드,
캐시 토큰 필드명, seed 지원 여부)는 W2 전에 업체 문서로 **확인 필요**.
- 키: 설정의 api_key_env 가 가리키는 환경변수. 설정 파일·로그·매니페스트에 키 값을 남기지 않는다.
- 엔드포인트: base_url 또는 base_url_env.
- 검증 범위: 로컬 가짜 HTTP 서버로 SSE 파싱·usage·오류 처리만 단위 테스트했다. 실제 공급자에는 호출해 보지 않았다.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Iterator

from .base import ChatProvider, ChatRequest, ProviderConfigError, ProviderError, StreamEvent, Usage


class OpenAICompatibleProvider(ChatProvider):
    type_name = "openai_compatible"

    def __init__(self, config: dict):
        super().__init__(config)
        self.base_url = config.get("base_url") or os.environ.get(config.get("base_url_env", ""), "")
        if not self.base_url:
            raise ProviderConfigError(f"{self.id}: base_url 또는 base_url_env 필요")
        self.timeout_s = float(config.get("timeout_s", 60))
        self.extra_body = config.get("extra_body", {})
        self._key = self.read_api_key()  # 생성 시점에 키 누락을 드러낸다

    def stream(self, req: ChatRequest) -> Iterator[StreamEvent]:
        body = {
            "model": self.model,
            "messages": req.messages,
            "temperature": req.temperature,
            "top_p": req.top_p,
            "max_tokens": req.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            **self.extra_body,
        }
        if req.seed is not None and self.config.get("supports_seed", True):
            body["seed"] = req.seed
        http_req = urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}",
                     "Accept": "text/event-stream"},
            method="POST",
        )
        try:
            resp = urllib.request.urlopen(http_req, timeout=self.timeout_s)
        except urllib.error.HTTPError as e:
            # 응답 본문 앞부분만 남긴다(키가 섞일 일은 없지만 길이 제한).
            detail = e.read()[:300].decode("utf-8", "replace")
            e.close()
            raise ProviderError(f"HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderError(f"연결 실패: {e}") from e

        finish = None
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError as e:
                    raise ProviderError(f"SSE 파싱 실패: {data[:100]}") from e
                if chunk.get("error"):
                    raise ProviderError(f"스트림 오류: {str(chunk['error'])[:200]}")
                for ch in chunk.get("choices") or []:
                    delta = (ch.get("delta") or {}).get("content")
                    if delta:
                        yield StreamEvent("delta", delta)
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
                u = chunk.get("usage")
                if u:
                    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
                    yield StreamEvent("usage", usage=Usage(int(u.get("prompt_tokens", 0)), int(cached),
                                                           int(u.get("completion_tokens", 0))))
        yield StreamEvent("done", finish_reason=finish)
