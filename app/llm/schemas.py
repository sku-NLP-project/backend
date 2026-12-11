"""역할별 LLM 출력 스키마.

app/prompts/v4/schemas_v4.json, app/prompts/schemas_single.json과 1:1 대응.

개수 상한·중복 등 Structured Outputs로 강제되지 않는 규칙은 validate_rules에서 서버가 검증한다.
"""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from app.core.constants import CATEGORIES, Category, Role


class NextStage(StrEnum):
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
    DONE = "DONE"


class IssueType(StrEnum):
    CONTRADICTION = "CONTRADICTION"
    MISSING = "MISSING"
    UNCLEAR = "UNCLEAR"
    MISALIGNED = "MISALIGNED"
    RISK = "RISK"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Draft(_Strict):
    category: Category
    content: str


class Suggestion(_Strict):
    category: Category
    content: str
    reason: str


MAX_ISSUE_CATEGORIES = 3


class Issue(_Strict):
    type: IssueType
    categories: list[Category]
    description: str
    question: str

    @field_validator("categories")
    @classmethod
    def _normalize_categories(cls, v: list[Category]) -> list[Category]:
        """중복을 없애고 앞에서부터 최대 3개만 남긴다.

        관련 항목을 4개 이상 적어도 이슈 자체는 유효하므로 응답 전체를 실패 처리하지 않는다.
        모델은 충돌의 직접 당사자를 앞에 쓰도록 지시받는다(critic.md).
        """
        return list(dict.fromkeys(v))[:MAX_ISSUE_CATEGORIES]


class ChecklistItem(_Strict):
    category: Category
    score: Literal[0, 0.5, 1]
    met_elements: list[str]
    missing_elements: list[str]
    reason: str


class Section(_Strict):
    category: Category
    content: str


class PlannerOutput(_Strict):
    project_title: str
    message: str
    drafts: list[Draft]
    missing_categories: list[Category]
    next_stage: Category
    next_question: str


class InterviewerOutput(_Strict):
    message: str
    suggestions: list[Suggestion]
    next_stage: NextStage
    next_question: str


class CriticOutput(_Strict):
    message: str
    issues: list[Issue]


class EvaluatorOutput(_Strict):
    message: str
    checklist: list[ChecklistItem]


class WriterOutput(_Strict):
    title: str
    sections: list[Section]


class SingleOutput(_Strict):
    project_title: str
    message: str
    drafts: list[Draft]
    missing_categories: list[Category]
    issues: list[Issue]
    next_stage: NextStage
    next_question: str


OUTPUT_MODELS: dict[Role, type[BaseModel]] = {
    Role.PLANNER: PlannerOutput,
    Role.INTERVIEWER: InterviewerOutput,
    Role.CRITIC: CriticOutput,
    Role.EVALUATOR: EvaluatorOutput,
    Role.WRITER: WriterOutput,
    Role.SINGLE: SingleOutput,
}

MAX_SUGGESTIONS = 3
MAX_ISSUES = 3


def _duplicates(values: list) -> set:
    seen, dup = set(), set()
    for v in values:
        (dup if v in seen else seen).add(v)
    return dup


def validate_rules(
    role: Role, output: BaseModel, confirmed: set[Category] | None = None
) -> list[str]:
    """스키마 외 규칙 검증. 오류 메시지 목록을 반환하며, 비어 있으면 통과."""
    errors: list[str] = []
    if isinstance(output, PlannerOutput | SingleOutput):
        if dup := _duplicates([d.category for d in output.drafts]):
            errors.append(f"drafts 항목 중복: {sorted(dup)}")
        if any(not d.content.strip() for d in output.drafts):
            errors.append("drafts 빈 content")
    if isinstance(output, InterviewerOutput):
        if len(output.suggestions) > MAX_SUGGESTIONS:
            errors.append(f"suggestions {len(output.suggestions)}개 (최대 {MAX_SUGGESTIONS})")
        if dup := _duplicates([s.category for s in output.suggestions]):
            errors.append(f"suggestions 항목 중복: {sorted(dup)}")
        if any(not s.content.strip() for s in output.suggestions):
            errors.append("suggestions 빈 content")
    if isinstance(output, CriticOutput | SingleOutput):
        if len(output.issues) > MAX_ISSUES:
            errors.append(f"issues {len(output.issues)}개 (최대 {MAX_ISSUES})")
        if any(not 1 <= len(i.categories) <= MAX_ISSUE_CATEGORIES for i in output.issues):
            errors.append("issues categories 개수 (1~3)")
    if isinstance(output, EvaluatorOutput):
        cats = [c.category for c in output.checklist]
        if set(cats) != set(CATEGORIES) or len(cats) != len(CATEGORIES):
            errors.append("checklist 10개 항목 누락 또는 중복")
    if isinstance(output, WriterOutput):
        cats = [s.category for s in output.sections]
        if _duplicates(cats):
            errors.append("sections 항목 중복")
        if confirmed is not None and set(cats) != confirmed:
            errors.append("sections가 확정 항목과 불일치")
        if any(not s.content.strip() for s in output.sections):
            errors.append("sections 빈 content")
    return errors
