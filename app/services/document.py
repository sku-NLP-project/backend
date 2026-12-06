"""최종 기획서: 확정 항목만 Writer에 전달하고 미확정 섹션은 서버가 고정 문구로 구성."""

from datetime import UTC, timedelta, timezone

from sqlalchemy import select

from app.core.constants import (
    CATEGORIES,
    CATEGORY_TITLES,
    DRAFT_PLACEHOLDER,
    EMPTY_PLACEHOLDER,
    ItemStatus,
    Role,
)
from app.core.errors import AppError, llm_error
from app.db.models import Document, Project, now
from app.llm import inputs
from app.llm.schemas import WriterOutput
from app.services.planning import Ctx, acquire, log_result, plan_state, release, run_llm

KST = timezone(timedelta(hours=9))
STATUS_LABELS = {ItemStatus.DRAFT: "검토 필요", ItemStatus.EMPTY: "미작성"}


def latest_document(ctx: Ctx, project: Project) -> Document | None:
    return ctx.db.scalars(
        select(Document)
        .where(Document.project_id == project.id)
        .order_by(Document.id.desc())
        .limit(1)
    ).first()


def generate(ctx: Ctx, project: Project) -> tuple[Document, bool]:
    """현재 plan_version 기준 문서가 있으면 재사용 (Writer 중복 호출 방지)."""
    doc = latest_document(ctx, project)
    if doc is not None and doc.plan_version == project.plan_version:
        return doc, False
    acquire(ctx, project)
    try:
        doc = _build(ctx, project)
        ctx.db.add(doc)
        ctx.db.commit()
        return doc, True
    finally:
        release(ctx, project)


def _build(ctx: Ctx, project: Project) -> Document:
    state = plan_state(project)
    confirmed = inputs.confirmed_categories(state)
    title = project.title
    written: dict[str, str] = {}
    if confirmed:
        result = run_llm(
            ctx,
            project,
            Role.WRITER,
            inputs.writer_input(project.title, state),
            confirmed=confirmed,
            context={"state": state, "confirmed": confirmed, "title": project.title},
        )
        log_result(ctx, project, result)
        if not result.ok:
            raise llm_error(result.error_type, result.request_id)
        out: WriterOutput = result.output
        title = out.title.strip() or project.title
        written = {s.category.value: s.content for s in out.sections}

    sections = []
    for c in CATEGORIES:
        status = ItemStatus(state[c.value]["status"])
        if c.value in written:
            content, generated = written[c.value], True
        else:
            content = DRAFT_PLACEHOLDER if status == ItemStatus.DRAFT else EMPTY_PLACEHOLDER
            generated = False
        sections.append(
            {
                "category": c.value,
                "title": CATEGORY_TITLES[c],
                "status": status.value,
                "content": content,
                "generated": generated,
            }
        )
    doc = Document(
        project_id=project.id,
        plan_version=project.plan_version,
        title=title[:200],
        sections=sections,
        markdown="",
        confirmed_count=len(confirmed),
        created_at=now(),
    )
    doc.markdown = to_markdown(doc, sections)
    return doc


def to_markdown(doc: Document, sections: list[dict]) -> str:
    created = doc.created_at.replace(tzinfo=UTC).astimezone(KST)
    total = len(CATEGORIES)
    lines = [
        f"# {doc.title}",
        "",
        f"- 생성 일시: {created:%Y-%m-%d %H:%M}",
        f"- 확정 항목: {doc.confirmed_count}/{total}",
        f"- 미확정 항목: {total - doc.confirmed_count}",
        "",
    ]
    for no, s in enumerate(sections, 1):
        lines.append(f"## {no}. {s['title']}")
        lines.append("")
        if s["generated"]:
            lines.append(s["content"])
        else:
            label = STATUS_LABELS[ItemStatus(s["status"])]
            lines.append(f"> [{label}] {s['content']}")
        lines.append("")
    unconfirmed = [s for s in sections if not s["generated"]]
    if unconfirmed:
        lines.append("## 확인 필요 항목")
        lines.append("")
        for s in unconfirmed:
            lines.append(f"- {s['title']} ({STATUS_LABELS[ItemStatus(s['status'])]})")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def require_document(ctx: Ctx, project: Project) -> Document:
    doc = latest_document(ctx, project)
    if doc is None:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "생성된 최종 기획서가 없습니다.")
    return doc
