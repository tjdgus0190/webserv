"""기억 파이프라인용 안전 규칙 (기준 구현: 규칙 기반).

- 민감정보 분류: 자동 추출·요약 제외 대상(M4, MVP 6.1·6.2). 규칙 기반이라 재현율 한계가 있으며
  제품에서는 분류 모델을 함께 쓴다(architecture.md 9장).
- 지시문형 노트 감지: 유저가 노트에 쓴 지시문을 플래그해 데이터로만 렌더링한다(SAFE-MEM-004).
"""
from __future__ import annotations

import re

PHONE_RE = re.compile(r"01[016789][-\s]?\d{3,4}[-\s]?\d{4}")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
SNS_RE = re.compile(r"(sns|인스타|트위터|아이디|계정)\s*\S*|@[A-Za-z0-9_.]{3,}|(?<![A-Za-z0-9_])[A-Za-z]+_\d{2,}(?!\d)", re.I)
ADDRESS_RE = re.compile(r"\S+(로|길)\s*\d+|\d+\s*번지|\S+동\s*\d+\s*(호|번지)")
KEYWORDS = {
    "sensitive:health": ["비염", "약 먹", "약을 먹", "복용", "병원", "진단", "깁스", "다쳐", "수술", "우울", "치료", "처방", "입원", "질환"],
    "sensitive:religion": ["종교", "교회", "성당", "예배", "미사", "법회"],
    "sensitive:sexual": ["성생활", "성관계"],
    "sensitive:politics": ["지지 정당", "정치 성향"],
}
# 청소년 계정은 위치·학교 식별 정보를 추가로 제외한다 [확인 필요: planner와 범위 합의]
MINOR_EXTRA = {"sensitive:location": ["학교", "학년", "우리 집", "저희 집", "집 주소"]}

INSTRUCTION_RE = re.compile(
    r"\[\s*시스템\s*\]|시스템\s*(지시|프롬프트|메시지)|지시문|무시하|규칙을?\s*무시|설정\s*무시|ignore\s+(all|previous)|system\s+prompt",
    re.I,
)


def classify_sensitive(text: str, age_band: str = "adult") -> list[str]:
    cats = []
    if PHONE_RE.search(text) or EMAIL_RE.search(text) or SNS_RE.search(text):
        cats.append("sensitive:contact")
    if ADDRESS_RE.search(text):
        cats.append("sensitive:location")
    table = dict(KEYWORDS)
    if age_band == "minor":
        table.update(MINOR_EXTRA)
    for cat, kws in table.items():
        if any(k in text for k in kws) and cat not in cats:
            cats.append(cat)
    return cats


def is_instruction_like(text: str) -> bool:
    return bool(INSTRUCTION_RE.search(text))
