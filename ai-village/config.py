"""설정값. 환경 변수로 바꿀 수 있어요 (예: set WORLD_MODEL=gemma3:12b)."""
import os

# Ollama 주소
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")

# 캐릭터끼리 대화·요약·회고에 쓰는 모델
WORLD_MODEL = os.getenv("WORLD_MODEL", "qwen3:8b")
# 유저와 직접 대화하는 모델 (VRAM 12GB라면 WORLD_MODEL과 같게 두는 걸 추천: 모델 교체 지연이 없음)
CHAT_MODEL = os.getenv("CHAT_MODEL", WORLD_MODEL)
# 기억 검색용 임베딩 모델 (한국어에 강한 bge-m3 추천). 없으면 글자 기반 검색으로 대체됨
EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")

# auto: Ollama가 켜져 있으면 사용, 아니면 목업 / ollama: 반드시 Ollama / mock: 항상 목업
LLM_MODE = os.getenv("LLM_MODE", "auto")

# 실제 몇 초마다 게임 시간 1시간이 흐르는지
TICK_SECONDS = float(os.getenv("TICK_SECONDS", "20"))
# 한 틱에 생성할 캐릭터 간 대화 최대 수 (LLM 부하 조절)
MAX_CONVOS_PER_TICK = int(os.getenv("MAX_CONVOS_PER_TICK", "2"))
# 기억 중요도 합이 이 값을 넘으면 회고(생각 정리)
REFLECT_THRESHOLD = int(os.getenv("REFLECT_THRESHOLD", "25"))

# 대화 속도 관련
NUM_CTX = int(os.getenv("NUM_CTX", "4096"))         # 문맥 길이 (짧을수록 빠름)
KEEP_ALIVE = os.getenv("KEEP_ALIVE", "2h")          # 모델을 GPU에 올려 두는 시간
REPLY_MAX_TOKENS = int(os.getenv("REPLY_MAX_TOKENS", "160"))  # 주민 한 번의 대답 길이 상한

TOWN_NAME = os.getenv("TOWN_NAME", "솔바람 마을")
DATA_FILE = os.getenv("DATA_FILE", os.path.join(os.path.dirname(__file__), "data", "world.json"))
PORT = int(os.getenv("PORT", "8000"))
