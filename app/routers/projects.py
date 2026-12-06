from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.core.deps import debug_enabled, get_ctx, optional_session, require_session
from app.db.models import AnonSession, Project
from app.schemas import api
from app.services import document, planning, views
from app.services.planning import Ctx

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=list[api.ProjectSummary])
def list_projects(
    ctx: Ctx = Depends(get_ctx), session: AnonSession | None = Depends(optional_session)
):
    if session is None:
        return []
    rows = ctx.db.scalars(
        select(Project).where(Project.session_id == session.id).order_by(Project.updated_at.desc())
    ).all()
    return [views.project_summary(p) for p in rows]


@router.post("", response_model=api.ProjectDetail, status_code=201)
def create_project(
    body: api.ProjectCreate,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
):
    project = planning.create_project(ctx, session, body.idea, body.prompt_version)
    return views.project_detail(ctx.db, project)


@router.get("/{project_id}", response_model=api.ProjectDetail)
def get_project(
    project_id: int, ctx: Ctx = Depends(get_ctx), session: AnonSession = Depends(require_session)
):
    return views.project_detail(ctx.db, planning.get_project(ctx.db, session, project_id))


@router.get("/{project_id}/messages", response_model=list[api.MessageOut])
def get_messages(
    project_id: int, ctx: Ctx = Depends(get_ctx), session: AnonSession = Depends(require_session)
):
    return views.messages(ctx.db, planning.get_project(ctx.db, session, project_id))


@router.post("/{project_id}/analyze", response_model=api.ActionResult)
def analyze(
    project_id: int,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.analyze(ctx, project)
    return views.action_result(ctx, project, debug)


@router.post("/{project_id}/messages", response_model=api.ActionResult)
def send_message(
    project_id: int,
    body: api.MessageCreate,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.send_message(ctx, project, body.content, body.issue_id)
    return views.action_result(ctx, project, debug)


@router.post("/{project_id}/retry", response_model=api.ActionResult)
def retry(
    project_id: int,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.retry(ctx, project)
    return views.action_result(ctx, project, debug)


@router.patch("/{project_id}/items/{category}", response_model=api.ActionResult)
def update_item(
    project_id: int,
    category: str,
    body: api.ItemUpdate,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.update_item(ctx, project, category, body.content, body.confirm, body.suggestion_id)
    return views.action_result(ctx, project, debug)


@router.post("/{project_id}/suggestions/{suggestion_id}/accept", response_model=api.ActionResult)
def accept_suggestion(
    project_id: int,
    suggestion_id: int,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.accept_suggestion(ctx, project, suggestion_id)
    return views.action_result(ctx, project, debug)


@router.post("/{project_id}/suggestions/{suggestion_id}/defer", response_model=api.ActionResult)
def defer_suggestion(
    project_id: int,
    suggestion_id: int,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.defer_suggestion(ctx, project, suggestion_id)
    return views.action_result(ctx, project, debug)


@router.post("/{project_id}/evaluate", response_model=api.ActionResult)
def evaluate(
    project_id: int,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    planning.evaluate(ctx, project)
    return views.action_result(ctx, project, debug)


@router.post("/{project_id}/document", response_model=api.DocumentResult)
def generate_document(
    project_id: int,
    ctx: Ctx = Depends(get_ctx),
    session: AnonSession = Depends(require_session),
    debug: bool = Depends(debug_enabled),
):
    project = planning.get_project(ctx.db, session, project_id)
    doc, regenerated = document.generate(ctx, project)
    return api.DocumentResult(
        document=views.document_out(doc, project),
        regenerated=regenerated,
        debug=views.debug_info(ctx, debug),
    )


@router.get("/{project_id}/document", response_model=api.DocumentOut)
def get_document(
    project_id: int, ctx: Ctx = Depends(get_ctx), session: AnonSession = Depends(require_session)
):
    project = planning.get_project(ctx.db, session, project_id)
    return views.document_out(document.require_document(ctx, project), project)
