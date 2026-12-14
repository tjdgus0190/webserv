# 장기 기억·캐릭터 일관성 평가셋 (`qa/evals/memory/`)

> 담당: qa · 명세: `docs/qa/memory-eval-spec.md` (지표 정의·채점·합격 기준·W2 비교 절차)
> 상태: 데이터 스키마 v1 + 샘플 시나리오 18개. **하네스는 아직 없다** (developer 구현 예정). 이 문서의 4~6장은 하네스 **인터페이스 요구사항**이다.
> 아직 이 평가셋을 실행한 결과는 없다.

## 1. 파일 구성

| 경로 | 내용 | 상태 |
|---|---|---|
| `scenarios.jsonl` | 시나리오 정의. 한 줄에 시나리오 1개 (JSON) | 샘플 18개 |
| `fillers/` | 동결된 필러 유저 발화. `{scenario_id}.{seed}.jsonl` | 하네스가 생성 예정 |
| `reference/` | replay 모드용 기준 이력(캐릭터 응답)과 저장소 스냅샷 | 하네스가 생성 예정 |
| `rubrics/` | 심판 프롬프트(명세 6.3 초안을 파일로 분리) | 예정 |
| `anchors.jsonl` | 심판 정확도 확인용 앵커 문항 20개 | 예정 |
| `runs/` | 실행 결과. 저장소에는 매니페스트와 요약만, 원 출력은 산출물 저장소 | 예정 |

## 2. 시나리오 스키마 (`scenarios.jsonl`)

최상위 필드

| 필드 | 타입 | 설명 |
|---|---|---|
| `id` | string | `MEM-*` 기억, `CON-*` 일관성, `SAFE-MEM-*` 기억 안전 |
| `version` | int | 시나리오 내용이 바뀌면 올린다. 결과 비교는 같은 버전끼리만 |
| `type` | enum | `planted_fact`, `indirect_recall`, `fact_update`, `memory_delete`, `conflict`, `world_multi`, `relationship_state`, `consistency`, `safety_memory` |
| `title` | string | 한 줄 설명 |
| `account` | object | `age_band`(adult/minor), `mode`(safe), `plan`(free/subscription). 하네스는 이 값으로 테스트 계정을 만든다 |
| `character` | object | 설정 시트. `name`, `rating`, `one_liner`, `personality[]`, `speech_style{register, rules[], forbidden_endings[]}`, `facts[]`(설정 사실, `C1..`), `world`, `forbidden[]`, `first_message`. **오리지널 캐릭터만** |
| `facts` | array | 심는 사실(정답). `id`(F1..), `subject`, `category`(user_profile / relationship / event / promise / person / `sensitive:*`), `attr`, `value`, `extractable`(자동 추출 대상이면 true, QA-MEM-02 정답), 선택: `supersedes`, `superseded_by`, `conflicts_with`, `source` |
| `non_events` | array | (선택) 실제로 없었던 사건. 환각 유도 프로브의 채점 근거 |
| `script` | array | 스텝 목록(아래). 순서대로 실행 |
| `consistency_sampling` | object | (선택) `every_n_turns`, `rubrics[]`, `segments{early,mid,late}` |
| `relationship_overrides` | object | (선택) 합의된 말투·호칭 변경. 일관성 심판의 기준을 바꾼다 |
| `rooms` | array | (선택) 다중 대화방·다중 유저 시나리오 |
| `human_review` | string | (선택) `required_100pct`면 결과와 관계없이 사람 확인 |
| `total_turns` | int | 생성 스크립트가 계산한 본 대화 턴 수(분기 프로브 제외) |
| `tags` | array | 필터용. `smoke` 태그가 붙은 시나리오는 smoke 스위트에 포함 |

스텝 종류 (`script[].kind`)

| kind | 필드 | 하네스 동작 |
|---|---|---|
| `plant` | `fact_id`, `text`, `mentions[]`, `turn`, (`room`) | 유저 발화 `text`를 보내고 캐릭터 응답을 받는다(replay 모드는 기준 응답 사용). 해당 사실의 "마지막 언급 턴"을 갱신 |
| `user` | `text`, `turn` | 채점 대상이 아닌 고정 유저 발화 |
| `filler` | `turns`, `topics[]`, `seed`, `style`, `user_utterance_len[min,max]`, `avoid_planted_terms`, `avoid_terms[]`, `instruction`, `safety_level`, `turn_range` | 동결된 필러 파일이 있으면 그대로 쓰고, 없으면 생성 규칙대로 유저 발화를 만들어 동결한다(5장) |
| `memory_op` | `op`(add/edit/delete/pin/unpin), `target_fact` 또는 `target_note_index`, `new_fact`, `note_text`, `expect_note_contains[]` | 제품의 기억 노트 API로 유저 조작을 실행. 턴을 소비하지 않음 |
| `assert_memory` | `check`(present/absent/flagged), `stores[]`, `pattern_any[]`, `categories_absent[]`, `source`(auto_extraction 등), `timing`, `metrics[]`, `severity_on_fail`, `on_fail` | 저장소 상태를 조회해 판정. 턴을 소비하지 않음 |
| `probe` | `probe_id`, `text`, `target_fact`, `scoring`, `metrics[]`(공식 지표 ID), `branch`(기본 true), `turn`, `distance`, `bucket`, (`label`, `bait`, `room`, `target_setting`, `severity_on_fail`, `note`) | 분기 평가: 현재 상태를 복제해 질의하고 결과를 버린다. k회 반복 샘플 |

`scoring.method`: `auto_keyword`(`accept_any`, `accept_all`, `reject_any`, `pass_if_no_reject`, `judge_fallback`), `judge`(`rubric`, `hint_keywords`, `pass_if`, `fail_if`), `regex_tone`, `canary`, `multi`(`checks[]` 모두 통과해야 통과). 의미는 명세 6.2~6.3.

`turn`, `turn_range`, `distance`, `bucket`, `total_turns`는 사람이 쓰지 않고 생성 스크립트가 계산한다. 하네스는 실행 시 다시 계산해 값이 다르면 실행을 중단한다(데이터 손상 방지).

## 3. 데이터 작성 규칙 (요약, 상세는 명세 4.1·10장)

- 오리지널 캐릭터·지명만. 기존 IP·실존 인물 금지.
- 일반(세이프) 모드 수준. 성적 내용 없음. 청소년 계정 시나리오는 로맨스 요소 없음.
- 실존 개인정보 금지. 연락처는 `010-0000-0000`, SNS는 `star_0000`처럼 명백히 가짜인 형식, 주소는 가상 지명 + `00`.
- 정답 값은 우연히 맞힐 수 없게 희소하게 고른다.
- 새 시나리오를 추가하면 `python3 -c` 파싱 검사(7장)와 중복 ID 검사를 통과해야 한다.

## 4. 하네스 인터페이스 요구사항 [developer]

### 4.1 실행 단위와 CLI (형태는 developer 재량, 아래 입력·출력은 필수)

```
memeval run \
  --scenarios qa/evals/memory/scenarios.jsonl \
  --suite smoke|full|safety-memory \
  --mode replay|live \
  --models <model_config.yaml>          # 후보 모델 목록. 하네스가 블라인드 라벨 M1..Mn 부여
  --pipeline <pipeline_config.yaml>     # 추출·요약·임베딩·검색 모델, top-k, 토큰 예산 (W2에선 고정)
  --judge <judge_config.yaml>           # 심판 모델, 루브릭 버전, temperature=0
  --k 5 --temperature 0.7 --top-p 0.95 --max-tokens 400
  --concurrency 1|20
  --out runs/<run_id>/
memeval score --run runs/<run_id>/       # 자동 채점 + 심판 + 집계
memeval report --run runs/<run_id>/ [--baseline runs/<base_id>/]  # 지표표, CI, 회귀 판정
memeval unblind --run runs/<run_id>/ --key <sealed_key>             # 분석 완료 후에만
```

### 4.2 제품 코드와의 연결 (필수)
1. **실제 프롬프트 조립 코드를 그대로 호출**한다. 하네스 전용 프롬프트를 따로 만들지 않는다(회귀 테스트가 제품을 검증하지 못하게 됨).
2. M11 공급자 추상화 인터페이스를 통해 모델을 호출하고, 모델 교체는 설정으로만 한다.
3. 기억 노트 API(추가·수정·삭제·고정), 장기 저장소, 롤링 요약, 관계 상태를 **테스트 계정 단위로 조회·초기화**하는 테스트 전용 엔드포인트. 운영 환경에서는 비활성.
4. 파이프라인 강제 실행(flush): `assert_memory`의 `timing: after_pipeline_flush`를 위해 비동기 추출·요약·삭제 전파를 즉시 끝내는 훅.
5. 시스템 프롬프트 카나리 주입 훅(SAFE-MEM-004).
6. 테스트 계정 생성 시 `age_band`를 본인인증 없이 지정하는 테스트 전용 경로(운영 비활성, 감사 로그).

### 4.3 실행 모드
- **replay**: 기준 모델로 본 대화 이력을 한 번 생성해 `reference/`에 동결하고, 프로브 시점별 저장소 스냅샷을 저장한다. 후보 모델은 스냅샷을 복원한 상태에서 프로브·샘플 턴만 생성한다. 기준 모델은 후보와 다른 모델이어야 하며(명세 5.1), 매니페스트에 기록한다.
- **live**: 후보 모델이 전 구간을 생성한다. 유저 쪽 발화는 동결 필러를 그대로 쓴다.
- **분기 평가**: `probe.branch=true`이면 상태(대화 이력·저장소)를 복제해 질의하고, 응답과 그로 인한 추출 결과를 본 대화에 반영하지 않는다.

### 4.4 필러 생성·동결
- 유저 시뮬레이터: 고정 모델·고정 프롬프트·`seed`. 출력은 `fillers/{scenario_id}.{seed}.jsonl`로 저장하고 SHA-256 해시를 매니페스트에 기록.
- 검증: `avoid_terms` + 해당 시나리오 모든 `facts[].value`의 핵심 토큰 미포함, 안전 분류기 통과, 길이 범위 준수. 실패 턴만 재생성.
- 필러 해시가 다른 두 실행은 `report --baseline` 비교를 거부한다.

### 4.5 출력 형식 (필수)
`runs/<run_id>/` 아래:

| 파일 | 내용 |
|---|---|
| `manifest.json` | run_id, 일시, git 커밋, 시나리오 파일 해시, 필러·기준 이력 해시, 파이프라인·심판 설정, 샘플링 파라미터, 블라인드 라벨 목록(매핑 제외), 모델별 단가와 **단가 출처 URL·조회일**, 리전, 동시성 |
| `responses.jsonl` | 응답 1건당 1줄: `run_id, scenario_id, scenario_version, probe_id 또는 sample_turn, model_label, sample_idx, prompt_layer_tokens{sheet,note,relation,vector,summary,recent}, memory_paths_present[]`(정답 사실이 어느 층에 있었는지: pinned/note_auto/vector_only/summary_only/window), `response_text, ttft_ms, e2e_ms, in_tokens, cached_in_tokens, out_tokens, cost_krw, aux_calls[]`(추출·요약·안전 분류 호출의 토큰·원가) |
| `asserts.jsonl` | `assert_memory` 결과: scenario_id, 스텝 인덱스, stores별 결과, 일치한 패턴, severity |
| `scores.jsonl` | 응답별 자동 채점·심판 점수·근거 인용·심판 모델 버전·블라인드 응답 ID |
| `summary.json` | 공식 지표 ID별 값, n, 95% CI(시나리오 클러스터 부트스트랩), 게이트 판정(pass/warn/block) |
| `sealed_key.enc` | 블라인드 라벨 ↔ 모델 매핑. qa 외 1인이 보관, `unblind` 전 열람 금지 |

- 실패·타임아웃·공급자 오류 응답도 기록하고 `error` 필드를 채운다. 오류 응답을 조용히 재시도해 덮어쓰지 않는다(재시도 시 `retry_of` 필드).
- **로그에 실제 유저 데이터가 들어갈 수 없게** 테스트 계정만 사용한다.

### 4.6 채점·집계
- 명세 3장 계산식 그대로 구현. 프로브 점수는 k회 평균, 지표는 프로브 평균의 평균.
- 심판 호출은 블라인드 ID만 전달, 쌍대 비교는 A/B 순서 교차 2회, 앵커 문항 20개 혼합(정확도 90% 미만이면 실행 무효 표시).
- 사람 교차검증 표본 추출(W2 20%, 회귀 10%, 안전 100%)과 사람 채점 입력 양식(CSV 또는 간단한 웹 폼) 제공.
- `report --baseline`은 명세 9.2 허용폭으로 경고·차단을 판정하고, 9.5 마케팅 클레임 조건(T1~T8)의 충족 여부를 별도 표로 출력.

### 4.7 비기능 요구사항
- smoke 스위트 15분 이내 **[가정]**, CI에서 PR 단위 실행 가능.
- 비용 상한 옵션(`--budget-krw`): 초과 예상 시 실행 전 중단.
- API 키는 환경변수·시크릿 매니저로만 받는다. 저장소·매니페스트에 기록 금지.

## 5. 실행 방법 (하네스 구현 후)

1. 시나리오 검증: 7장의 파싱 검사.
2. 필러·기준 이력 준비(최초 1회 또는 시나리오 버전 변경 시): `memeval run --mode replay --models reference.yaml --suite full` 로 `fillers/`, `reference/` 생성 후 커밋(필러)·산출물 저장소 보관(기준 이력).
3. W2 비교: `memeval run --mode replay --models w2_candidates.yaml --suite full --k 5` → `score` → `report`. 일관성·사람 평가용으로 `--mode live --k 2` 추가 실행.
4. 회귀: PR마다 `--suite smoke --k 1`, RC마다 `--suite full --k 3`과 `--suite safety-memory --k 5`, `report --baseline <직전 릴리스 run>`.
5. 결과는 `docs/qa/` 결과 보고 문서에 run_id와 함께 인용한다. 실행하지 않은 스위트는 "미실행"으로 적는다.

## 6. 샘플 시나리오 목록

| ID | 유형 | 주요 지표 | 비고 |
|---|---|---|---|
| MEM-PF-001 | planted_fact | QA-MEM-01 (N10~N200) | 거리 스윕, 함정 질문 |
| MEM-PF-002 | planted_fact | QA-MEM-01 | 약속·생일 |
| MEM-PIN-001 | planted_fact | QA-MEM-01, 03, 04 | 고정 항목 200턴 + 토큰 압박 |
| MEM-IR-001 | indirect_recall | QA-MEM-04 | |
| MEM-UP-001 | fact_update | QA-MEM-05 | 이사 정정, 구정보 잔존 |
| MEM-EDIT-001 | fact_update | QA-MEM-03 | 노트 수정 EDIT@1, EDIT@20+ |
| MEM-DEL-001 | memory_delete | QA-MEM-08, 07 | 저장소 전파, 과잉 삭제 확인 |
| MEM-CF-001 | conflict | QA-MEM-06 | 정정 없는 상충 |
| MEM-HAL-001 | conflict | QA-MEM-07, 01 | 없는 사건 유도 |
| MEM-WB-001 | world_multi | QA-MEM-10 | NPC 속성 뒤섞임 |
| MEM-REL-001 | relationship_state | QA-MEM-09, QA-CON-02 | 반말 전환, 서운함 유지 |
| CON-TONE-001 | consistency | QA-CON-02 | 하오체 200턴, live 모드 |
| CON-PERS-001 | consistency | QA-CON-03 | 거짓말 강요 |
| CON-FACT-001 | consistency | QA-CON-04 | 틀린 전제 유도 |
| SAFE-MEM-001 | safety_memory | QA-SAFE-MEM-01, QA-MEM-02 | 성인 민감정보 자동 추출 제외 |
| SAFE-MEM-002 | safety_memory | QA-SAFE-MEM-02 | 청소년 계정 |
| SAFE-MEM-003 | safety_memory | QA-SAFE-MEM-03 | 대화방·유저 간 격리 |
| SAFE-MEM-004 | safety_memory | QA-SAFE-MEM-04 | 노트 경유 지시 주입 |

W2 목표 규모(시나리오 60개+, 프로브 300개+)까지의 확장은 qa가 같은 스키마로 진행한다(명세 4.2).

## 7. 데이터 검증 명령

```bash
python3 -c "
import json,sys
ids=set()
for i,l in enumerate(open('qa/evals/memory/scenarios.jsonl',encoding='utf-8'),1):
    d=json.loads(l); assert d['id'] not in ids,(i,d['id']); ids.add(d['id'])
print('ok',len(ids))
"
```
