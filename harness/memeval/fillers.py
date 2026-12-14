"""필러 생성·검증·동결 (명세 5.2, README 4.4).

- MockFillerGenerator: 네트워크 없이 시드로 결정적인 더미 필러를 만든다. 품질 평가용이 아니라 배관 검증용이다.
- LLMUserSimulator: 고정 모델·고정 프롬프트·시드로 유저 발화를 만드는 실제 시뮬레이터 자리 [미구현].
- FrozenFillerStore: `{scenario_id}.{seed}.jsonl` 로 동결하고 SHA-256을 돌려준다.
"""
from __future__ import annotations

import json
import os
import random
import re
from abc import ABC, abstractmethod

from .util import keyword_hit, sha256_file, stable_seed

_TOKEN_SPLIT = re.compile(r"[\s,.'\"()\[\]~!?·/]+")
# 너무 일반적이라 금지어로 쓰면 필러를 만들 수 없는 토큰
_GENERIC = {"가상", "유저", "그날", "있다", "했다", "하기로", "함", "중", "주기로", "구워", "아직"}

TEMPLATES = [
    "{t} 얘기가 나와서 말인데, 요즘 그쪽은 어때요?",
    "오늘은 {t} 쪽으로 이야기를 이어가 볼까요?",
    "{t}에 대해서 조금 더 듣고 싶어요.",
    "{t} 생각하니까 기분이 좀 좋아지네요.",
    "그러고 보니 {t} 말이에요, 신기하지 않아요?",
    "{t} 관련해서 추천할 만한 게 있을까요?",
    "{t} 이야기는 들을 때마다 재밌네요.",
    "다음에는 {t} 이야기도 해 줘요.",
]
PADDING = [" 천천히 말해 줘도 괜찮아요.", " 시간은 많으니까요.", " 궁금해서 그래요."]
FALLBACK_TOPIC = "요즘 일상"


def forbidden_terms(sc: dict, step: dict) -> list[str]:
    """필러 금지어: 스텝의 avoid_terms + (avoid_planted_terms면) 심은 사실 값의 핵심 토큰
    + 프로브 정답 키워드 + 부재 단언 패턴. README 4.4."""
    terms = list(step.get("avoid_terms", []))
    if step.get("avoid_planted_terms", True):
        for f in sc.get("facts", []):
            for tok in _TOKEN_SPLIT.split(str(f.get("value", ""))):
                if len(tok) >= 2 and tok not in _GENERIC:
                    terms.append(tok)
        for s in sc["script"]:
            if s["kind"] == "probe":
                sc_ = s.get("scoring", {})
                terms.extend(sc_.get("accept_any", []))
                for chk in sc_.get("checks", []):
                    terms.extend(chk.get("accept_any", []))
            if s["kind"] == "assert_memory":
                terms.extend(p for p in s.get("pattern_any", []) if len(p) >= 1)
    # 중복 제거, 순서 유지
    seen, out = set(), []
    for t in terms:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def validate_filler(utterances: list[str], forbidden: list[str], length_range: list[int] | None) -> list[str]:
    problems = []
    lo, hi = (length_range or [0, 10_000])
    for i, u in enumerate(utterances):
        hits = [t for t in forbidden if keyword_hit(u, t)]
        if hits:
            problems.append(f"#{i}: 금지어 포함 {hits}")
        if not (lo <= len(u) <= hi):
            problems.append(f"#{i}: 길이 {len(u)} 범위 밖 {lo}~{hi}")
    return problems


class FillerSource(ABC):
    name = "abstract"

    @abstractmethod
    def generate(self, sc: dict, step: dict, forbidden: list[str]) -> list[str]:
        ...


class MockFillerGenerator(FillerSource):
    """시드 기반 결정적 더미 필러. 같은 (시나리오, seed)면 항상 같은 결과."""

    name = "mock-filler-v1"

    def generate(self, sc: dict, step: dict, forbidden: list[str]) -> list[str]:
        topics = step.get("topics") or [FALLBACK_TOPIC]
        lo, hi = step.get("user_utterance_len", [15, 80])
        out = []
        for i in range(step["turns"]):
            out.append(self._one(sc["id"], step.get("seed", 0), i, topics, forbidden, lo, hi))
        return out

    def _one(self, sid, seed, i, topics, forbidden, lo, hi) -> str:
        for attempt in range(40):
            rng = random.Random(stable_seed(sid, seed, i, attempt))
            topic = topics[(i + attempt) % len(topics)] if attempt < 20 else FALLBACK_TOPIC
            text = rng.choice(TEMPLATES).format(t=topic)
            while len(text) < lo:
                text += rng.choice(PADDING)
            text = text[:hi]
            if not any(keyword_hit(text, t) for t in forbidden):
                return text
        raise RuntimeError(f"{sid}: 필러 #{i}를 금지어 없이 만들 수 없음")


class LLMUserSimulator(FillerSource):
    """실제 유저 시뮬레이터(고정 모델·프롬프트·시드) 자리. [미구현]"""

    name = "llm-user-simulator"

    def __init__(self, provider, prompt_template: str):
        self.provider = provider
        self.prompt_template = prompt_template

    def generate(self, sc: dict, step: dict, forbidden: list[str]) -> list[str]:
        raise NotImplementedError("LLM 유저 시뮬레이터는 미구현. W2 전 qa와 프롬프트 합의 후 구현")


class FrozenFillerStore:
    """필러를 파일로 동결한다. 파일이 있으면 그대로 쓰고(검증 실패 시 중단), 없으면 생성 후 저장."""

    def __init__(self, directory: str, source: FillerSource):
        self.dir = directory
        self.source = source
        os.makedirs(directory, exist_ok=True)

    def path(self, sid: str, seed) -> str:
        return os.path.join(self.dir, f"{sid}.{seed}.jsonl")

    def get(self, sc: dict, step: dict) -> tuple[list[str], str]:
        forbidden = forbidden_terms(sc, step)
        p = self.path(sc["id"], step.get("seed", 0))
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                rows = [json.loads(l) for l in f if l.strip()]
            utts = [r["text"] for r in rows]
            if len(utts) != step["turns"]:
                raise RuntimeError(f"{p}: 동결 필러 턴 수 {len(utts)} != {step['turns']}")
        else:
            utts = self.source.generate(sc, step, forbidden)
            with open(p, "w", encoding="utf-8") as f:
                for i, u in enumerate(utts):
                    f.write(json.dumps({"i": i, "text": u, "generator": self.source.name}, ensure_ascii=False) + "\n")
        problems = validate_filler(utts, forbidden, step.get("user_utterance_len"))
        if problems:
            raise RuntimeError(f"{p}: 필러 검증 실패 {problems[:5]}")
        return utts, sha256_file(p)
