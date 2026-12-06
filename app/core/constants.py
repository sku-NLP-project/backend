from enum import StrEnum


class Category(StrEnum):
    SERVICE_OVERVIEW = "SERVICE_OVERVIEW"
    PROBLEM_DEFINITION = "PROBLEM_DEFINITION"
    TARGET_USER = "TARGET_USER"
    USER_NEEDS = "USER_NEEDS"
    SOLUTION_STRATEGY = "SOLUTION_STRATEGY"
    DIFFERENTIATION = "DIFFERENTIATION"
    CORE_FEATURES = "CORE_FEATURES"
    MVP_SCOPE = "MVP_SCOPE"
    FEASIBILITY = "FEASIBILITY"
    RISKS_AND_CONSIDERATIONS = "RISKS_AND_CONSIDERATIONS"


CATEGORIES: list[Category] = list(Category)

CATEGORY_TITLES: dict[Category, str] = {
    Category.SERVICE_OVERVIEW: "서비스 개요",
    Category.PROBLEM_DEFINITION: "문제 정의",
    Category.TARGET_USER: "주요 타깃 사용자",
    Category.USER_NEEDS: "사용자 니즈",
    Category.SOLUTION_STRATEGY: "해결 전략",
    Category.DIFFERENTIATION: "기존 서비스와의 차별성",
    Category.CORE_FEATURES: "핵심 기능",
    Category.MVP_SCOPE: "MVP 구현 범위",
    Category.FEASIBILITY: "실현 가능성",
    Category.RISKS_AND_CONSIDERATIONS: "잠재적 위험 및 고려 사항",
}

# evaluation rubrics/checklist_10.md (12/5 팀 협의 확정)
MIN_ELEMENTS: dict[Category, list[str]] = {
    Category.SERVICE_OVERVIEW: ["한 줄 정의", "제공 형태", "핵심 가치"],
    Category.PROBLEM_DEFINITION: ["문제 상황", "근거·원인", "기존 방식의 한계"],
    Category.TARGET_USER: ["1차 타깃", "사용 상황"],
    Category.USER_NEEDS: ["타깃별 핵심 니즈", "문제 정의와의 연결"],
    Category.SOLUTION_STRATEGY: ["해결 방식", "니즈와의 대응 관계"],
    Category.DIFFERENTIATION: ["비교 대상", "차별 요소"],
    Category.CORE_FEATURES: ["기능 목록", "기능별 해결 문제"],
    Category.MVP_SCOPE: ["포함 기능", "제외 기능", "구현 조건"],
    Category.FEASIBILITY: ["구현 방법", "필요 자원", "제약 조건"],
    Category.RISKS_AND_CONSIDERATIONS: ["위험 요소", "대응 방안"],
}


class ItemStatus(StrEnum):
    EMPTY = "EMPTY"
    DRAFT = "DRAFT"
    CONFIRMED = "CONFIRMED"


class SuggestionStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    MODIFIED = "MODIFIED"
    DEFERRED = "DEFERRED"
    SUPERSEDED = "SUPERSEDED"


class AnalysisStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class Stage(StrEnum):
    IDEA_ANALYSIS = "IDEA_ANALYSIS"
    FINAL_REVIEW = "FINAL_REVIEW"


class Role(StrEnum):
    PLANNER = "Planner"
    INTERVIEWER = "Interviewer"
    CRITIC = "Critic"
    EVALUATOR = "Evaluator"
    WRITER = "Writer"
    SINGLE = "Single"


PROMPT_VERSIONS = ("v1", "v2", "v3", "v4")
SINGLE_VERSIONS = ("v1", "v2", "v3")

MAX_IDEA_LENGTH = 2000
MAX_MESSAGE_LENGTH = 2000
MAX_ITEM_LENGTH = 3000
MIN_CONFIRM_LENGTH = 5
PLACEHOLDER_CONTENTS = {
    "미정",
    "없음",
    "추후 결정",
    "tbd",
    "-",
    "(언급된 내용 없음)",
    "언급된 내용 없음",
}

DRAFT_PLACEHOLDER = "확정되지 않은 항목입니다. 내용을 임의로 생성하지 않았습니다."
EMPTY_PLACEHOLDER = "작성되지 않은 항목입니다."
