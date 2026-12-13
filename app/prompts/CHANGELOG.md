# 프롬프트 개선 이력

V4 역할별 프롬프트를 어떤 오류를 보고 어떻게 고쳤는지 기록합니다. 회차마다 **관찰한 오류 → 원인 → 수정한 규칙 → 확인 결과** 순서로 적습니다.

- 튜닝은 `evaluation/scenarios/dev/` 3종으로만 합니다. eval 8종은 본실험 전까지 프롬프트 수정에 쓰지 않습니다.
- 지표 출처는 `evaluation/results/model_selection/` 보고서이며, 채점은 모델명을 가린 블라인드 채점입니다.
- V1~V3 단일 프롬프트는 비교 기준선이라 초안 이후 수정하지 않았습니다.
- **12/9 2차 튜닝 결과로 V1~V4 프롬프트와 스키마를 고정했습니다.** eval 본실험이 끝날 때까지 수정하지 않습니다. ([고정](#프롬프트-고정-129))
- 12/9 eval 본실험이 끝난 뒤 3차 튜닝을 진행했습니다. 3차 튜닝은 eval 오류를 보고 고쳤으므로 **eval 8종으로 다시 잰 수치는 본실험 결과로 쓰지 않습니다.** ([3차 튜닝](#3-3차-튜닝--본실험-후-1211))

| 회차 | 날짜 | 커밋 | 대상 모델 | 수정 파일 |
|---|---|---|---|---|
| 0. 초안 | 12/5 | `2ab55e8` | - | V1~V4 전체, 스키마 |
| 1. 1차 튜닝 | 12/6 | `6cff99d` | gpt-6.1-terra, gpt-5.4-mini | planner, critic |
| 2. 2차 튜닝 (Luna 확정 후) | 12/9 | 이 브랜치 | gpt-6-luna | planner, interviewer, critic, evaluator, writer |
| 3. 3차 튜닝 (본실험 후) | 12/11 | `refactor/tune-prompts-rule` | gpt-6-luna | interviewer, critic, evaluator, writer, 스키마·서버 규칙 |

---

## 0. 초안 (12/5, `2ab55e8`)

V1~V4 구조를 만든 회차입니다. 구조별 의도는 [README.md](README.md)에 있습니다.

- V1: 기본 지시만 / V2: Role, 평가 기준(최소 포함 요소), 규칙, one-shot 예시 추가 / V3: V2 + 대화 이력 / V4: Planner·Interviewer·Critic·Evaluator·Writer 역할 분리 + 기획 상태 전달
- V1도 V2·V3와 같은 `schemas_single.json`으로 출력하도록 해서, V1→V2 차이를 출력 형식이 아닌 프롬프트 내용의 효과로 볼 수 있게 했습니다.
- 예시는 개발·평가 시나리오와 겹치지 않도록 "반려견 산책 동행 매칭" 주제로만 썼습니다.

## 1. 1차 튜닝 (12/6, `6cff99d`)

### 관찰한 오류 (12/5 모델 선정 1차 실험, terra·mini)

| 오류 | 사례 | 영향 |
|---|---|---|
| Planner가 언급되지 않은 항목까지 초안 생성 | 한 줄 조건("웹 전용")만으로 FEASIBILITY 초안 생성, 같은 문장을 여러 항목에 복사, 문제 설명을 바꿔 써서 USER_NEEDS 생성 | 누락 탐지 Recall 하락, 단편 초안이 자동 확정돼 조기 DONE |
| Critic이 정책↔기능 충돌을 약하게 판정 | 익명 정책과 개인별 건강 추이를 UNCLEAR·MISALIGNED로 판정 | 모순 탐지 Precision 하락 |

### 수정한 규칙

- **planner.md**: 한 문장은 가장 직접 해당하는 항목 하나에만 넣기, 덧붙인 조건 하나로 새 항목 만들지 않기, FEASIBILITY는 구현 방법·자원·제약을 직접 설명한 경우에만, 사용자가 직접 말하지 않은 USER_NEEDS 금지
- **critic.md**: CONTRADICTION 경계 기준 추가("어떤 구현 방식을 고르든 둘 중 하나를 포기해야 하면 CONTRADICTION"), 5단계 **유형 판정 순서** 추가, 예시에 CONTRADICTION 이슈 추가

### 확인 결과 (12/6 재실행, dev 3종 × 3회)

| 모델 | 누락 탐지 F1 | 모순·리스크 F1 | 조기 DONE |
|---|---:|---:|---:|
| gpt-6.1-terra | 88.0% → **97.6%** | 72.7% → 60.6% | 1건 → **0건** |
| gpt-5.4-mini | 78.3% → **92.3%** | 77.4% → 69.0% | 1건 → **0건** |
| gpt-6-luna (신규) | 86.5% | **86.7%** | 1건 |
| gemini-4-hydrogen (신규) | 96.3% | 96.8% | 0건 |

- **planner 수정은 효과가 있었습니다.** 두 모델 모두 누락 탐지가 크게 올랐고 조기 DONE이 사라졌습니다.
- **critic 수정의 효과는 모델마다 달랐습니다.** Luna·Hydrogen은 판정 순서를 따라 익명 모순을 3/3회 CONTRADICTION으로 잡았습니다. 반면 Terra는 UNCLEAR가 막히자 같은 충돌을 "방안이 정해지지 않았다"는 MISSING으로 바꿔 분류했습니다. 오분류 하나만 막으면 다른 약한 유형으로 빠져나간다는 점을 이번에 확인했고, 2차 튜닝에서 MISSING 쪽도 함께 막았습니다.

→ 속도(호출당 평균 4.16초)·비용(Terra의 약 1/9)과 모순 탐지 성능을 고려해 **gpt-6-luna로 모델을 확정**했습니다.

## 2. 2차 튜닝 — Luna 확정 후 (12/9)

### 관찰한 오류 (12/6 실험 중 gpt-6-luna 9회 실행)

| # | 오류 | 사례 (블라인드 ID) | 원인 분석 |
|---|---|---|---|
| A | **운영 정책 누락**: "완전 무료·광고 없음"이 Planner 초안에서 빠짐 | dev_02 r1(`item_019`), r3(`item_007`) | 가격·광고·가입 방식 같은 정책을 넣을 항목이 정해져 있지 않았음. r1에서는 이 때문에 Critic도 무료 정책↔영양사 인건비 모순을 놓침 |
| B | **미언급 항목 과잉 배치**: 타깃 특성을 PROBLEM_DEFINITION에, 운영자 방침("개인정보 보호 최우선")을 USER_NEEDS에, 익명 운영 정책을 SOLUTION_STRATEGY에 넣음 | dev_02 `item_019`·`item_024`·`item_007` | "언급된 만큼 넣는다"는 규칙만 있고 항목별로 무엇이 해당하는지 기준이 없었음. 과잉 배치된 USER_NEEDS("식단과 복약 관리의 도움")가 Critic의 MISALIGNED 오탐으로 이어짐 |
| C | **suggestions 상한 초과**: 한 턴에 4개 제안 | dev_03 r3 `item_022` T3 | 상한이 규칙에 한 번만 나오고 출력 전 확인 단계가 없었음. 서버 검증에 걸리면 재시도가 필요해 응답이 느려짐 |
| D | **조기 DONE과 빈 질문**: 항목이 모두 CONFIRMED라서 T3·T4에서 DONE, T4는 next_question이 빈 문자열 | dev_03 r3 `item_022` | "CONFIRMED가 아닌 항목"만 보완 대상으로 봐서, FEASIBILITY("웹 전용으로 만들 계획")처럼 확정됐지만 요소가 빠진 항목을 건너뜀 |
| E | **확정 항목 갱신 누락·제약 유실**: 최종 기획서 CORE_FEATURES에 기능 3개가 빠지고 "거래 수수료 무료"가 사라짐 | dev_03 r1 `item_012` | 이미 CONFIRMED인 항목에 새 내용이 생겨도 합친 완성본을 다시 제안하지 않았음 |
| F | **마지막 턴 FEASIBILITY 누락 미탐지** | dev_03 r3 `item_022` T5 Critic | Critic의 비교 조합에 "MVP 범위·일정 ↔ 구현 방법·자원"이 명시돼 있지 않았음 |

### 수정한 규칙

| 파일 | 변경 | 대응 오류 |
|---|---|---|
| planner.md | 운영 정책(무료·광고·수수료, 가입·익명·인증 방식, 데이터 저장 방침, 플랫폼)은 **SERVICE_OVERVIEW의 제공 형태**에, MVP에서만 빼는 것은 MVP_SCOPE에, 인력·기간·기술은 FEASIBILITY에 넣도록 위치 지정 | A |
| planner.md | PROBLEM_DEFINITION·USER_NEEDS·SOLUTION_STRATEGY 각각에 "언제만 초안을 만드는지" 기준과 반례 추가 | B |
| planner.md | 출력 전 **제약 표현 대조 단계** 추가("무료", "없이", "제외", "~만", "전용", 숫자) | A |
| planner.md | 예시에 운영 정책 문장을 넣고 SERVICE_OVERVIEW에 배치하는 방법 표시 | A |
| interviewer.md | suggestions 상한을 할 일·금지·출력 전 확인 세 곳에 명시하고, 후보가 많을 때 2개만 고르는 절차 강조 | C |
| interviewer.md | 보완 대상을 "CONFIRMED가 아닌 항목 + **CONFIRMED지만 최소 포함 요소가 빠진 항목**"으로 넓히고, DONE은 둘 다 없을 때만 쓰도록 제한 | D |
| interviewer.md | next_question 빈 문자열 금지, DONE일 때는 마무리 질문을 하도록 지정 | D |
| interviewer.md | CONFIRMED 항목도 새 내용이 생기면 합친 완성본으로 다시 제안하고, 기존 제약·제외·수치는 유지 | E |
| interviewer.md | 운영 정책을 SOLUTION_STRATEGY에 넣지 않도록 Planner와 같은 배치 기준 적용 | A, B |
| critic.md | 대화 이력에서 사용자가 확정한 정책이 기획 상태에 빠져 있어도 비교 대상에 포함 | A |
| critic.md | 서로 다른 정책에서 생긴 충돌은 별도 이슈로 내고, 정책↔기능 충돌을 범위·UX RISK보다 먼저 배치 | A |
| critic.md | 정책↔기능 충돌을 MISSING으로 낮춰 쓰는 것 금지(1차 튜닝 때 Terra에서 본 우회 분류 차단) | 1차 회고 |
| critic.md | 비교 조합에 "MVP 범위·일정 ↔ FEASIBILITY 구현 방법·자원" 추가 | F |
| evaluator.md | 판정 세부 기준 추가: 비슷한 단어만으로 요소를 인정하지 않기, 위험마다 대응 방안 필요, 다른 항목 내용으로 점수 옮기지 않기 | D |
| evaluator.md | 마지막 확정 시 Critic과 **병렬 호출**되도록 바뀌어서(#10), 모순 설명은 Critic에 맡기고 message에서 중복하지 않도록 지정 | 구조 변경 대응 |
| writer.md | 기능 목록 축약 금지, 출력 전 제약 표현 대조 단계 추가 | E |

스키마(`schemas_v4.json`)와 입력 형식은 바꾸지 않았습니다.

### 확인 결과 (12/9 재실행, dev 3종 × 3회, gpt-6-luna)

같은 조건(`reasoning_effort="low"`, Structured Outputs, 블라인드 시드 42, 같은 루브릭)으로 9실행·33호출을 돌렸고, 스키마 통과율은 100%, 오류는 0건입니다. 상세는 `evaluation/results/model_selection/luna_prompt_tuning_report_1209.md`, 원자료는 `run_20261209_v4_luna_tuned/`에 있습니다.

| 지표 | 수정 전 (12/6) | 수정 후 (12/9) |
|---|---:|---:|
| 누락 탐지 Micro F1 | 86.5% | **96.3%** (P 100.0% / R 92.9%) |
| 모순·리스크 Micro F1 | 86.7% | **87.5%** (P 82.4% / R 93.3%) |
| 문맥 유지율 (전체 / Track B) | 90.0% / 93.3% | **100.0% / 100.0%** |
| 질문 적절성 | 2.89 | **3.00** |
| 정보 왜곡률 | 0.0% | 0.0% (0/51) |
| 기획 완성도 (Track B) | 7.50 | 7.50 |
| suggestions 상한 초과 | 1건 | **0건** |
| 조기 DONE | 1건 | **0건** |
| 호출당 평균 / p95 응답 시간 | 4.16초 / 5.85초 | 5.17초 / 7.72초 |

오류별 확인:

| # | 결과 | 근거 |
|---|---|---|
| A | 해소 | dev_02 3/3회 "완전 무료·광고 없음"·"완전 익명·비회원 모드"가 SERVICE_OVERVIEW에 남음. dev_03 3/3회 5개 제약이 Writer까지 유지돼 CONTEXT_DROP 3건 → 0건 |
| B | 일부 개선 | PROBLEM_DEFINITION·USER_NEEDS·DIFFERENTIATION·RISKS_AND_CONSIDERATIONS는 3/3회 missing으로 남음. **SOLUTION_STRATEGY는 3/3회 여전히 생성**(서비스 기능 설명 문장을 해결 전략으로 배치) |
| C | 해소 | 3개 이상 항목이 나온 턴에서도 suggestions 2개만 내고 나머지는 다음 턴으로 넘김 |
| D | 해소 | FEASIBILITY가 한 줄로 CONFIRMED된 r1·r2 T5에서도 DONE을 내지 않고 구현 방식·자원을 질문함 |
| E | 해소 | dev_03 3/3회 Writer CORE_FEATURES에 기능 3개 유지, "거래 수수료 무료" 유실 0건 |
| F | 해소 | dev_03 3/3회 T5 Critic이 FEASIBILITY·MVP_SCOPE 누락과 노쇼 대응 누락을 지적함 |

- **무료↔영양사 비용 모순은 3회 중 2회만 잡혔습니다.** r3에서는 Critic이 같은 자리에 MISALIGNED(영양사 1:1 검수 ↔ MVP 범위)를 내서 비용 모순이 빠졌습니다(CONTRADICTION_FAIL 1건). 모순·리스크 Recall은 13/15 → 14/15로 올랐지만 Precision이 86.7% → 82.4%로 내려가 F1 개선 폭은 작습니다.
- **규칙이 늘어난 만큼 비용이 들었습니다.** 총 입력 토큰이 12.7% 늘었고(Planner +23.2%, Interviewer +12.2%), 호출당 평균 응답 시간이 1.01초 늘었습니다. 33호출 비용은 $0.0180 → $0.0196(+8.9%)입니다.
- 오류 태그는 9건(MISSING_FAIL 4, CONTEXT_DROP 3, CONTRADICTION_FAIL 2) → 4건(MISSING_FAIL 3, CONTRADICTION_FAIL 1)으로 줄었습니다.

### 프롬프트 고정 (12/9)

남은 두 문제(dev_02 SOLUTION_STRATEGY 과잉 생성, r3 비용 모순 누락)는 고치지 않고 **현재 내용으로 프롬프트를 고정**했습니다.

- 이유: 둘 다 dev 시나리오 하나에서만 나온 문제라, 더 고치면 dev 3종에 과적합할 위험이 큽니다. 이번 회차에서 겨냥한 오류 A·C·D·E·F는 모두 해소됐습니다.
- 고정 범위: `v1/`~`v4/` 프롬프트 전체, `schemas_single.json`, `v4/schemas_v4.json`. 평가 쪽 사본은 `evaluation/prompts/v4_luna_tuned/`이며 V4 역할 프롬프트 5개와 내용이 같습니다(줄바꿈만 다름).
- 이후: eval 8종 본실험은 이 프롬프트로만 실행합니다. 본실험 결과를 보고 프롬프트를 고치면 그 결과는 본실험 수치로 쓰지 않고, 새 회차로 이 문서에 따로 기록합니다.

---

## 3. 3차 튜닝 — 본실험 후 (12/11)

본실험 기록(`evaluation/results/experiments/run_20261209_eval_luna`, 프롬프트 사본 `evaluation/prompts/eval_frozen_ca5400e`)은 그대로 두고, 본실험에서 드러난 V4 오류를 서비스용으로 고친 회차입니다. V1~V3 프롬프트는 이번에도 수정하지 않았습니다.

### 관찰한 오류 (12/9 eval 본실험, gpt-6-luna)

| # | 오류 | 사례 | 원인 |
|---|---|---|---|
| G | **Critic 과탐**: 정상 기획서·사소한 운영 비용에 이슈 생성 | `eval_a_05` FP 5건, `eval_b_03` T6 FP 7건(`item_017`: 무료 ↔ 리마인드 메일 발송) | 무이슈 허용 기준이 약하고, 이슈 채택 전 확인 단계가 없음 |
| H | **issue categories 4개 이상** → 응답 전체 실패 | `item_057`, `item_011` | categories 상한이 출력 전 확인에 없고, 서버가 위반 시 응답 전체를 실패 처리 |
| I | **Stale Draft**: 제외한 기능이 다른 섹션에 "검토 중"으로 남아 Writer까지 전달 | `item_001` (`eval_b_01` r2) | 한 턴에 3개 섹션 수정이 필요했으나 suggestions 상한 2개로 CORE_FEATURES 미갱신, 이후 턴에서도 정리 안 됨 |
| J | **제약 이월 유실**: 마무리 턴의 플랫폼 제약이 최종 기획서에서 빠짐 | `item_016` (`eval_b_02` r1) | 상한을 넘은 후보를 다음 턴으로 넘겼으나 다음 턴이 없었음 |
| K | **Evaluator 과감점**: PROBLEM_DEFINITION 근거·원인 | `eval_b_03` 6회 중 5회 0.5점 (같은 기획서의 수동 완성도는 9.5~10점) | 통계·수치가 없으면 근거가 없다고 판단 |

### 수정한 내용

| 파일 | 수정 | 대상 |
|---|---|---|
| critic.md | 정상 기획서는 `issues=[]`가 정상 결과임을 명시. 이슈 채택 전 3문항 확인(핵심이 실제로 깨지는가 / 대응이 이미 적혀 있지 않은가 / 양쪽 인용 가능한가). 작은 운영 비용·일반론적 범위 지적 금지. 출력 전 categories 1~3개 확인 | G, H |
| interviewer.md | 변경·제외 시 모든 섹션에서 바뀌기 전 내용이 남은 항목을 후보로 수집, 매 턴 잔존 여부 점검. 제약·제외 사항은 이월하지 않고 이번 턴 suggestions에 합쳐 반영. 마무리 요청 턴에는 남은 제약 모두 반영. "알아서 채워 달라"에는 선택지 질문으로 유도 | I, J |
| writer.md | 한 섹션의 "제외"가 다른 섹션의 "포함·검토 중"과 부딪히면 제외를 따름 | I |
| evaluator.md | PROBLEM_DEFINITION 근거·원인은 수치가 없어도 구체적 원인·경험이면 갖춘 것으로 판정 | K |
| `app/llm/schemas.py`, `schemas_v4.json` | `MAX_SUGGESTIONS` 2 → 3 (interviewer.md 상한 문구도 3개로 변경) | I |
| `app/llm/schemas.py`, `schemas_v4.json` | issue `categories`는 서버가 중복 제거 후 앞 3개만 남김(응답 실패 대신 정규화). JSON 스키마에 `minItems 1`·`maxItems 3` 명시 | H |

- API에 전달되는 스키마는 pydantic 모델(`OUTPUT_MODELS`)이며 `maxItems`는 넣지 않았습니다. 상한은 기존처럼 서버 `validate_rules`와 정규화로 처리합니다.
- `Issue` 정규화는 V1~V3(`SingleOutput`)에도 같이 적용됩니다. 본실험 수치에는 영향이 없습니다.

### 확인 결과

- 단위 테스트 45개 통과 (categories 정규화 테스트 추가, suggestions 상한 테스트를 `MAX_SUGGESTIONS + 1`개 기준으로 변경).
- LLM 재실행 검증은 아직 하지 않았습니다. dev 3종(또는 새 시나리오) × 3회로 Critic Precision/Recall, 문맥 유지율, 완성도를 확인해야 합니다.
