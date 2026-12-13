# 💡 IDEON — Backend

추상적인 아이디어를 AI 주도의 질의응답과 비판적 검토를 통해 구체적인 서비스 기획으로 발전시키는 AI 기획 고도화 챗봇입니다.

## 🛠 기술 스택

| 구분 | 스택 |
|---|---|
| Language | Python 3.11 |
| Framework | FastAPI, Uvicorn |
| Database | SQLite, SQLAlchemy |
| LLM | OpenAI Responses API (Structured Outputs), Google Gen AI SDK, Mock |
| Configuration | pydantic-settings |
| API Docs | Swagger UI |
| Test / Lint | pytest, Ruff |

## 🚀 실행 방법

Python 3.11 가상환경을 만든 뒤 패키지를 설치하고 `.env`를 설정합니다.

```bash
# 가상환경 생성 및 패키지 설치
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

# 로컬 환경변수 파일 생성 (.env는 Git에 올리지 않음)
cp .env.example .env

# 서버 실행 (DB 테이블은 시작 시 자동 생성)
uvicorn app.main:app --reload
```

- [Swagger UI](http://localhost:8000/docs)
- [Health API](http://localhost:8000/api/v1/health)
- 기본값 `LLM_PROVIDER=mock`: 실제 API 호출 없이 FE 연동 가능

## 🧪 테스트 및 린트

```bash
pytest
ruff check .
ruff format .
```

## 🤖 LLM 설정

- 모델·추론 수준·생성 파라미터는 환경변수로만 지정 (코드 수정 없이 전환)
- 프롬프트·스키마: `app/prompts/` (프롬프트 담당 영역, 백엔드는 읽기만 함)
  - V1~V3: `v{n}/single.md` + `schemas_single.json`
  - V4: `v4/{planner,interviewer,critic,evaluator,writer}.md` + `v4/schemas_v4.json`
  - V1~V3 프로젝트의 완료 검증·최종 기획서도 V4 Evaluator·Writer 공통 사용
- 응답 검증: Structured Outputs + Pydantic 스키마 + 서버 규칙(제안 2개·이슈 3개 상한, 항목 중복, Evaluator 10개 항목, Writer 확정 항목 일치). 실패 시 응답 전체 미반영
- 호출 로그: `logs/llm_calls.jsonl` (입력 프롬프트 전문·응답 원문 포함, Git 제외)

```bash
# JSONL → 집계용 CSV
python -m experiments.export_logs logs/llm_calls.jsonl logs/llm_calls.csv
```

## 🧪 V1~V4 실험 실행

evaluation 레포의 시나리오 JSON(`execution`, `turns`) 기준으로 실행합니다. `ground_truth`는 LLM 입력에 사용하지 않습니다.

```bash
# Mock 실행 (비용 없음)
LLM_PROVIDER=mock python -m experiments.run --version v4 \
  --scenarios-dir ../evaluation/scenarios --dataset dev --repeat 3

# 실제 API 호출: --yes 필수, --max-cost-usd로 추정 비용 상한
python -m experiments.run --version v1 --scenarios-dir ../evaluation/scenarios \
  --dataset eval --track single_turn --repeat 3 --max-cost-usd 2 --yes
```

- 결과: `experiments/results/{버전}/{실행시각}/` (`raw_logs.jsonl`, `summary.csv`, `run_config.json`)
- V1~V3: 턴당 single 1회 호출, Critic 연쇄 생략 / V4: Planner → (자동 확정) → Critic 연쇄, 응답 시간·토큰 합산
- 자동 확정(`auto_confirm_*`)은 실험 전용이며 서비스 상태 전환 로직과 분리

## 🚢 배포

- AWS EC2 + Docker Compose (FastAPI + Caddy 자동 HTTPS), SQLite는 서버 `data/`에 보관
- CI: PR·push(`main`, `develop`)마다 ruff·pytest / CD: `main` push 시 EC2 자동 배포 (`.github/workflows/`)
- 서버 `.env`에 `DOMAIN` 추가 (DuckDNS 서브도메인, 예: `ideon-api.duckdns.org`)
- API Base URL: `https://ideon-api.duckdns.org/api/v1` / Swagger: `https://ideon-api.duckdns.org/docs`

```bash
# 로컬에서 배포 구성 확인 (.env에 DOMAIN=localhost)
docker compose up -d --build
curl -k https://localhost/api/v1/health
```

## 📁 디렉터리 구조

```text
app/
├── main.py              # FastAPI 앱, CORS, 오류 핸들러, 라우터 등록
├── core/
│   ├── config.py        # 환경변수 설정
│   ├── constants.py     # 기획 항목·상태 Enum, 최소 포함 요소
│   ├── deps.py          # 익명 세션, 공통 의존성
│   └── errors.py        # 공통 오류 응답
├── db/                  # SQLAlchemy 세션, 모델
├── llm/
│   ├── client.py        # 호출 공통 진입점: 재시도, 검증, 토큰·비용, JSONL 로그
│   ├── providers.py     # OpenAI, Gemini, Mock 호출부
│   ├── prompts.py       # 버전별 프롬프트 로딩
│   ├── inputs.py        # 프롬프트 README 입력 형식 조립
│   └── schemas.py       # 역할별 출력 스키마, 서버 규칙 검증
├── prompts/             # 프롬프트·스키마 (프롬프트 담당)
├── routers/             # health, sessions, projects
├── schemas/api.py       # API 요청·응답 모델 (camelCase)
└── services/
    ├── planning.py      # 기획 상태 전환, 역할 호출 흐름, 완료 검증
    ├── document.py      # 최종 기획서
    └── views.py         # 응답 변환
experiments/             # V1~V4 실험 실행기, 로그 CSV 변환
tests/
```

## ⚙️ 환경변수

| 이름 | 설명 | 기본값 |
|---|---|---|
| `APP_ENV` | 실행 환경 (`local`·`dev`·`test`에서만 디버그 정보·프롬프트 버전 지정 허용) | `local` |
| `CORS_ORIGINS` | 허용 Origin 목록 (JSON 배열) | `["http://localhost:5173"]` |
| `DATABASE_URL` | DB 연결 문자열 | `sqlite:///ideon.db` |
| `LLM_PROVIDER` | `mock` / `openai` / `gemini` | `mock` |
| `LLM_MODEL` | 모델 ID | (없음) |
| `LLM_REASONING_EFFORT` | 추론 수준 | `low` |
| `LLM_TEMPERATURE` | 빈 값이면 미전송 | (없음) |
| `LLM_TIMEOUT_SECONDS` | 호출 타임아웃 | `60` |
| `LLM_MAX_RETRIES` | API 예외 재시도 횟수 | `2` |
| `LLM_PRICE_INPUT_PER_1M`, `LLM_PRICE_OUTPUT_PER_1M` | 추정 비용 단가 (USD) | `0` |
| `OPENAI_API_KEY`, `GEMINI_API_KEY` | API 키 (`.env`에만 저장) | (없음) |
| `PROMPT_VERSION` | 서비스 기본 프롬프트 버전 | `v4` |
| `COMPLETION_MIN_SCORE` | 완료 판정 Evaluator 최소 점수 | `1.0` |

## 🌿 Branch Convention

- 🔵 **`main`**: 배포 가능한 운영 브랜치. 직접 작업 금지, PR 머지만 허용
- 🟠 **`hotfix`**: 운영 긴급 수정. `main`에서 분기 후 `main`, `develop`에 병합
- 🟡 **`release`**: 배포 전 QA 및 수정. `develop`에서 분기 후 `main`, `develop`에 병합
- 🟣 **`develop`**: 기능 개발본을 모으는 통합 브랜치
- 🟢 **기능 브랜치**: 기능·이슈 단위로 `develop`에서 분기

## 📌 Branch Naming Convention

- **구조**: `Prefix/#이슈번호-작업내용` (Kebab Case)
- **예시**: `feat/#10-chat-api`, `chore/#1-setting-base`

| Prefix | 설명 | 예시 |
|---|---|---|
| `feat` | 새로운 기능 | `feat/#10-chat-api` |
| `fix` | 버그 수정 | `fix/#23-health-api` |
| `docs` | 문서 수정 | `docs/#5-update-readme` |
| `style` | 코드 포맷팅 | `style/#12-format-code` |
| `refactor` | 코드 리팩토링 | `refactor/#30-planning-service` |
| `chore` | 설정·빌드 변경 | `chore/#1-setting-base` |
| `hotfix` | 운영 긴급 수정 | `hotfix/#40-chat-error` |
| `release` | 배포 준비 | `release/v1.0.0` |

## 📝 Commit Convention

| 이모지 | 타입 | 설명 |
|---|---|---|
| 🎉 | `Start` | 프로젝트 초기화 |
| ✨ | `Feat` | 새로운 기능 |
| 🐛 | `Fix` | 버그 수정 |
| 🚑 | `Hotfix` | 긴급 버그 수정 |
| 🎨 | `Design` | UI / CSS 수정 |
| ♻️ | `Refactor` | 코드 리팩토링 |
| 🔧 | `Settings` | 환경설정·빌드 변경 |
| 🗃️ | `Comment` | 주석 추가·변경 |
| ➕ | `Dependency/Plugin` | 의존성·플러그인 추가 |
| 📝 | `Docs` | 문서 수정 |
| 🔀 | `Merge` | 브랜치 병합 |
| 🚀 | `Deploy` | 배포 작업 |
| 🚚 | `Rename` | 파일·폴더 이동 및 이름 변경 |
| 🔥 | `Remove` | 코드·파일 삭제 |
| ⏪️ | `Revert` | 이전 버전으로 롤백 |

- **구조**: `이모지 타입: 작업 내용 (#이슈번호)`
- **예시**: `✨ Feat: 프로젝트 생성 API 추가 (#10)`

## 🔀 Flow

1. `develop`에서 작업 브랜치 생성
2. 작업 완료 후 커밋 및 Push
3. `develop`을 대상으로 PR 생성
4. 팀원 리뷰 후 `develop`에 병합
5. 배포 시 `develop`에서 `release/v버전` 생성 후 QA 및 수정
6. `release`를 `main`, `develop`에 병합하고 `main`에 버전 태그 추가
7. 운영 긴급 수정은 `main`에서 `hotfix` 분기 후 `main`, `develop`에 병합

```bash
# 작업 브랜치 생성
git switch develop
git pull --ff-only origin develop
git switch -c 'feat/#10-chat-api'

# 커밋 및 Push
git add app/
git commit -m '✨ Feat: 채팅 메시지 전송 API 추가 (#10)'
git push -u origin 'feat/#10-chat-api'

# PR: develop ← feat/#10-chat-api
```
