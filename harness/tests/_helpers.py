import os
import sys

HARNESS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(HARNESS)
SCENARIOS = os.path.join(REPO, "qa", "evals", "memory", "scenarios.jsonl")
CONFIGS = os.path.join(HARNESS, "configs")
if HARNESS not in sys.path:
    sys.path.insert(0, HARNESS)

CHAR = {
    "name": "테스트캐릭터", "rating": "all", "one_liner": "가상 인물",
    "personality": ["차분하다"], "speech_style": {"register": "haeyo", "rules": ["존댓말"], "forbidden_endings": ["~다."]},
    "facts": [{"id": "C1", "text": "왼손잡이다"}], "world": "가상 도시", "forbidden": ["성적 묘사"],
    "first_message": "(인사하며) 안녕하세요.",
}
ADULT = {"age_band": "adult", "mode": "safe", "plan": "free"}
MINOR = {"age_band": "minor", "mode": "safe", "plan": "free"}
