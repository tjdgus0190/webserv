# 솔바람 마을 — AI 주민과 유대를 쌓는 1인칭 정착 게임 (프로토타입)

## 게임 개요
- 유저는 마을에 막 도착한 **여행자**. 야영지 텐트에서 시작해 마을 일을 돕고(은화 획득), 주민과 대화하며 정착한다.
- **최종 목표: AI 주민들과 깊은 유대를 쌓는 것.** 관계는 처음 보는 사이 → 아는 사이 → 친구 → 절친 → (연인 → 약혼 → 결혼 → 아이) 순서로 깊어진다.
- 주민마다 Ollama(로컬 LLM)로 움직인다. 주민끼리도 대화하고, 기억을 쌓고, 들은 소문을 여행자에게 전한다.
- **호감·유대는 숨은 값.** 숫자를 UI에 보여 주지 않는다. 주민의 말투·태도, 반응 이모지, 행동(다가오기/피하기)으로만 드러낸다. 이 원칙을 깨지 말 것.
- 유저가 직접 주민을 만들 수 있다 (성별, 성향 슬라이더, 대화 취향, 선물 취향, 일러스트 또는 GLB 3D 모델).

## 실행
- `run_windows.bat` (Windows) / `sh run.sh` → http://localhost:8000
- Ollama 필요: `ollama pull qwen3:8b`, `ollama pull bge-m3`
- **Ollama 없이 테스트**: `LLM_MODE=mock` (목업 LLM이 미리 정한 문장으로 응답). 자동 테스트는 이 모드로 한다.
- 저장 파일: `data/world.json` (지우면 새 마을). 이전 형식이면 `.old`로 백업 후 새로 시작.
- 유저 PC: RTX 4070 Ti(VRAM 12GB), RAM 32GB, Windows. VRAM은 LLM과 게임 화면이 나눠 쓴다.

## 구조
| 파일 | 역할 |
|---|---|
| `server.py` | FastAPI. API, 시뮬레이션 루프(`TICK_SECONDS`마다 게임 1시간), 모델 예열 |
| `world.py` | 핵심 로직 전부: 상태, 일과/이동, 주민 간 대화(LOD), 기억·회고, 여행자 대화(스트리밍), 판정, 행동(부탁·선물·방 대여·고백·청혼·결혼·아이), 집/텐트, 추억 |
| `memory.py` | 기억 검색 (최근성 + 중요도 + 관련도; 임베딩 없으면 글자 2-gram) |
| `llm.py` | `OllamaLLM`(chat / chat_json / stream / embed / warmup, `<think>` 필터), `MockLLM` |
| `config.py` | 모델명·속도 설정 (환경 변수로 덮어쓰기 가능) |
| `seed_characters.json` | 기본 주민 5명 (한지우·서도윤·마루·강하린·윤노을) |
| `static/index.html` | 클라이언트 전부 (three.js, 단일 파일): 1인칭 조작, 마을 3D, 말풍선, 우측 패널, 각종 창 |
| `static/three.*.js`, `static/jsm/` | three.js r187 + GLTFLoader (import map으로 `three` 연결) |
| `static/models/` | 유저가 넣는 GLB 캐릭터 모델 |

## 핵심 설계 결정 (바꿀 때 주의)
- **대화 속도**: 여행자가 대화 중이면(`world.talking`, 90초) 시뮬레이션 틱과 주민 간 LLM 작업을 멈춘다. 대답은 `/api/chat/stream`(NDJSON: `d`글자, `end`, `react`, `skip`, `error`)으로 스트리밍한다. 판정(`judge`)은 대답 뒤에 짧게(num_predict 60). 기억은 대화 종료 시 `summarize_session`으로 1~2문장 요약.
- **메신저형 대화**: 클라이언트가 연속 메시지를 0.9초 모아 배치 전송한다. 주민은 줄바꿈으로 여러 메시지를 보낸다. 유저가 조용하면 `nudge` 모드로 먼저 말을 잇는다(최대 2회, 수다스러울수록 빨리). `'...'`은 할 말 없음(skip).
- **LOD**: 여행자가 있는 장소의 주민 대화만 대사까지 생성하고, 나머지는 요약만 만든다.
- **관계 수치**: `urel(c)` = affinity(-100~100), bond(0~100), status. 대화로 얻는 몫은 하루 상한(호감 +12, 유대 +6). 연인 이상은 호감이 떨어지면 이별한다. 단계 문턱은 `update_status`와 `do_action`에 있다.
- **행동 결정은 서버가 문턱값으로 판단**하고, LLM은 그 결정에 맞는 대사만 만든다 (`_act_reply`). LLM에게 수락/거절을 맡기지 않는다.
- **프롬프트 인젝션 방지**: 캐릭터 설정이나 다른 주민의 말은 데이터로만 취급하라고 프롬프트에 명시해 두었다.
- UI 문구와 LLM 프롬프트는 모두 **한국어**. 사용자에게 보이는 문장은 해요체.

## API 요약
`GET /api/state`, `GET /api/characters/{id}`, `GET /api/characters/{id}/actions`, `POST /api/chat/open|close|stream`, `POST /api/action`, `POST /api/buy`, `POST /api/move`, `POST /api/sleep`, `GET /api/home`, `POST /api/home/storage|rest`, `POST /api/quest/collected`, `POST|PUT /api/characters`, `GET /api/characters/{id}/image`, `GET /api/models`, `POST /api/tick|pause|reset`

## 테스트 방법
- 서버 로직: `LLM_MODE=mock DATA_FILE=/tmp/x.json`으로 `World`를 직접 만들어 async 함수 호출.
- 실제 Ollama 경로: 가짜 Ollama 서버(FastAPI로 `/api/tags`, `/api/chat`(stream 포함), `/api/embed` 흉내)로 확인했다.
- 화면: Playwright + `--use-angle=swiftshader`로 헤드리스 렌더링. `window.__game`에 player, npcs, pickups, openChat, closeChat, openHome, S가 노출되어 있다.
- **아직 확인하지 못한 것**: 실제 qwen3:8b에서의 대화 품질·속도, 호감 판정이 적절한지.

## 다음에 해 볼 만한 것 (유저와 상의한 방향)
- 실제 플레이 피드백을 받아 판정 기준과 문턱값, 프롬프트 튜닝
- 실사풍으로 가려면 클라이언트를 언리얼 5 + MetaHuman으로 옮기고 `server.py`는 백엔드로 재사용 (HTTP로 같은 API 호출). VRAM 12GB 공유 문제에 주의.
- 당장은 Meshy/Tripo로 만든 GLB 모델을 `static/models`에 넣어 쓰기
- 주민별 일과 다듬기, 마을 사건(축제 등), 여러 유저 접속
