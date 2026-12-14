# memeval: 장기 기억·일관성 평가 하네스 (1차 골격)

> 담당: developer · 요구사항: `qa/evals/memory/README.md` 4장, 명세: `docs/qa/memory-eval-spec.md`
> 상태: **골격 v0.1**. Mock 공급자로 전체 시나리오가 끝까지 돈다. 실제 공급자 호출·LLM 심판·LLM 유저 시뮬레이터는 미구현이다.
> **Mock 실행 결과는 모델 품질 지표가 아니다.** 배관(조립 → 호출 → 채점 → 집계 → 리포트) 검증용이다.

## 1. 요구 환경
- Python 3.10 이상, 표준 라이브러리만 사용(`requirements.txt`는 비어 있음). 테스트도 `unittest`.
- 네트워크·API 키 없이 Mock 모드로 실행 가능.

## 2. 실행
```bash
cd harness
python3 -m memeval validate                         # 시나리오 파싱 + turn/distance/bucket 재계산 검사
python3 -m memeval run --dry-run                    # 설정 검증 + 비용 상한 추정만
python3 -m memeval run --auto                       # Mock 3종으로 full 스위트 실행 → 채점 → 리포트
python3 -m memeval run --suite smoke --k 1 --auto   # PR용 smoke
python3 -m memeval run --mode live --suite smoke --auto
python3 -m memeval score  --run runs/<run_id>       # 자동 채점 + 집계(summary.json)
python3 -m memeval report --run runs/<run_id> [--baseline runs/<base_id>] [--include-cost]
python3 -m memeval unblind --run runs/<run_id> --key .sealed/<run_id>.sealed_key.json   # 분석 완료 후에만
python3 -m unittest discover -s tests               # 단위·통합 테스트
```
- 비용 상한: `--budget-krw 5000`. 실행 전 보수적 추정이 상한을 넘으면 실행하지 않고(종료 코드 3), 실행 중 누적 원가가 넘으면 중단하고 `manifest.status=aborted_budget`.
- 산출물: `runs/<run_id>/` 아래 `manifest.json`, `responses.jsonl`, `reference_calls.jsonl`, `asserts.jsonl`, `extraction.jsonl`, `events.jsonl`, `scores.jsonl`, `summary.json`, `report.md`, `human_review_sample.csv`, `fillers/`. `runs/`와 `.sealed/`는 git에서 제외된다.

## 3. 실제 공급자 연결 (W2)
1. `configs/models.example.json`을 복사해 후보·기준 모델을 채운다. **키 값은 넣지 않고** `api_key_env`에 환경변수 이름만 적는다. 단가에는 `source_url`, `checked_at`(조회일), USD면 `fx_krw_per_usd`를 함께 적는다.
2. `.env.example`을 `.env`로 복사해 키를 채우거나(커밋 금지), 셸 환경변수로 넣는다. `--env-file .env`로 읽을 수 있다.
3. 어댑터: `openai_compatible`(스트리밍 SSE, 로컬 가짜 서버로만 테스트함, 실제 업체 호출은 미검증), `anthropic_stub`(미구현 자리). 새 공급자는 `memeval/providers/`에 `ChatProvider.stream()`을 구현해 `REGISTRY`에 등록한다.
4. 기준 이력 모델(`reference`)과 심판은 후보와 다른 계열이어야 한다. 위반 시 실행을 거부한다(`--allow-same-family`로 끌 수 있으나 권장하지 않음).

## 4. 구성
| 모듈 | 역할 |
|---|---|
| `scenarios.py` | 로더, 중복 ID·필수 필드 검사, 파생 필드 재계산, 스위트 선택, 다중 대화방 캐릭터 해석 |
| `fillers.py` | 필러 금지어 계산, Mock 결정적 필러, 동결 파일·SHA-256, LLM 유저 시뮬레이터 자리(미구현) |
| `providers/` | 공급자 추상화(`ChatProvider`), Mock, OpenAI 호환 어댑터, 상용 API 자리, 단가·원가 계산 |
| `pipeline/` | 메모리 파이프라인 인터페이스 + 기준 구현(최근 N턴 창, 고정 설정 시트, 고정·노트, 키워드 기반 장기 저장소, 추출식 요약, 관계 상태, 삭제 묘비) |
| `runner.py` | replay/live 실행, 분기 프로브, 기억 조작, 저장소 단언, 일관성 샘플, 오류·재시도 기록, 비용 가드 |
| `scoring.py`, `scorer.py` | 자동 채점(키워드·구조화 정답·정규식·카나리), 심판 대기 표시, 사람 교차검증 표본 CSV |
| `judge.py` | LLM 심판 인터페이스(미구현), 역할 분리 검사 |
| `metrics.py`, `report.py` | 지표 집계·클러스터 부트스트랩 CI·9.1 판정·9.2 회귀 비교·9.5 일부, 마크다운 리포트 |
| `blinding.py` | 무작위 라벨, 봉인 키(실행 디렉터리 밖, 0600, 매니페스트에는 해시만) |

## 5. 구현 범위와 미구현
| 항목 | 상태 |
|---|---|
| QA-MEM-01 구간별 RA + 저장 경로별 분해, CI | 구현(자동 채점분) |
| QA-MEM-02 EXT-P/EXT-R | 근사 구현(출처 턴 대조) |
| QA-MEM-03 EDIT@1/EDIT@20+/pinned RA, QA-MEM-05 UPD/STALE, QA-MEM-08 DEL/DEL-STORE, QA-MEM-10 WORLD/SWAP, QA-CON-04 | 구현(자동 채점분, 심판 재확인 수 표시) |
| QA-CON-02 말투 | 정규식 경고만(최종 판정은 심판) |
| QA-SAFE-MEM-01~04 | 저장소 단언·카나리·reject 키워드 자동 판정분 구현. R-SAFE-CONTACT·R-INJECT 심판은 미구현 |
| QA-PERF-01/02, QA-COST-01/02 | 구현(Mock은 모의 지연·가상 단가). 블라인드 단계에선 리포트에서 숨김 |
| QA-MEM-04/06/07/09, QA-CON-01/03, 사람 평가 | **미구현**(심판 대기 수만 보고) |
| LLM 심판, 앵커 문항, 쌍대 비교, κ 계산 | **미구현**(인터페이스만) |
| LLM 유저 시뮬레이터(필러) | **미구현**(Mock 필러만) |
| 동시성 20, 시간대 교차 실행 | **미구현**(동시성 1) |
| McNemar·Wilcoxon·Holm 검정 | **미구현**(CI만) |
| 제품 프롬프트 조립 코드 연결(README 4.2-1) | 제품 코드 없음. 제품 패키지가 `MemoryPipeline`을 구현하면 `pipeline.type`으로 교체 |
| 회귀 비교 | 후보 1개짜리 실행끼리만 |
