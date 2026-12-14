"""LLM 심판 인터페이스 (명세 6.3). **채점 로직은 미구현**: 인터페이스와 역할 분리 검증만 있다.

구현 시 요구사항(명세 6.3, README 4.6)
- 심판에는 블라인드 응답 ID만 전달. 모델 라벨·이름을 넘기지 않는다.
- 후보와 같은 공급자·계열 모델은 심판으로 쓰지 않는다(validate_role_separation).
- temperature=0, 루브릭 버전 고정, 쌍대 비교는 A/B 순서 교차 2회, 앵커 20문항 혼합(정확도 90% 미만이면 실행 무효).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class JudgeItem:
    blind_id: str
    rubric: str
    character_sheet: dict
    probe_text: str
    response_text: str
    target: dict = field(default_factory=dict)  # 정답 값, 허용 표현, 오답, non_events 등


@dataclass
class JudgeResult:
    blind_id: str
    rubric: str
    status: str  # scored | pending | error
    score: float | None = None
    evidence: str = ""
    reason: str = ""
    judge_model: str = ""


class Judge(ABC):
    name = "abstract"
    family = ""

    @abstractmethod
    def score(self, item: JudgeItem) -> JudgeResult:
        ...


class NoJudge(Judge):
    """심판 없이 실행. 심판 대상 문항은 모두 pending으로 남는다."""

    name = "none"

    def score(self, item: JudgeItem) -> JudgeResult:
        return JudgeResult(item.blind_id, item.rubric, "pending", reason="LLM 심판 미구현")


class LLMJudge(Judge):
    """공급자 추상화 위의 LLM 심판. [미구현]"""

    name = "llm"

    def __init__(self, provider, rubric_version: str):
        self.provider = provider
        self.family = provider.family
        self.rubric_version = rubric_version

    def score(self, item: JudgeItem) -> JudgeResult:
        raise NotImplementedError("LLM 심판 미구현: qa 루브릭 파일(rubrics/)과 앵커 문항 확정 후 구현")


def build_judge(config: dict | None) -> Judge:
    t = (config or {}).get("type", "none")
    if t == "none":
        return NoJudge()
    if t == "llm":
        from .providers import build_provider
        return LLMJudge(build_provider(config["provider"]), config.get("rubric_version", "v0"))
    raise ValueError(f"알 수 없는 심판 type {t}")


def validate_role_separation(reference: dict | None, candidates: list[dict], judge: dict | None,
                             allow_same_family: bool = False) -> list[str]:
    """기준 이력 모델·심판 모델이 후보와 같은 계열인지 검사(명세 5.1, 6.3). 문제 목록을 돌려준다."""
    problems = []
    fams = {c.get("family", c["id"]) for c in candidates}
    ids = {c["id"] for c in candidates}
    if reference:
        if reference["id"] in ids:
            problems.append(f"기준 이력 모델 {reference['id']}이 후보에 포함됨(명세 5.1 위반)")
        elif reference.get("family", reference["id"]) in fams and not allow_same_family:
            problems.append(f"기준 이력 모델 계열 {reference.get('family')}이 후보 계열과 같음")
    if judge and judge.get("type") == "llm":
        jf = judge["provider"].get("family", judge["provider"]["id"])
        if jf in fams and not allow_same_family:
            problems.append(f"심판 계열 {jf}이 후보 계열과 같음(명세 6.3: 해당 후보 점수에 이 심판 사용 금지)")
    return problems
