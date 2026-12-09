# 프롬프트 개선 이력

V4 역할별 프롬프트를 어떤 오류를 보고 어떻게 고쳤는지 기록합니다. 회차마다 **관찰한 오류 → 원인 → 수정한 규칙 → 확인 결과** 순서로 적습니다.

- 튜닝은 `evaluation/scenarios/dev/` 3종으로만 합니다. eval 8종은 본실험 전까지 프롬프트 수정에 쓰지 않습니다.
- 지표 출처는 `evaluation/results/model_selection/` 보고서이며, 채점은 모델명을 가린 블라인드 채점입니다.
- V1~V3 단일 프롬프트는 비교 기준선이라 초안 이후 수정하지 않았습니다.

| 회차 | 날짜 | 커밋 | 대상 모델 | 수정 파일 |
|---|---|---|---|---|
| 0. 초안 | 12/5 | `2ab55e8` | - | V1~V4 전체, 스키마 |
| 1. 1차 튜닝 | 12/6 | `6cff99d` | gpt-6.1-terra, gpt-5.4-mini | planner, critic |
| 2. 2차 튜닝 (Luna 확정 후) | 12/9 | 이 브랜치 | gpt-6-luna | planner, interviewer, critic, evaluator, writer |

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

### 확인 결과

> dev 3종 × 3회를 gpt-6-luna로 재실행한 뒤 채워 넣습니다.

| 지표 | 수정 전 (12/6) | 수정 후 |
|---|---:|---:|
| 누락 탐지 Micro F1 | 86.5% | |
| 모순·리스크 Micro F1 | 86.7% | |
| 문맥 유지율 (전체 / Track B) | 90.0% / 93.3% | |
| 질문 적절성 | 2.89 | |
| 정보 왜곡률 | 0.0% | |
| 기획 완성도 (Track B) | 7.50 | |
| suggestions 상한 초과 | 1건 | |
| 조기 DONE | 1건 | |
| 호출당 평균 / p95 응답 시간 | 4.16초 / 5.85초 | |

재실행에서 중점적으로 볼 것:
- dev_02: "완전 무료·광고 없음"이 3/3회 SERVICE_OVERVIEW에 남는지, 무료↔영양사 모순이 3/3회 잡히는지, PROBLEM_DEFINITION·USER_NEEDS·SOLUTION_STRATEGY가 missing으로 남는지
- dev_03: 5개 제약 유지, T3 suggestions 2개 이하, T5까지 DONE이 나오지 않는지, 마지막 Critic이 FEASIBILITY 누락을 지적하는지
- 규칙이 늘어나 입력 토큰과 응답 시간이 얼마나 늘었는지
