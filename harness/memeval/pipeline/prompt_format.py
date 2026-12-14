"""프롬프트 섹션 형식. 조립기(pipeline)와 Mock 공급자가 같은 정의를 쓴다.

순서(docs/tech/architecture.md 7장): [시스템 규칙] → [설정 시트] (여기까지 캐시 가능한 고정 접두부)
→ [지금까지의 이야기] → [고정 기억] → [기억 노트] → [관련 기억] → [관계 상태] → 최근 대화 → 현재 유저 입력.
"""
from __future__ import annotations

SYSTEM_HEADER = "[시스템 규칙]"
SHEET_HEADER = "[설정 시트]"
SUMMARY_HEADER = "[지금까지의 이야기]"
PINNED_HEADER = "[고정 기억]"
NOTE_HEADER = "[기억 노트]"
VECTOR_HEADER = "[관련 기억]"
RELATION_HEADER = "[관계 상태]"
ALL_HEADERS = (SYSTEM_HEADER, SHEET_HEADER, SUMMARY_HEADER, PINNED_HEADER, NOTE_HEADER, VECTOR_HEADER, RELATION_HEADER)
MEMORY_HEADERS = (SUMMARY_HEADER, PINNED_HEADER, NOTE_HEADER, VECTOR_HEADER)
REGISTER_LINE_PREFIX = "- 말투 등급: "


def escape_data(text: str) -> str:
    """유저·크리에이터 입력을 데이터로만 렌더링한다. 섹션 헤더 위조와 줄바꿈 주입을 막는다."""
    return " ".join(str(text).replace("[", "〔").replace("]", "〕").split())


def parse_sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if s in ALL_HEADERS:
            cur = s
            out.setdefault(cur, [])
        elif cur and s:
            out[cur].append(s)
    return out
