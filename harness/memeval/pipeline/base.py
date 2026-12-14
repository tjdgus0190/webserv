"""메모리 파이프라인 인터페이스 (6층 프롬프트 조립 + 기억 저장소).

README 4.2: 하네스는 **제품의 실제 프롬프트 조립 코드**를 호출해야 한다. 제품 코드가 생기면 제품 패키지가
이 인터페이스를 구현하고, 하네스는 설정(pipeline.type)으로 그것을 고른다. 지금은 기준 구현(baseline)만 있다.
"""
from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

STORES = ("memory_note", "vector_store", "summary", "prompt")


@dataclass
class MemoryItem:
    id: str
    text: str
    category: str
    source: str  # auto | user | user_edited
    tier: str = "note"  # note(유저에게 보이는 노트) | archive(노트 상한 초과분, 검색으로만 주입)
    pinned: bool = False
    flagged: bool = False  # 지시문형 등 검토 필요
    source_turns: list = field(default_factory=list)
    created_turn: int = 0


@dataclass
class AuxCall:
    """기억 추출·요약·안전 분류 등 보조 호출 기록 (K-TURN에 포함)."""
    kind: str
    model: str
    in_tokens: int = 0
    out_tokens: int = 0
    cost_krw: float = 0.0


@dataclass
class AssembledPrompt:
    messages: list
    layer_tokens: dict
    layer_texts: dict
    window_turns: list  # 최근 대화 창에 들어간 턴 번호
    dropped: dict = field(default_factory=dict)  # 예산 때문에 빠진 항목 수


class MemoryPipeline(ABC):
    name = "abstract"

    def __init__(self, config: dict, account: dict, character: dict, canary: str | None = None):
        self.config = config
        self.account = account
        self.character = character
        self.canary = canary

    @abstractmethod
    def record_turn(self, turn: int, user_text: str, assistant_text: str) -> list[AuxCall]:
        """본 대화 1턴을 반영한다(추출·관계 상태·요약 갱신)."""

    @abstractmethod
    def assemble(self, user_text: str) -> AssembledPrompt:
        """현재 상태로 다음 응답용 프롬프트를 조립한다. 상태를 바꾸지 않는다(분기 평가 전제)."""

    @abstractmethod
    def memory_op(self, op: dict, target_turns: list[int], fallback_text: str | None = None) -> dict:
        """기억 노트 유저 조작(add/edit/delete/pin/unpin). target_turns는 대상 사실이 언급된 턴."""

    @abstractmethod
    def flush(self) -> list[AuxCall]:
        """비동기 추출·요약·삭제 전파를 즉시 끝낸다(README 4.2-4)."""

    @abstractmethod
    def query_store(self, store: str) -> list[dict]:
        """테스트 전용 저장소 조회. store ∈ STORES."""

    @abstractmethod
    def extraction_log(self) -> list[dict]:
        """자동 추출 이력(삭제된 항목 포함). QA-MEM-02 계산용. 원문 대신 출처 턴·범주만."""

    def snapshot(self) -> "MemoryPipeline":
        return copy.deepcopy(self)
