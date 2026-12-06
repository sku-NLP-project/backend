"""LLM user 입력 조립. 형식은 app/prompts/README.md 입력 규약을 따른다."""

import json

from app.core.constants import CATEGORIES, Category, ItemStatus

PlanState = dict[str, dict[str, str]]


def empty_state() -> PlanState:
    return {c.value: {"status": ItemStatus.EMPTY.value, "content": ""} for c in CATEGORIES}


def format_history(turns: list[tuple[int, str, str]]) -> str:
    """turns: (턴 번호, 사용자 메시지, IDEON 질문)"""
    lines: list[str] = []
    for no, user, question in turns:
        lines.append(f"Turn {no} 사용자: {user}")
        if question:
            lines.append(f"Turn {no} IDEON 질문: {question}")
    return "\n".join(lines) if lines else "(없음)"


def _state_json(state: PlanState) -> str:
    return json.dumps(state, ensure_ascii=False, indent=2)


def planner_input(user_message: str) -> str:
    return f"[사용자 메시지]\n{user_message}"


def interviewer_input(state: PlanState, history: str, user_message: str) -> str:
    return (
        f"[기획 상태]\n{_state_json(state)}\n\n"
        f"[대화 이력]\n{history}\n\n"
        f"[사용자 메시지]\n{user_message}"
    )


def critic_input(state: PlanState, history: str) -> str:
    return f"[기획 상태]\n{_state_json(state)}\n\n[대화 이력]\n{history}"


def evaluator_input(state: PlanState) -> str:
    return f"[기획 상태]\n{_state_json(state)}"


def writer_input(title: str, state: PlanState) -> str:
    lines = [
        f"- {c.value}: {state[c.value]['content']}"
        for c in CATEGORIES
        if state[c.value]["status"] == ItemStatus.CONFIRMED and state[c.value]["content"].strip()
    ]
    confirmed = "\n".join(lines) if lines else "(확정 항목 없음)"
    return f"[프로젝트 제목]\n{title.strip() or '미정 프로젝트'}\n\n[확정 항목]\n{confirmed}"


def single_input(version: str, history: str, user_message: str) -> str:
    # V1·V2: 사용자 메시지만, V3: 대화 이력 + 사용자 메시지 (기획 상태는 서버에서만 누적)
    if version == "v3":
        return f"[대화 이력]\n{history}\n\n[사용자 메시지]\n{user_message}"
    return f"[사용자 메시지]\n{user_message}"


def confirmed_categories(state: PlanState) -> set[Category]:
    return {
        Category(k)
        for k, v in state.items()
        if v["status"] == ItemStatus.CONFIRMED and v["content"].strip()
    }
