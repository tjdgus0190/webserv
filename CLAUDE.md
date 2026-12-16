# 프로젝트: AI 캐릭터 챗 서비스 (가칭)

유저가 캐릭터와 세계관을 만들고 AI와 함께 이야기를 진행하는 캐릭터 챗 서비스.
레퍼런스 제품: 스캐터랩 zeta → 분석 문서 `docs/zeta-analysis.md`

## 차별화 방향 (요약)
1. 기억 시스템 & 캐릭터 일관성
2. 크리에이터 수익 분배 (유료 캐릭터/시나리오, 후원)
3. 투명한 콘텐츠·저작권 정책, 창작물 백업
4. 단일 구독 안에 재화를 포함해 이중 과금 체감 최소화

## 에이전트 팀 (`.claude/agents/`)
| 에이전트 | 역할 | 산출물 |
|---|---|---|
| planner | PRD, 우선순위, BM, 지표, 정책 | `docs/product/` |
| developer | 아키텍처, 구현, LLM·메모리·원가 | `docs/tech/`, 소스 코드 |
| designer | IA, 플로우, 디자인 시스템, 프로토타입 | `docs/design/`, `design/prototypes/` |
| qa | 테스트 전략, LLM 평가셋, 릴리스 게이트 | `docs/qa/`, `qa/evals/` |
| marketer | 포지셔닝, GTM, 크리에이터 시딩, 바이럴 | `docs/marketing/` |

## 작업 흐름
planner(PRD) → designer(플로우/화면) → developer(설계·구현) → qa(검증) → marketer(런칭 메시지)
- 기능 범위의 최종 기준은 planner의 PRD다.
- 안전(미성년자 보호, 개인정보, 위기 대화)은 모든 단계의 필수 항목이며 S1 이슈는 릴리스를 막는다.

## 규칙
- 문서는 한국어로 쓴다.
- 비밀키는 커밋하지 않는다.
- 외부 수치에는 출처를 단다.

## 코드 구조
- `harness/`: 장기 기억 평가 하네스 (Python). 명세는 `docs/qa/memory-eval-spec.md`, 시나리오는 `qa/evals/memory/`
  - 테스트: `cd harness && python3 -m unittest discover -s tests`
  - 실행 (Mock, API 키 불필요): `cd harness && python3 -m memeval run --auto`
- 아키텍처와 스택 제안: `docs/tech/architecture.md`
- `ai-village/`: 솔바람 마을 — AI 주민과 유대를 쌓는 1인칭 3D 정착 게임 프로토타입 (FastAPI + three.js + Ollama). 별도 프로젝트이며 상세 지침은 `ai-village/CLAUDE.md`
  - 실행 (Ollama 없이): `cd ai-village && LLM_MODE=mock python3 server.py` → http://localhost:8000
