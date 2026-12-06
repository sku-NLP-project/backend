from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import AnalysisStatus, ItemStatus, Stage, SuggestionStatus
from app.db.session import Base


def now() -> datetime:
    # SQLite 저장용 naive UTC. API 응답에서 UTC로 표기
    return datetime.now(UTC).replace(tzinfo=None)


class AnonSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    initial_idea: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(String(4))
    current_stage: Mapped[str] = mapped_column(String(40), default=Stage.IDEA_ANALYSIS.value)
    analysis_status: Mapped[str] = mapped_column(String(10), default=AnalysisStatus.PENDING.value)
    # 기획 항목이 바뀔 때마다 증가. 평가·최종 기획서가 현재 상태 기준인지 판단
    plan_version: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    busy_since: Mapped[datetime | None] = mapped_column(DateTime)
    failed_action: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    plan_updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    items: Mapped[list["PlanItem"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="PlanItem.id"
    )


class PlanItem(Base):
    __tablename__ = "plan_items"
    __table_args__ = (UniqueConstraint("project_id", "category"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    category: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default=ItemStatus.EMPTY.value)
    content: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)

    project: Mapped[Project] = relationship(back_populates="items")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    agent: Mapped[str | None] = mapped_column(String(20))  # Planner, Interviewer, Critic ...
    content: Mapped[str] = mapped_column(Text)
    next_stage: Mapped[str | None] = mapped_column(String(40))
    next_question: Mapped[str | None] = mapped_column(Text)
    # 사용자 메시지: OK | PENDING | FAILED (AI 응답 실패 시 '답변 저장됨 · AI 응답 없음')
    status: Mapped[str] = mapped_column(String(10), default="OK")
    error_code: Mapped[str | None] = mapped_column(String(40))
    issue_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    suggestions: Mapped[list["SuggestionRow"]] = relationship(order_by="SuggestionRow.id")
    issues: Mapped[list["ReviewIssue"]] = relationship(order_by="ReviewIssue.id")
    evaluation: Mapped["Evaluation | None"] = relationship(uselist=False)


class SuggestionRow(Base):
    __tablename__ = "suggestions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    category: Mapped[str] = mapped_column(String(40))
    content: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default=SuggestionStatus.PENDING.value)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)


class ReviewIssue(Base):
    __tablename__ = "review_issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    type: Mapped[str] = mapped_column(String(20))
    categories: Mapped[list] = mapped_column(JSON)
    description: Mapped[str] = mapped_column(Text)
    question: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Evaluation(Base):
    __tablename__ = "evaluations"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    plan_version: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    min_score: Mapped[float] = mapped_column(Float)
    checklist: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    plan_version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    sections: Mapped[list] = mapped_column(JSON)
    markdown: Mapped[str] = mapped_column(Text)
    confirmed_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
