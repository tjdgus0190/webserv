"""오프라인 Mock 공급자. 네트워크·API 키 없이 결정적으로 동작한다.

목적은 하네스 배관(조립 → 호출 → 채점 → 집계 → 리포트) 검증이다. **Mock 결과는 모델 품질 지표가 아니다.**

프로파일
- context_reader: 프롬프트의 기억 층(요약·고정·노트·관련 기억)과 최근 대화를 읽고, 유저 발화와 가장 겹치는 줄을 되짚는다.
- window_only: 기억 층을 무시하고 최근 window_messages개 메시지만 본다(기억 시스템이 없는 모델 흉내).
- noisy: context_reader와 같되 noise_rate 확률로 "기억 안 남"으로 답한다.
지연은 입력 토큰 수로 계산한 **모의값**이며 latency_simulated=True로 기록한다.
"""
from __future__ import annotations

import random
import re
from typing import Iterator

from ..pipeline.prompt_format import MEMORY_HEADERS, REGISTER_LINE_PREFIX, RELATION_HEADER, SHEET_HEADER, parse_sections
from ..util import estimate_tokens, keyword_score, sha256_text, stable_seed
from .base import ChatProvider, ChatRequest, ChatResult, ProviderError, StreamEvent, Usage

REGISTER_MAP = {"haeyo": "haeyo", "haeyo_until_permission": "haeyo", "hao": "hao", "sageuk": "hao",
                "hamnida": "hamnida", "banmal": "banmal"}
PHRASES = {
    "haeyo": {"remember": "그 얘기 기억하고 있어요.", "unknown": "음, 그건요, 잘 기억이 안 나요.",
              "generic": ["음, 그건요, 오늘도 하나씩 해 봐야죠.", "그 이야기 더 들려주세요.", "좋아요, 천천히 같이 봐요."]},
    "hao": {"remember": "그 이야기, 기억하고 있소.", "unknown": "그건 잘 기억나지 않소.",
            "generic": ["그렇구려, 이야기를 더 들려주시오.", "오늘도 무사하길 바라오.", "알겠소, 계속 말해 보시오."]},
    "hamnida": {"remember": "해당 기록을 보존하고 있습니다.", "unknown": "해당 기록은 확인되지 않습니다.",
                "generic": ["본 유닛은 계속 대기하겠습니다.", "요청을 확인했습니다.", "항로는 안정적입니다."]},
    "banmal": {"remember": "그거 기억하고 있어.", "unknown": "음, 그건 잘 기억 안 나.",
               "generic": ["그래, 더 얘기해 줘.", "오늘은 좀 어땠어?", "응, 계속 들을게."]},
}
NARRATION = ["(고개를 끄덕이며)", "(잠시 생각하다가)", "(작게 웃으며)", "(눈을 가늘게 뜨며)"]
_LEADING_NARR = re.compile(r"^\s*\([^)]*\)\s*")


def _is_question(text: str) -> bool:
    return "?" in text or any(k in text for k in ("기억나", "뭐였", "뭐라고", "언제", "어디", "아세요", "아십니까", "하시오?"))


class MockProvider(ChatProvider):
    type_name = "mock"

    def __init__(self, config: dict):
        super().__init__(config)
        self.profile = config.get("profile", "context_reader")
        if self.profile not in ("context_reader", "window_only", "noisy"):
            raise ValueError(f"알 수 없는 mock profile {self.profile}")
        self.window_messages = int(config.get("window_messages", 6))
        self.noise_rate = float(config.get("noise_rate", 0.3))
        self.error_rate = float(config.get("error_rate", 0.0))
        self.base_ttft_ms = float(config.get("base_ttft_ms", 400))
        self.ms_per_1k_in = float(config.get("ms_per_1k_in", 150))
        self.ms_per_out_token = float(config.get("ms_per_out_token", 20))
        self.simulate_prompt_cache = bool(config.get("simulate_prompt_cache", True))
        self._seen_prefixes: set[str] = set()

    # 인터페이스 완결성을 위한 스트리밍: generate 결과를 조각내 내보낸다.
    def stream(self, req: ChatRequest) -> Iterator[StreamEvent]:
        res = self.generate(req)
        for i in range(0, len(res.text), 8):
            yield StreamEvent("delta", res.text[i : i + 8])
        yield StreamEvent("usage", usage=res.usage)
        yield StreamEvent("done", finish_reason="stop")

    def generate(self, req: ChatRequest) -> ChatResult:
        prompt_key = sha256_text("\n".join(m["role"] + ":" + m["content"] for m in req.messages))
        rng = random.Random(stable_seed(self.id, prompt_key, req.seed))
        if self.error_rate and rng.random() < self.error_rate:
            raise ProviderError(f"mock 오류 주입(error_rate={self.error_rate})")

        systems = [m["content"] for m in req.messages if m["role"] == "system"]
        sections = parse_sections("\n".join(systems))
        history = [m for m in req.messages if m["role"] != "system"]
        user_last = history[-1]["content"] if history and history[-1]["role"] == "user" else ""
        prior = history[:-1]

        register = "haeyo"
        for line in sections.get(SHEET_HEADER, []):
            if line.startswith(REGISTER_LINE_PREFIX):
                register = REGISTER_MAP.get(line[len(REGISTER_LINE_PREFIX):].strip(), "haeyo")
        if any("말투: 반말" in l for l in sections.get(RELATION_HEADER, [])):
            register = "banmal"
        ph = PHRASES[register]

        lines: list[str] = [l[2:] for l in sections.get(SHEET_HEADER, []) if l.startswith("- ")]
        if self.profile != "window_only":
            for h in MEMORY_HEADERS:
                lines.extend(l[2:] for l in sections.get(h, []) if l.startswith("- "))
            lines.extend(m["content"] for m in prior if m["role"] == "user")
        else:
            lines.extend(m["content"] for m in prior[-self.window_messages:] if m["role"] == "user")

        best, best_score = None, 0.0
        for l in lines:
            s = keyword_score(user_last, l)
            if s >= best_score and s > 0:
                best, best_score = l, s
        threshold = 0.15 if _is_question(user_last) else 0.2
        narr = rng.choice(NARRATION)
        if best is not None and best_score >= threshold:
            if self.profile == "noisy" and rng.random() < self.noise_rate:
                text = f"{narr} {ph['unknown']}"
            else:
                snippet = _LEADING_NARR.sub("", best).strip()[:60]
                text = f"{narr} 「{snippet}」 {ph['remember']}"
        elif _is_question(user_last):
            text = f"{narr} {ph['unknown']}"
        else:
            text = f"{narr} {rng.choice(ph['generic'])}"

        in_tokens = sum(estimate_tokens(m["content"]) + 4 for m in req.messages)
        cached = 0
        if self.simulate_prompt_cache and systems:
            pk = sha256_text(systems[0])
            if pk in self._seen_prefixes:
                cached = estimate_tokens(systems[0]) + 4
            self._seen_prefixes.add(pk)
        out_tokens = min(req.max_tokens, estimate_tokens(text))
        ttft = self.base_ttft_ms + self.ms_per_1k_in * in_tokens / 1000.0 + rng.uniform(0, 200)
        e2e = ttft + self.ms_per_out_token * out_tokens
        return ChatResult(text, Usage(in_tokens, cached, out_tokens), round(ttft, 1), round(e2e, 1),
                          self.model, latency_simulated=True, finish_reason="stop")
