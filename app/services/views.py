"""ORM → API 응답 변환."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import CATEGORIES, CATEGORY_TITLES, MIN_ELEMENTS, Category, ItemStatus
from app.db.models import Document, Evaluation, Message, Project, SuggestionRow
from app.schemas import api
from app.services.planning import Ctx, latest_evaluation


def progress(project: Project) -> api.Progress:
    counts = {s: 0 for s in ItemStatus}
    for item in project.items:
        counts[ItemStatus(item.status)] += 1
    total = len(CATEGORIES)
    return api.Progress(
        confirmed=counts[ItemStatus.CONFIRMED],
        draft=counts[ItemStatus.DRAFT],
        empty=counts[ItemStatus.EMPTY],
        total=total,
        percent=round(counts[ItemStatus.CONFIRMED] / total * 100),
    )


def summary_text(project: Project) -> str:
    for item in project.items:
        if item.category == Category.SERVICE_OVERVIEW and item.status == ItemStatus.CONFIRMED:
            return item.content[:100]
    return project.initial_idea[:100]


def project_summary(project: Project) -> api.ProjectSummary:
    return api.ProjectSummary(
        id=project.id,
        title=project.title,
        summary=summary_text(project),
        current_stage=project.current_stage,
        analysis_status=project.analysis_status,
        progress=progress(project),
        completed=project.completed,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def suggestion_out(s: SuggestionRow) -> api.SuggestionOut:
    return api.SuggestionOut(
        id=s.id,
        category=s.category,
        content=s.content,
        reason=s.reason,
        status=s.status,
        created_at=s.created_at,
    )


def evaluation_out(e: Evaluation, project: Project) -> api.EvaluationOut:
    return api.EvaluationOut(
        id=e.id,
        passed=e.passed,
        min_score=e.min_score,
        plan_version=e.plan_version,
        is_current=e.plan_version == project.plan_version,
        checklist=[
            api.ChecklistOut(
                **c,
                title=CATEGORY_TITLES[Category(c["category"])],
                passed=c["score"] >= e.min_score,
            )
            for c in e.checklist
        ],
        created_at=e.created_at,
    )


def project_detail(db: Session, project: Project) -> api.ProjectDetail:
    db.refresh(project)
    open_suggestions = db.scalars(
        select(SuggestionRow)
        .where(
            SuggestionRow.project_id == project.id,
            SuggestionRow.status.in_(["PENDING", "DEFERRED"]),
        )
        .order_by(SuggestionRow.id)
    ).all()
    latest: dict[str, SuggestionRow] = {s.category: s for s in open_suggestions}
    evaluation = latest_evaluation(db, project)
    return api.ProjectDetail(
        **project_summary(project).model_dump(),
        initial_idea=project.initial_idea,
        prompt_version=project.prompt_version,
        plan_version=project.plan_version,
        completed_at=project.completed_at,
        ai_busy=project.busy_since is not None,
        failed_action=project.failed_action,
        items=[
            api.ItemOut(
                category=item.category,
                title=CATEGORY_TITLES[Category(item.category)],
                status=item.status,
                content=item.content,
                min_elements=MIN_ELEMENTS[Category(item.category)],
                latest_suggestion=suggestion_out(latest[item.category])
                if item.category in latest
                else None,
                updated_at=item.updated_at,
            )
            for item in project.items
        ],
        latest_evaluation=evaluation_out(evaluation, project) if evaluation else None,
        plan_updated_at=project.plan_updated_at,
    )


def message_out(db: Session, m: Message, project: Project) -> api.MessageOut:
    db.refresh(m)
    return api.MessageOut(
        id=m.id,
        role=m.role,
        agent=m.agent,
        content=m.content,
        next_stage=m.next_stage,
        next_question=m.next_question,
        status=m.status,
        error_code=m.error_code,
        issue_id=m.issue_id,
        suggestions=[suggestion_out(s) for s in m.suggestions],
        issues=[
            api.IssueOut(
                id=i.id,
                type=i.type,
                categories=i.categories,
                description=i.description,
                question=i.question,
            )
            for i in m.issues
        ],
        evaluation=evaluation_out(m.evaluation, project) if m.evaluation else None,
        created_at=m.created_at,
    )


def messages(db: Session, project: Project) -> list[api.MessageOut]:
    rows = db.scalars(
        select(Message).where(Message.project_id == project.id).order_by(Message.id)
    ).all()
    return [message_out(db, m, project) for m in rows]


def debug_info(ctx: Ctx, enabled: bool) -> dict | None:
    if not enabled:
        return None
    return {
        "llmCalls": [c.summary() for c in ctx.calls],
        "totalLatencyMs": round(sum(c.latency_ms for c in ctx.calls), 2),
        "totalCostUsd": round(sum(c.estimated_cost_usd for c in ctx.calls), 6),
    }


def action_result(ctx: Ctx, project: Project, debug: bool) -> api.ActionResult:
    return api.ActionResult(
        project=project_detail(ctx.db, project),
        messages=[message_out(ctx.db, m, project) for m in ctx.new_messages],
        just_completed=ctx.just_completed,
        warnings=[api.Warning_(**w) for w in ctx.warnings],
        debug=debug_info(ctx, debug),
    )


def document_out(doc: Document, project: Project) -> api.DocumentOut:
    sections = [api.DocumentSection(**s) for s in doc.sections]
    return api.DocumentOut(
        id=doc.id,
        title=doc.title,
        plan_version=doc.plan_version,
        is_stale=doc.plan_version != project.plan_version,
        confirmed_count=doc.confirmed_count,
        total=len(CATEGORIES),
        sections=sections,
        unconfirmed=[s for s in sections if not s.generated],
        markdown=doc.markdown,
        created_at=doc.created_at,
    )
