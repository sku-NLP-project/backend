from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from pydantic.alias_generators import to_camel

from app.core.constants import MAX_IDEA_LENGTH, MAX_ITEM_LENGTH, MAX_MESSAGE_LENGTH

UtcDatetime = Annotated[
    datetime,
    PlainSerializer(
        lambda v: (v if v.tzinfo else v.replace(tzinfo=UTC)).isoformat().replace("+00:00", "Z"),
        return_type=str,
    ),
]


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


# ---------- 요청 ----------


class ProjectCreate(ApiModel):
    idea: str = Field(max_length=MAX_IDEA_LENGTH)
    prompt_version: str | None = None


class MessageCreate(ApiModel):
    content: str = Field(max_length=MAX_MESSAGE_LENGTH)
    issue_id: int | None = None


class ItemUpdate(ApiModel):
    content: str = Field(max_length=MAX_ITEM_LENGTH)
    confirm: bool = False
    suggestion_id: int | None = None


# ---------- 응답 ----------


class SessionOut(ApiModel):
    session_token: str


class Progress(ApiModel):
    confirmed: int
    draft: int
    empty: int
    total: int
    percent: int


class SuggestionOut(ApiModel):
    id: int
    category: str
    content: str
    reason: str | None
    status: str
    created_at: UtcDatetime


class IssueOut(ApiModel):
    id: int
    type: str
    categories: list[str]
    description: str
    question: str


class ChecklistOut(ApiModel):
    category: str
    title: str
    score: float
    met_elements: list[str]
    missing_elements: list[str]
    reason: str
    passed: bool


class EvaluationOut(ApiModel):
    id: int
    passed: bool
    min_score: float
    plan_version: int
    is_current: bool
    checklist: list[ChecklistOut]
    created_at: UtcDatetime


class MessageOut(ApiModel):
    id: int
    role: str
    agent: str | None
    content: str
    next_stage: str | None
    next_question: str | None
    status: str
    error_code: str | None
    issue_id: int | None
    suggestions: list[SuggestionOut]
    issues: list[IssueOut]
    evaluation: EvaluationOut | None
    created_at: UtcDatetime


class ItemOut(ApiModel):
    category: str
    title: str
    status: str
    content: str
    min_elements: list[str]
    latest_suggestion: SuggestionOut | None
    updated_at: UtcDatetime


class ProjectSummary(ApiModel):
    id: int
    title: str
    summary: str
    current_stage: str
    analysis_status: str
    progress: Progress
    completed: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ProjectDetail(ProjectSummary):
    initial_idea: str
    prompt_version: str
    plan_version: int
    completed_at: UtcDatetime | None
    ai_busy: bool
    failed_action: dict | None
    items: list[ItemOut]
    latest_evaluation: EvaluationOut | None
    plan_updated_at: UtcDatetime


class Warning_(ApiModel):
    code: str
    message: str
    retryable: bool


class ActionResult(ApiModel):
    project: ProjectDetail
    messages: list[MessageOut]
    just_completed: bool = False
    warnings: list[Warning_] = []
    debug: dict[str, Any] | None = None


class DocumentSection(ApiModel):
    category: str
    title: str
    status: str
    content: str
    generated: bool


class DocumentOut(ApiModel):
    id: int
    title: str
    plan_version: int
    is_stale: bool
    confirmed_count: int
    total: int
    sections: list[DocumentSection]
    unconfirmed: list[DocumentSection]
    markdown: str
    created_at: UtcDatetime


class DocumentResult(ApiModel):
    document: DocumentOut
    regenerated: bool
    debug: dict[str, Any] | None = None
