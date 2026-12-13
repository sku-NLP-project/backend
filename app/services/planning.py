"""기획 상태 관리 및 LLM 역할 호출 흐름.

상태 원칙
- LLM 응답 반영은 DRAFT까지만. CONFIRMED 전환은 사용자 확정 요청(제안 확정, 항목 확정)으로만
- CONFIRMED 항목 content는 LLM 응답으로 변경하지 않음
- LLM의 next_stage "DONE"은 완료 판단에 사용하지 않음
- 완료 = 10개 항목 CONFIRMED + 현재 plan_version 기준 Evaluator 검증 통과
- LLM 응답 검증 실패 시 응답 전체 미반영, 기존 상태 유지
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import (
    CATEGORIES,
    MAX_ITEM_LENGTH,
    MAX_MESSAGE_LENGTH,
    MIN_CONFIRM_LENGTH,
    PLACEHOLDER_CONTENTS,
    PROMPT_VERSIONS,
    AnalysisStatus,
    Category,
    ItemStatus,
    Role,
    Stage,
    SuggestionStatus,
)
from app.core.errors import AppError, llm_error
from app.db.models import (
    AnonSession,
    Evaluation,
    Message,
    PlanItem,
    Project,
    ReviewIssue,
    SuggestionRow,
    now,
)
from app.llm import inputs
from app.llm.client import LLMResult, call_llm, write_log
from app.llm.schemas import (
    CriticOutput,
    EvaluatorOutput,
    InterviewerOutput,
    PlannerOutput,
    SingleOutput,
)


@dataclass
class Ctx:
    db: Session
    settings: Settings
    calls: list[LLMResult] = field(default_factory=list)
    new_messages: list[Message] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    just_completed: bool = False


# ---------- 조회 헬퍼 ----------


def get_project(db: Session, session: AnonSession, project_id: int) -> Project:
    project = db.get(Project, project_id)
    # 다른 세션의 프로젝트는 존재 여부를 노출하지 않음
    if project is None or project.session_id != session.id:
        raise AppError(404, "PROJECT_NOT_FOUND", "프로젝트를 찾을 수 없습니다.")
    return project


def item_of(project: Project, category: Category | str) -> PlanItem:
    for item in project.items:
        if item.category == str(category):
            return item
    raise AppError(404, "ITEM_NOT_FOUND", "기획 항목을 찾을 수 없습니다.")


def plan_state(project: Project) -> inputs.PlanState:
    state = inputs.empty_state()
    for item in project.items:
        state[item.category] = {"status": item.status, "content": item.content}
    return state


def all_confirmed(project: Project) -> bool:
    return all(i.status == ItemStatus.CONFIRMED for i in project.items)


def history_turns(db: Session, project: Project) -> list[tuple[int, str, str]]:
    """프롬프트 README 대화 이력: 성공한 사용자 메시지와 그 턴의 IDEON 질문만 포함."""
    rows = db.scalars(
        select(Message).where(Message.project_id == project.id).order_by(Message.id)
    ).all()
    turns: list[list] = []
    for m in rows:
        if m.role == "user" and m.status == "OK":
            turns.append([len(turns) + 1, m.content, ""])
        elif m.role == "assistant" and m.next_question and turns:
            turns[-1][2] = m.next_question
    return [tuple(t) for t in turns]


def latest_evaluation(db: Session, project: Project) -> Evaluation | None:
    return db.scalars(
        select(Evaluation)
        .where(Evaluation.project_id == project.id)
        .order_by(Evaluation.id.desc())
        .limit(1)
    ).first()


# ---------- 상태 변경 헬퍼 ----------


def touch(project: Project, plan_changed: bool = False) -> None:
    project.updated_at = now()
    if plan_changed:
        project.plan_version += 1
        project.plan_updated_at = project.updated_at


def check_confirmable(content: str) -> None:
    """확정 시점 구조 검증. 의미 검증(최소 포함 요소)은 완료 시 Evaluator가 담당."""
    text = content.strip()
    if not text:
        raise AppError(422, "ITEM_NOT_CONFIRMABLE", "내용이 비어 있는 항목은 확정할 수 없습니다.")
    if text.lower() in PLACEHOLDER_CONTENTS or len(text) < MIN_CONFIRM_LENGTH:
        raise AppError(
            422,
            "ITEM_NOT_CONFIRMABLE",
            "내용이 구체적이지 않아 확정할 수 없습니다. 최소 포함 요소를 채워 주세요.",
        )


def apply_ai_content(
    ctx: Ctx, project: Project, message: Message, category: Category, content: str, reason
) -> bool:
    """AI 제안 반영: 제안 카드 생성. 미확정 항목만 DRAFT content로 갱신."""
    for old in ctx.db.scalars(
        select(SuggestionRow).where(
            SuggestionRow.project_id == project.id,
            SuggestionRow.category == category.value,
            SuggestionRow.status == SuggestionStatus.PENDING.value,
        )
    ):
        old.status = SuggestionStatus.SUPERSEDED.value
        old.resolved_at = now()
    ctx.db.add(
        SuggestionRow(
            project_id=project.id,
            message_id=message.id,
            category=category.value,
            content=content,
            reason=reason,
        )
    )
    item = item_of(project, category)
    if item.status == ItemStatus.CONFIRMED:
        return False
    if item.content == content and item.status == ItemStatus.DRAFT:
        return False
    item.content = content
    item.status = ItemStatus.DRAFT.value
    item.updated_at = now()
    return True


def update_stage(project: Project, llm_next_stage: str | None = None, failing=None) -> None:
    if project.completed:
        project.current_stage = Stage.FINAL_REVIEW.value
        return
    pending = [i.category for i in project.items if i.status != ItemStatus.CONFIRMED]
    if llm_next_stage in pending:
        project.current_stage = llm_next_stage
    elif pending:
        project.current_stage = pending[0]
    elif failing:
        project.current_stage = failing[0]


def add_assistant(ctx: Ctx, project: Project, agent: Role, content: str, **kw) -> Message:
    msg = Message(project_id=project.id, role="assistant", agent=agent.value, content=content, **kw)
    ctx.db.add(msg)
    ctx.db.flush()
    ctx.new_messages.append(msg)
    return msg


# ---------- 동시 요청 방지 ----------


def acquire(ctx: Ctx, project: Project) -> None:
    cutoff = now() - timedelta(seconds=ctx.settings.ai_lock_seconds)
    result = ctx.db.execute(
        update(Project)
        .where(
            Project.id == project.id,
            or_(Project.busy_since.is_(None), Project.busy_since < cutoff),
        )
        .values(busy_since=now())
    )
    ctx.db.commit()
    if result.rowcount == 0:
        raise AppError(
            409, "AI_BUSY", "이전 요청을 처리하고 있습니다. 잠시 후 다시 시도해 주세요.", True
        )
    ctx.db.refresh(project)


def release(ctx: Ctx, project: Project) -> None:
    # 각 단계는 성공·실패 모두 커밋 후 반환하므로, 남은 미커밋 변경은 오류로 중단된 것뿐
    ctx.db.rollback()
    ctx.db.execute(update(Project).where(Project.id == project.id).values(busy_since=None))
    ctx.db.commit()


# ---------- LLM 호출 ----------


def _llm_kwargs(ctx: Ctx, project: Project) -> dict:
    turn = ctx.db.scalar(
        select(func.count(Message.id)).where(
            Message.project_id == project.id, Message.role == "user", Message.status != "FAILED"
        )
    )
    return {
        "state_before": plan_state(project),
        "log_extra": {"project_id": project.id, "turn": turn or 1},
        "settings": ctx.settings,
        "defer_log": True,
    }


def run_llm(ctx: Ctx, project: Project, role: Role, user_input: str, **kw) -> LLMResult:
    # V1~V3 프로젝트의 Critic·Evaluator·Writer는 V4 역할 프롬프트 공통 사용 (prompts.prompt_path)
    result = call_llm(role, project.prompt_version, user_input, **_llm_kwargs(ctx, project), **kw)
    ctx.calls.append(result)
    return result


def run_llm_parallel(
    ctx: Ctx, project: Project, jobs: list[tuple[Role, str, dict]]
) -> list[LLMResult]:
    """서로 의존하지 않는 역할 호출을 동시에 실행. DB 조회는 호출 전에 현재 스레드에서만 수행."""
    base = _llm_kwargs(ctx, project)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [
            pool.submit(call_llm, role, project.prompt_version, user_input, **base, **kw)
            for role, user_input, kw in jobs
        ]
        results = [f.result() for f in futures]
    ctx.calls.extend(results)
    return results


def log_result(ctx: Ctx, project: Project, result: LLMResult) -> None:
    applied = result.ok
    write_log(
        ctx.settings.llm_log_path,
        {**result.log_record, "state_after": plan_state(project), "applied": applied},
    )


# ---------- 프로젝트 ----------


def create_project(
    ctx: Ctx, session: AnonSession, idea: str, prompt_version: str | None
) -> Project:
    idea = idea.strip()
    if not idea:
        raise AppError(422, "VALIDATION_ERROR", "아이디어를 입력해 주세요.")
    version = ctx.settings.prompt_version
    if prompt_version:
        if not ctx.settings.is_dev:
            raise AppError(
                403, "PROMPT_VERSION_FORBIDDEN", "프롬프트 버전 지정은 개발 환경에서만 가능합니다."
            )
        version = prompt_version
    if version not in PROMPT_VERSIONS:
        raise AppError(422, "VALIDATION_ERROR", f"지원하지 않는 프롬프트 버전입니다: {version}")

    project = Project(
        session_id=session.id,
        title=idea.splitlines()[0][:30],
        initial_idea=idea,
        prompt_version=version,
        items=[PlanItem(category=c.value) for c in CATEGORIES],
    )
    ctx.db.add(project)
    ctx.db.flush()
    ctx.db.add(Message(project_id=project.id, role="user", content=idea, status="PENDING"))
    ctx.db.commit()
    return project


# ---------- 초기 분석 (Planner / V1~V3 single) ----------


def analyze(ctx: Ctx, project: Project) -> None:
    if project.analysis_status == AnalysisStatus.DONE:
        raise AppError(409, "ALREADY_ANALYZED", "이미 분석이 완료된 프로젝트입니다.")
    acquire(ctx, project)
    try:
        project.analysis_status = AnalysisStatus.RUNNING.value
        ctx.db.commit()
        _run_analysis(ctx, project)
    finally:
        release(ctx, project)


def _initial_message(ctx: Ctx, project: Project) -> Message:
    return ctx.db.scalars(
        select(Message)
        .where(Message.project_id == project.id, Message.role == "user")
        .order_by(Message.id)
        .limit(1)
    ).one()


def _run_analysis(ctx: Ctx, project: Project) -> None:
    idea_msg = _initial_message(ctx, project)
    if project.prompt_version == "v4":
        result = run_llm(
            ctx,
            project,
            Role.PLANNER,
            inputs.planner_input(project.initial_idea),
            context={"user_message": project.initial_idea},
        )
    else:
        result = run_llm(
            ctx,
            project,
            Role.SINGLE,
            inputs.single_input(project.prompt_version, "(없음)", project.initial_idea),
            context={"user_message": project.initial_idea, "state": plan_state(project)},
        )

    if not result.ok:
        idea_msg.status = "FAILED"
        idea_msg.error_code = result.error_type
        project.analysis_status = AnalysisStatus.FAILED.value
        project.failed_action = {"type": "analyze", "errorCode": result.error_type}
        touch(project)
        log_result(ctx, project, result)
        ctx.db.commit()
        raise llm_error(result.error_type, result.request_id)

    out: PlannerOutput | SingleOutput = result.output
    idea_msg.status = "OK"
    idea_msg.error_code = None
    project.title = out.project_title.strip()[:100] or project.title
    msg = add_assistant(
        ctx,
        project,
        Role.PLANNER if project.prompt_version == "v4" else Role.SINGLE,
        out.message,
        next_stage=out.next_stage,
        next_question=out.next_question,
    )
    changed = False
    for draft in out.drafts:
        changed |= apply_ai_content(ctx, project, msg, draft.category, draft.content, None)
    if isinstance(out, SingleOutput):
        _add_issues(ctx, project, msg, out.issues)
    project.analysis_status = AnalysisStatus.DONE.value
    project.failed_action = None
    touch(project, plan_changed=changed)
    update_stage(project, out.next_stage)
    log_result(ctx, project, result)
    ctx.db.commit()


# ---------- 메시지 전송 (Interviewer / V1~V3 single) ----------


def send_message(ctx: Ctx, project: Project, content: str, issue_id: int | None) -> None:
    content = content.strip()
    if not content:
        raise AppError(422, "VALIDATION_ERROR", "메시지를 입력해 주세요.")
    if len(content) > MAX_MESSAGE_LENGTH:
        raise AppError(
            422, "VALIDATION_ERROR", f"메시지는 {MAX_MESSAGE_LENGTH}자 이하로 입력해 주세요."
        )
    if project.analysis_status != AnalysisStatus.DONE:
        raise AppError(409, "ANALYSIS_REQUIRED", "초기 분석이 완료된 뒤 대화를 이어갈 수 있습니다.")
    if issue_id is not None:
        issue = ctx.db.get(ReviewIssue, issue_id)
        if issue is None or issue.project_id != project.id:
            raise AppError(404, "ISSUE_NOT_FOUND", "검토 이슈를 찾을 수 없습니다.")

    acquire(ctx, project)
    try:
        user_msg = Message(
            project_id=project.id, role="user", content=content, status="PENDING", issue_id=issue_id
        )
        ctx.db.add(user_msg)
        ctx.db.commit()
        _run_turn(ctx, project, user_msg)
    finally:
        release(ctx, project)


def _llm_user_message(ctx: Ctx, user_msg: Message) -> str:
    if user_msg.issue_id is None:
        return user_msg.content
    issue = ctx.db.get(ReviewIssue, user_msg.issue_id)
    return (
        f"(검토 이슈부터 다루기) {issue.description}\n질문: {issue.question}\n\n{user_msg.content}"
    )


def _run_turn(ctx: Ctx, project: Project, user_msg: Message) -> None:
    state = plan_state(project)
    history = inputs.format_history(history_turns(ctx.db, project))
    text = _llm_user_message(ctx, user_msg)
    context = {"state": state, "user_message": text}
    if project.prompt_version == "v4":
        role = Role.INTERVIEWER
        user_input = inputs.interviewer_input(state, history, text)
    else:
        role = Role.SINGLE
        user_input = inputs.single_input(project.prompt_version, history, text)
    result = run_llm(ctx, project, role, user_input, context=context)

    if not result.ok:
        user_msg.status = "FAILED"
        user_msg.error_code = result.error_type
        project.failed_action = {
            "type": "message",
            "messageId": user_msg.id,
            "errorCode": result.error_type,
        }
        touch(project)
        log_result(ctx, project, result)
        ctx.db.commit()
        raise llm_error(result.error_type, result.request_id)

    out: InterviewerOutput | SingleOutput = result.output
    user_msg.status = "OK"
    user_msg.error_code = None
    msg = add_assistant(
        ctx, project, role, out.message, next_stage=out.next_stage, next_question=out.next_question
    )
    items = out.suggestions if isinstance(out, InterviewerOutput) else out.drafts
    changed = False
    for s in items:
        changed |= apply_ai_content(
            ctx, project, msg, s.category, s.content, getattr(s, "reason", None)
        )
    if isinstance(out, SingleOutput):
        _add_issues(ctx, project, msg, out.issues)
    project.failed_action = None
    touch(project, plan_changed=changed)
    # DONE 반환은 무시: 단계는 서버 상태 기준으로 결정
    update_stage(project, out.next_stage)
    log_result(ctx, project, result)
    ctx.db.commit()


def retry(ctx: Ctx, project: Project) -> None:
    action = project.failed_action
    if not action:
        raise AppError(409, "NOTHING_TO_RETRY", "다시 시도할 요청이 없습니다.")
    if action["type"] == "analyze":
        acquire(ctx, project)
        try:
            project.analysis_status = AnalysisStatus.RUNNING.value
            ctx.db.commit()
            _run_analysis(ctx, project)
        finally:
            release(ctx, project)
        return
    user_msg = ctx.db.get(Message, action["messageId"])
    if user_msg is None or user_msg.status != "FAILED":
        project.failed_action = None
        ctx.db.commit()
        raise AppError(409, "NOTHING_TO_RETRY", "다시 시도할 요청이 없습니다.")
    acquire(ctx, project)
    try:
        user_msg.status = "PENDING"
        ctx.db.commit()
        _run_turn(ctx, project, user_msg)
    finally:
        release(ctx, project)


def _add_issues(ctx: Ctx, project: Project, msg: Message, issues) -> None:
    for issue in issues:
        ctx.db.add(
            ReviewIssue(
                project_id=project.id,
                message_id=msg.id,
                type=issue.type.value,
                categories=[c.value for c in issue.categories],
                description=issue.description,
                question=issue.question,
            )
        )


# ---------- 사용자 확정·수정 ----------


def accept_suggestion(ctx: Ctx, project: Project, suggestion_id: int) -> None:
    sug = _suggestion(ctx, project, suggestion_id)
    check_confirmable(sug.content)
    acquire(ctx, project)
    try:
        item = item_of(project, sug.category)
        item.content = sug.content
        item.status = ItemStatus.CONFIRMED.value
        item.updated_at = item.confirmed_at = now()
        sug.status = SuggestionStatus.ACCEPTED.value
        sug.resolved_at = now()
        touch(project, plan_changed=True)
        ctx.db.commit()
        after_change(ctx, project, run_critic=True)
    finally:
        release(ctx, project)


def defer_suggestion(ctx: Ctx, project: Project, suggestion_id: int) -> None:
    sug = _suggestion(ctx, project, suggestion_id, allow_deferred=False)
    sug.status = SuggestionStatus.DEFERRED.value
    sug.resolved_at = now()
    touch(project)
    ctx.db.commit()


def _suggestion(
    ctx: Ctx, project: Project, suggestion_id: int, allow_deferred: bool = True
) -> SuggestionRow:
    sug = ctx.db.get(SuggestionRow, suggestion_id)
    if sug is None or sug.project_id != project.id:
        raise AppError(404, "SUGGESTION_NOT_FOUND", "제안을 찾을 수 없습니다.")
    allowed = {SuggestionStatus.PENDING.value}
    if allow_deferred:
        allowed.add(SuggestionStatus.DEFERRED.value)
    if sug.status not in allowed:
        raise AppError(409, "SUGGESTION_ALREADY_RESOLVED", "이미 처리된 제안입니다.")
    return sug


def update_item(
    ctx: Ctx,
    project: Project,
    category: str,
    content: str,
    confirm: bool,
    suggestion_id: int | None,
) -> None:
    if category not in Category.__members__:
        raise AppError(404, "ITEM_NOT_FOUND", "기획 항목을 찾을 수 없습니다.")
    content = content.strip()
    if not content:
        raise AppError(422, "VALIDATION_ERROR", "내용을 입력해 주세요.")
    if len(content) > MAX_ITEM_LENGTH:
        raise AppError(422, "VALIDATION_ERROR", f"내용은 {MAX_ITEM_LENGTH}자 이하로 입력해 주세요.")
    if confirm:
        check_confirmable(content)
    sug = None
    if suggestion_id is not None:
        sug = _suggestion(ctx, project, suggestion_id)
        if sug.category != category:
            raise AppError(422, "VALIDATION_ERROR", "제안과 기획 항목이 일치하지 않습니다.")

    acquire(ctx, project)
    try:
        item = item_of(project, category)
        was_confirmed = item.status == ItemStatus.CONFIRMED
        content_changed = item.content != content
        new_status = ItemStatus.CONFIRMED if confirm else ItemStatus.DRAFT
        changed = content_changed or item.status != new_status
        item.content = content
        item.status = new_status.value
        item.updated_at = now()
        if confirm:
            item.confirmed_at = item.updated_at
        if sug is not None:
            sug.status = SuggestionStatus.MODIFIED.value
            sug.resolved_at = now()
        touch(project, plan_changed=changed)
        ctx.db.commit()
        # 확정, 또는 확정 항목 수정 시 연관 항목 재검토
        after_change(ctx, project, run_critic=changed and (confirm or was_confirmed))
    finally:
        release(ctx, project)


# ---------- 검토(Critic)·완료 검증(Evaluator) ----------


def after_change(ctx: Ctx, project: Project, run_critic: bool) -> None:
    critic = (
        run_critic
        and project.prompt_version == "v4"
        and any(i.status == ItemStatus.CONFIRMED for i in project.items)
    )
    if critic and all_confirmed(project) and _evaluation_stale(ctx, project):
        # 마지막 확정: Critic·Evaluator는 같은 상태를 입력으로 쓰고 서로의 결과에 의존하지 않음
        # (Critic은 항목을 바꾸지 않음). LLM 호출만 병렬로 하고 반영은 Critic → Evaluator 순서
        critic_result, evaluator_result = run_llm_parallel(
            ctx, project, [_critic_job(ctx, project), _evaluator_job(project)]
        )
        run_critic_review(ctx, project, critic_result)
        refresh_completion(ctx, project, evaluator_result=evaluator_result)
    else:
        if critic:
            run_critic_review(ctx, project)
        refresh_completion(ctx, project)
    ctx.db.commit()


def _critic_job(ctx: Ctx, project: Project) -> tuple[Role, str, dict]:
    state = plan_state(project)
    history = inputs.format_history(history_turns(ctx.db, project))
    return Role.CRITIC, inputs.critic_input(state, history), {"context": {"state": state}}


def _evaluator_job(project: Project) -> tuple[Role, str, dict]:
    state = plan_state(project)
    return Role.EVALUATOR, inputs.evaluator_input(state), {"context": {"state": state}}


def run_critic_review(ctx: Ctx, project: Project, result: LLMResult | None = None) -> None:
    if result is None:
        role, user_input, kw = _critic_job(ctx, project)
        result = run_llm(ctx, project, role, user_input, **kw)
    log_result(ctx, project, result)
    if not result.ok:
        # 검토 실패는 확정 결과를 되돌리지 않고 경고로만 전달
        ctx.warnings.append(_warning("REVIEW_FAILED", result.error_type))
        return
    out: CriticOutput = result.output
    msg = add_assistant(ctx, project, Role.CRITIC, out.message)
    _add_issues(ctx, project, msg, out.issues)


def refresh_completion(
    ctx: Ctx,
    project: Project,
    force: bool = False,
    evaluator_result: LLMResult | None = None,
) -> Evaluation | None:
    """완료 여부 재계산. CONFIRMED 개수만으로 완료 처리하지 않음."""
    was_completed = project.completed
    if not all_confirmed(project):
        project.completed = False
        project.completed_at = None
        update_stage(project)
        return None

    if force or _evaluation_stale(ctx, project):
        evaluation = _run_evaluator(ctx, project, evaluator_result)
    else:
        evaluation = latest_evaluation(ctx.db, project)
    if evaluation is None:
        project.completed = False
        project.completed_at = None
        update_stage(project)
        return None

    project.completed = evaluation.passed
    if evaluation.passed and not was_completed:
        project.completed_at = now()
        ctx.just_completed = True
    if not evaluation.passed:
        project.completed_at = None
    failing = [c["category"] for c in evaluation.checklist if c["score"] < evaluation.min_score]
    update_stage(project, failing=failing)
    return evaluation


def _evaluation_stale(ctx: Ctx, project: Project) -> bool:
    """현재 plan_version 기준 평가 결과가 없으면 Evaluator 호출 필요."""
    evaluation = latest_evaluation(ctx.db, project)
    return evaluation is None or evaluation.plan_version != project.plan_version


def _run_evaluator(
    ctx: Ctx, project: Project, result: LLMResult | None = None
) -> Evaluation | None:
    if result is None:
        role, user_input, kw = _evaluator_job(project)
        result = run_llm(ctx, project, role, user_input, **kw)
    if not result.ok:
        log_result(ctx, project, result)
        ctx.warnings.append(_warning("EVALUATION_FAILED", result.error_type))
        return None
    out: EvaluatorOutput = result.output
    min_score = ctx.settings.completion_min_score
    checklist = [c.model_dump(mode="json") for c in out.checklist]
    passed = all(c["score"] >= min_score for c in checklist)
    msg = add_assistant(ctx, project, Role.EVALUATOR, out.message)
    evaluation = Evaluation(
        project_id=project.id,
        message_id=msg.id,
        plan_version=project.plan_version,
        passed=passed,
        min_score=min_score,
        checklist=checklist,
    )
    ctx.db.add(evaluation)
    ctx.db.flush()
    log_result(ctx, project, result)
    return evaluation


def evaluate(ctx: Ctx, project: Project) -> None:
    if not all_confirmed(project):
        raise AppError(
            409, "NOT_ALL_CONFIRMED", "10개 항목이 모두 확정된 뒤 완료 검증을 할 수 있습니다."
        )
    acquire(ctx, project)
    try:
        refresh_completion(ctx, project)
        ctx.db.commit()
    finally:
        release(ctx, project)


def _warning(code: str, error_type: str | None) -> dict:
    labels = {
        "REVIEW_FAILED": "기획 검토(Critic) 응답을 받지 못했습니다. 변경 내용은 저장되었습니다.",
        "EVALUATION_FAILED": "완료 검증(Evaluator) 응답을 받지 못했습니다. 다시 검증해 주세요.",
    }
    return {"code": code, "message": f"{labels[code]} ({error_type})", "retryable": True}
