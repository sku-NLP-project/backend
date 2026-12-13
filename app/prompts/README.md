# IDEON 프롬프트

버전별 system 프롬프트와 Structured Outputs 스키마입니다. 백엔드는 이 파일을 읽어 LLM 호출에 적용합니다.
서비스 모델은 `gpt-6-luna`이며, 회차별 수정 내용과 근거는 [CHANGELOG.md](CHANGELOG.md)에 정리했습니다.
12/9 2차 튜닝 이후 모든 프롬프트와 스키마는 **고정** 상태이며, eval 본실험이 끝날 때까지 수정하지 않습니다.

| 버전 | 파일 | 스키마 | 구조 |
|---|---|---|---|
| V1 | `v1/single.md` | `schemas_single.json` | 단일 프롬프트, 기본 지시만 |
| V2 | `v2/single.md` | `schemas_single.json` | 단일 프롬프트 + Role, 평가 기준, 규칙, one-shot 예시 |
| V3 | `v3/single.md` | `schemas_single.json` | V2 + 대화 이력 |
| V4 | `v4/{planner,interviewer,critic,evaluator,writer}.md` | `v4/schemas_v4.json` | 역할 분리 + 기획 상태 (서비스 기본값) |

## 입력 형식

- 기획 상태 status: `CONFIRMED` / `DRAFT` / `EMPTY`
- Planner: 초기 사용자 메시지만
- Interviewer, Critic: 기획 상태 + 대화 이력 (+ 사용자 메시지)
- Writer: 확정 항목만. V3의 최종 기획서도 V4 Writer를 사용하며, 서버가 누적·확정한 상태를 전달
- V1, V2: 사용자 메시지만 / V3: 대화 이력 + 사용자 메시지 (기획 상태는 서버에서만 누적)

```
[기획 상태]
{"SERVICE_OVERVIEW": {"status": "CONFIRMED", "content": "..."}, ...}

[대화 이력]
Turn 1 사용자: ...
Turn 1 IDEON 질문: ...

[사용자 메시지]
...
```

## 규칙 요약

- category는 기획 항목 enum 10개만 사용 (`RISKS_AND_CONSIDERATIONS` 포함)
- ID, 항목 상태, 진행률, 완료 여부는 LLM이 출력하지 않음 (서버 관리)
- Interviewer suggestions 최대 3개, issues 최대 3개 (서버에서도 검증). issue별 categories는 서버가 중복 제거 후 앞 3개만 남김. V1~V3 drafts는 개수 제한 없음
- `DONE`은 Interviewer와 V3의 next_stage에서만 사용하며, 실제 완료 여부는 서버가 판단
- 예시는 개발·평가 시나리오와 겹치지 않는 주제(반려견 산책 동행 매칭)로 작성

## 해석 시 유의

- V1도 자유 텍스트가 아니라 V2·V3와 같은 `schemas_single.json` Structured Outputs로 출력한다. 출력 형식을 같게 두어야 V1→V2 차이를 프롬프트 내용의 효과로만 볼 수 있고, 같은 파서·채점 파이프라인을 쓸 수 있다. (V1 프롬프트 본문은 기본 지시만 유지)
- V1→V2는 Role, 평가 기준, 규칙, 예시를 함께 추가한 효과로 해석
- V3→V4는 역할 분리, 기획 상태 전달, 호출 횟수 등의 복합적 변화로 해석
