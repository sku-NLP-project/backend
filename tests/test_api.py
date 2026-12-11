import threading

from app.core.constants import CATEGORIES, Role
from app.llm.providers import RetryableLLMError
from app.llm.schemas import MAX_SUGGESTIONS

API = "/api/v1"
LONG = "충분히 구체적으로 작성된 확정 내용입니다. 최소 포함 요소를 모두 담았습니다."


def create(client, auth, idea="대학생 스터디 출석 관리 앱", **body):
    res = client.post(f"{API}/projects", json={"idea": idea, **body}, headers=auth)
    assert res.status_code == 201, res.text
    return res.json()


def analyzed(client, auth, **body):
    project = create(client, auth, **body)
    res = client.post(f"{API}/projects/{project['id']}/analyze", headers=auth)
    assert res.status_code == 200, res.text
    return res.json()


def items(project):
    return {i["category"]: i for i in project["items"]}


def confirm_all(client, auth, pid, content=LONG):
    result = None
    for c in CATEGORIES:
        result = client.patch(
            f"{API}/projects/{pid}/items/{c.value}",
            json={"content": content, "confirm": True},
            headers=auth,
        )
        assert result.status_code == 200, result.text
    return result.json()


def test_session_required_and_isolation(client, auth):
    assert client.get(f"{API}/projects").json() == []
    res = client.post(f"{API}/projects", json={"idea": "x"})
    assert res.status_code == 401 and res.json()["error"]["code"] == "SESSION_REQUIRED"
    project = create(client, auth)
    other = {"X-Session-Token": client.post(f"{API}/sessions").json()["sessionToken"]}
    assert client.get(f"{API}/projects/{project['id']}", headers=other).status_code == 404
    assert len(client.get(f"{API}/projects", headers=auth).json()) == 1


def test_create_validation(client, auth):
    res = client.post(f"{API}/projects", json={"idea": "   "}, headers=auth)
    assert res.status_code == 422
    res = client.post(f"{API}/projects", json={"idea": "a" * 2001}, headers=auth)
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"
    project = create(client, auth)
    assert project["analysisStatus"] == "PENDING" and project["currentStage"] == "IDEA_ANALYSIS"
    assert all(i["status"] == "EMPTY" for i in project["items"]) and len(project["items"]) == 10
    assert project["progress"] == {
        "confirmed": 0,
        "draft": 0,
        "empty": 10,
        "total": 10,
        "percent": 0,
    }


def test_analyze_creates_drafts_never_confirmed(client, auth, fake):
    result = analyzed(client, auth)
    project = result["project"]
    assert project["analysisStatus"] == "DONE"
    assert items(project)["SERVICE_OVERVIEW"]["status"] == "DRAFT"
    assert project["progress"]["confirmed"] == 0
    planner = result["messages"][0]
    assert planner["agent"] == "Planner" and planner["suggestions"][0]["status"] == "PENDING"
    assert project["currentStage"] == "PROBLEM_DEFINITION"
    res = client.post(f"{API}/projects/{project['id']}/analyze", headers=auth)
    assert res.status_code == 409 and res.json()["error"]["code"] == "ALREADY_ANALYZED"


def test_analyze_failure_keeps_project_and_retry(client, auth, fake, settings):
    project = create(client, auth)
    for _ in range(settings.llm_max_retries + 1):
        fake.push(Role.PLANNER, RetryableLLMError("LLM_TIMEOUT", "t"))
    res = client.post(f"{API}/projects/{project['id']}/analyze", headers=auth)
    body = res.json()
    assert res.status_code == 504 and body["error"]["retryable"] and body["error"]["requestId"]
    detail = client.get(f"{API}/projects/{project['id']}", headers=auth).json()
    assert detail["analysisStatus"] == "FAILED" and detail["failedAction"]["type"] == "analyze"
    assert all(i["status"] == "EMPTY" for i in detail["items"]) and not detail["aiBusy"]
    res = client.post(f"{API}/projects/{project['id']}/retry", headers=auth)
    assert res.status_code == 200 and res.json()["project"]["analysisStatus"] == "DONE"
    msgs = client.get(f"{API}/projects/{project['id']}/messages", headers=auth).json()
    assert [m["role"] for m in msgs].count("user") == 1  # 재시도 시 사용자 메시지 중복 없음


def test_llm_done_does_not_complete_project(client, auth, fake):
    project = analyzed(client, auth)["project"]
    fake.push(
        Role.INTERVIEWER,
        {"message": "완료", "suggestions": [], "next_stage": "DONE", "next_question": ""},
    )
    res = client.post(
        f"{API}/projects/{project['id']}/messages", json={"content": "이제 끝"}, headers=auth
    )
    project = res.json()["project"]
    assert res.status_code == 200 and not project["completed"]
    assert project["currentStage"] != "FINAL_REVIEW" and not res.json()["justCompleted"]


def test_interviewer_suggestion_and_accept_runs_critic(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    fake.push(
        Role.INTERVIEWER,
        {
            "message": "정리",
            "suggestions": [
                {
                    "category": "PROBLEM_DEFINITION",
                    "content": "출석 기록 누락이 잦음",
                    "reason": "답변",
                }
            ],
            "next_stage": "TARGET_USER",
            "next_question": "누가 쓰나요?",
        },
    )
    res = client.post(
        f"{API}/projects/{pid}/messages", json={"content": "누락이 많아요"}, headers=auth
    )
    body = res.json()
    item = items(body["project"])["PROBLEM_DEFINITION"]
    assert item["status"] == "DRAFT" and item["latestSuggestion"]["status"] == "PENDING"
    sid = item["latestSuggestion"]["id"]

    res = client.post(f"{API}/projects/{pid}/suggestions/{sid}/accept", headers=auth)
    body = res.json()
    assert items(body["project"])["PROBLEM_DEFINITION"]["status"] == "CONFIRMED"
    assert [m["agent"] for m in body["messages"]] == ["Critic"]
    res = client.post(f"{API}/projects/{pid}/suggestions/{sid}/accept", headers=auth)
    assert res.status_code == 409


def test_ai_suggestion_never_overwrites_confirmed(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    client.patch(
        f"{API}/projects/{pid}/items/TARGET_USER",
        json={"content": "대학생 스터디장", "confirm": True},
        headers=auth,
    )
    fake.push(
        Role.INTERVIEWER,
        {
            "message": "m",
            "suggestions": [{"category": "TARGET_USER", "content": "직장인", "reason": "r"}],
            "next_stage": "USER_NEEDS",
            "next_question": "q",
        },
    )
    res = client.post(f"{API}/projects/{pid}/messages", json={"content": "직장인도"}, headers=auth)
    item = items(res.json()["project"])["TARGET_USER"]
    assert item["status"] == "CONFIRMED" and item["content"] == "대학생 스터디장"
    assert item["latestSuggestion"]["content"] == "직장인"


def test_confirm_blocked_for_placeholder(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    for content in ("미정", "없음", "abc"):
        res = client.patch(
            f"{API}/projects/{pid}/items/FEASIBILITY",
            json={"content": content, "confirm": True},
            headers=auth,
        )
        assert res.status_code == 422 and res.json()["error"]["code"] == "ITEM_NOT_CONFIRMABLE"
    detail = client.get(f"{API}/projects/{pid}", headers=auth).json()
    assert items(detail)["FEASIBILITY"]["status"] == "EMPTY"
    res = client.patch(
        f"{API}/projects/{pid}/items/FEASIBILITY", json={"content": "미정"}, headers=auth
    )
    assert (
        res.status_code == 200 and items(res.json()["project"])["FEASIBILITY"]["status"] == "DRAFT"
    )


def test_all_confirmed_is_not_enough_for_done(client, auth, fake):
    """조기 DONE 방지: 10개 확정이어도 Evaluator 최소 포함 요소 검증 미통과 시 미완료."""
    pid = analyzed(client, auth)["project"]["id"]
    body = confirm_all(client, auth, pid, content="짧은 확정 내용")  # Mock Evaluator 0.5점
    project = body["project"]
    assert project["progress"]["confirmed"] == 10
    assert not project["completed"] and not body["justCompleted"]
    assert project["latestEvaluation"]["passed"] is False
    assert project["currentStage"] != "FINAL_REVIEW"
    assert "Evaluator" in [m["agent"] for m in body["messages"]]


def test_completion_and_reopen(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    body = confirm_all(client, auth, pid)
    project = body["project"]
    assert project["completed"] and body["justCompleted"]
    assert project["currentStage"] == "FINAL_REVIEW" and project["latestEvaluation"]["passed"]

    # 같은 상태로 재검증 요청 시 Evaluator 재호출 없음
    calls = len(fake.calls)
    res = client.post(f"{API}/projects/{pid}/evaluate", headers=auth)
    assert res.status_code == 200 and len(fake.calls) == calls

    # 확정 항목 수정 후 저장 → DRAFT, 완료 해제, Critic 재검토
    res = client.patch(
        f"{API}/projects/{pid}/items/MVP_SCOPE", json={"content": LONG + " 수정"}, headers=auth
    )
    body = res.json()
    assert items(body["project"])["MVP_SCOPE"]["status"] == "DRAFT"
    assert not body["project"]["completed"] and "Critic" in [m["agent"] for m in body["messages"]]


def test_evaluator_failure_keeps_incomplete(client, auth, fake, settings):
    pid = analyzed(client, auth)["project"]["id"]
    for _ in range(settings.llm_max_retries + 1):
        fake.push(Role.EVALUATOR, RetryableLLMError("LLM_UNAVAILABLE", "x"))
    body = confirm_all(client, auth, pid)
    assert not body["project"]["completed"]
    assert body["warnings"][0]["code"] == "EVALUATION_FAILED"
    res = client.post(f"{API}/projects/{pid}/evaluate", headers=auth)
    assert res.json()["project"]["completed"]


def confirm(client, auth, pid, category, content=LONG):
    res = client.patch(
        f"{API}/projects/{pid}/items/{category.value}",
        json={"content": content, "confirm": True},
        headers=auth,
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_last_confirm_runs_critic_and_evaluator_in_parallel(client, auth, fake, monkeypatch):
    pid = analyzed(client, auth)["project"]["id"]
    for c in CATEGORIES[:-1]:
        confirm(client, auth, pid, c)

    # 두 호출이 동시에 진행 중일 때만 barrier 통과 (순차 실행이면 timeout으로 실패)
    barrier = threading.Barrier(2, timeout=5)
    generate = fake.generate

    def concurrent_generate(role, *args, **kwargs):
        if role in (Role.CRITIC, Role.EVALUATOR):
            barrier.wait()
        return generate(role, *args, **kwargs)

    monkeypatch.setattr(fake, "generate", concurrent_generate)
    body = confirm(client, auth, pid, CATEGORIES[-1])
    assert body["warnings"] == []
    assert [m["agent"] for m in body["messages"]][-2:] == ["Critic", "Evaluator"]
    assert body["project"]["completed"] and body["justCompleted"]


def test_last_confirm_critic_failure_still_evaluates(client, auth, fake, settings):
    pid = analyzed(client, auth)["project"]["id"]
    for c in CATEGORIES[:-1]:
        confirm(client, auth, pid, c)
    for _ in range(settings.llm_max_retries + 1):
        fake.push(Role.CRITIC, RetryableLLMError("LLM_UNAVAILABLE", "x"))
    body = confirm(client, auth, pid, CATEGORIES[-1])
    assert [w["code"] for w in body["warnings"]] == ["REVIEW_FAILED"]
    assert [m["agent"] for m in body["messages"]][-1] == "Evaluator"
    assert body["project"]["completed"]


def test_message_failure_preserves_state_and_retry(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    before = client.get(f"{API}/projects/{pid}", headers=auth).json()
    too_many = [
        {"category": c.value, "content": "c", "reason": "r"}
        for c in CATEGORIES[: MAX_SUGGESTIONS + 1]
    ]
    fake.push(
        Role.INTERVIEWER,
        {"message": "m", "suggestions": too_many, "next_stage": "USER_NEEDS", "next_question": "q"},
    )
    res = client.post(f"{API}/projects/{pid}/messages", json={"content": "답변"}, headers=auth)
    assert res.status_code == 502 and res.json()["error"]["code"] == "LLM_INVALID_RESPONSE"
    after = client.get(f"{API}/projects/{pid}", headers=auth).json()
    assert after["items"] == before["items"] and after["planVersion"] == before["planVersion"]
    msgs = client.get(f"{API}/projects/{pid}/messages", headers=auth).json()
    assert msgs[-1]["role"] == "user" and msgs[-1]["status"] == "FAILED"

    res = client.post(f"{API}/projects/{pid}/retry", headers=auth)
    assert res.status_code == 200
    msgs = client.get(f"{API}/projects/{pid}/messages", headers=auth).json()
    assert [m["content"] for m in msgs if m["role"] == "user"].count("답변") == 1
    assert msgs[-2]["status"] == "OK" and msgs[-1]["agent"] == "Interviewer"
    assert client.post(f"{API}/projects/{pid}/retry", headers=auth).status_code == 409


def test_history_passed_to_interviewer(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    client.post(f"{API}/projects/{pid}/messages", json={"content": "두 번째"}, headers=auth)
    client.post(f"{API}/projects/{pid}/messages", json={"content": "세 번째"}, headers=auth)
    role, user_input = fake.calls[-1]
    assert role == "Interviewer"
    assert "Turn 1 사용자: 대학생 스터디 출석 관리 앱" in user_input
    assert "Turn 2 사용자: 두 번째" in user_input and user_input.endswith("세 번째")


def test_issue_first_message(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    fake.push(
        Role.CRITIC,
        {
            "message": "모순",
            "issues": [
                {"type": "CONTRADICTION", "categories": ["FEASIBILITY"], "description": "충돌",
                 "question": "어느 쪽?"}
            ],
        },
    )  # fmt: skip
    body = client.patch(
        f"{API}/projects/{pid}/items/FEASIBILITY",
        json={"content": LONG, "confirm": True},
        headers=auth,
    ).json()
    issue_id = body["messages"][0]["issues"][0]["id"]
    res = client.post(
        f"{API}/projects/{pid}/messages",
        json={"content": "이것부터", "issueId": issue_id},
        headers=auth,
    )
    assert res.status_code == 200 and "충돌" in fake.calls[-1][1]


def test_busy_project_conflict(client, auth, fake):
    from app.db.models import Project, now
    from app.db.session import SessionLocal

    pid = analyzed(client, auth)["project"]["id"]
    with SessionLocal() as db:
        db.get(Project, pid).busy_since = now()
        db.commit()
    res = client.post(f"{API}/projects/{pid}/messages", json={"content": "a"}, headers=auth)
    assert res.status_code == 409 and res.json()["error"]["code"] == "AI_BUSY"


def test_single_versions(client, auth, fake):
    v1 = analyzed(client, auth, promptVersion="v1")
    assert v1["project"]["promptVersion"] == "v1" and fake.calls[-1][0] == "Single"
    v3 = analyzed(client, auth, promptVersion="v3")["project"]
    client.post(f"{API}/projects/{v3['id']}/messages", json={"content": "후속"}, headers=auth)
    role, user_input = fake.calls[-1]
    assert role == "Single" and user_input.startswith("[대화 이력]\nTurn 1 사용자")
    res = client.post(f"{API}/projects", json={"idea": "x", "promptVersion": "v9"}, headers=auth)
    assert res.status_code == 422


def test_document_only_confirmed_to_writer(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    client.patch(
        f"{API}/projects/{pid}/items/TARGET_USER",
        json={"content": "대학생 스터디장", "confirm": True},
        headers=auth,
    )
    res = client.post(f"{API}/projects/{pid}/document", headers=auth)
    doc = res.json()["document"]
    assert res.status_code == 200 and res.json()["regenerated"]
    writer_input = [c for c in fake.calls if c[0] == "Writer"][-1][1]
    assert "TARGET_USER" in writer_input and "SERVICE_OVERVIEW" not in writer_input
    sections = {s["category"]: s for s in doc["sections"]}
    assert [s["category"] for s in doc["sections"]] == [c.value for c in CATEGORIES]
    assert sections["TARGET_USER"]["generated"]
    assert sections["SERVICE_OVERVIEW"]["content"].startswith("확정되지 않은 항목")
    assert sections["FEASIBILITY"]["content"] == "작성되지 않은 항목입니다."
    assert doc["confirmedCount"] == 1 and len(doc["unconfirmed"]) == 9
    assert "- 확정 항목: 1/10" in doc["markdown"] and "## 확인 필요 항목" in doc["markdown"]

    writer_calls = len([c for c in fake.calls if c[0] == "Writer"])
    res = client.post(f"{API}/projects/{pid}/document", headers=auth)
    assert not res.json()["regenerated"]
    assert len([c for c in fake.calls if c[0] == "Writer"]) == writer_calls
    assert not client.get(f"{API}/projects/{pid}/document", headers=auth).json()["isStale"]


def test_document_writer_extra_section_rejected(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    client.patch(
        f"{API}/projects/{pid}/items/TARGET_USER",
        json={"content": "대학생 스터디장", "confirm": True},
        headers=auth,
    )
    fake.push(
        Role.WRITER,
        {
            "title": "t",
            "sections": [
                {"category": "TARGET_USER", "content": "a"},
                {"category": "FEASIBILITY", "content": "임의 생성"},
            ],
        },
    )
    res = client.post(f"{API}/projects/{pid}/document", headers=auth)
    assert res.status_code == 502
    assert client.get(f"{API}/projects/{pid}/document", headers=auth).status_code == 404


def test_document_without_confirmed_skips_writer(client, auth, fake):
    pid = analyzed(client, auth)["project"]["id"]
    res = client.post(f"{API}/projects/{pid}/document", headers=auth)
    assert res.status_code == 200 and not [c for c in fake.calls if c[0] == "Writer"]


def test_debug_header(client, auth, fake):
    project = create(client, auth)
    res = client.post(f"{API}/projects/{project['id']}/analyze", headers={**auth, "X-Debug": "1"})
    call = res.json()["debug"]["llmCalls"][0]
    assert call["role"] == "Planner" and call["schemaValid"] and "latencyMs" in call


def test_defer_suggestion(client, auth, fake):
    project = analyzed(client, auth)["project"]
    sid = items(project)["SERVICE_OVERVIEW"]["latestSuggestion"]["id"]
    res = client.post(f"{API}/projects/{project['id']}/suggestions/{sid}/defer", headers=auth)
    item = items(res.json()["project"])["SERVICE_OVERVIEW"]
    assert item["status"] == "DRAFT" and item["latestSuggestion"]["status"] == "DEFERRED"
    res = client.post(f"{API}/projects/{project['id']}/suggestions/{sid}/accept", headers=auth)
    assert items(res.json()["project"])["SERVICE_OVERVIEW"]["status"] == "CONFIRMED"
