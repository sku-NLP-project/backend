import json
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.core.constants import CATEGORIES, PROMPT_VERSIONS, Category, Role
from app.llm import inputs
from app.llm.client import call_llm
from app.llm.prompts import load_prompt
from app.llm.providers import (
    FatalLLMError,
    GeminiProvider,
    OpenAIProvider,
    RetryableLLMError,
)
from app.llm.schemas import MAX_SUGGESTIONS, OUTPUT_MODELS, CriticOutput, validate_rules

INTERVIEWER_OK = {
    "message": "정리했어요.",
    "suggestions": [{"category": "TARGET_USER", "content": "대학생 스터디장", "reason": "답변"}],
    "next_stage": "USER_NEEDS",
    "next_question": "가장 불편한 점은?",
}


def last_log(log_path):
    return json.loads(log_path.read_text(encoding="utf-8").strip().splitlines()[-1])


def test_prompts_load_for_all_versions():
    for version in PROMPT_VERSIONS:
        if version == "v4":
            for role in (Role.PLANNER, Role.INTERVIEWER, Role.CRITIC, Role.EVALUATOR, Role.WRITER):
                assert load_prompt(version, role).startswith("#")
        else:
            assert "single" in load_prompt(version, Role.SINGLE).lower() or load_prompt(
                version, Role.SINGLE
            )
    with pytest.raises(ValueError):
        load_prompt("v4", Role.SINGLE)


def test_input_format_follows_prompt_readme():
    state = inputs.empty_state()
    history = inputs.format_history([(1, "아이디어", "첫 질문")])
    text = inputs.interviewer_input(state, history, "답변")
    assert text.startswith("[기획 상태]\n{")
    assert "[대화 이력]\nTurn 1 사용자: 아이디어\nTurn 1 IDEON 질문: 첫 질문" in text
    assert text.endswith("[사용자 메시지]\n답변")
    assert inputs.single_input("v1", history, "m") == "[사용자 메시지]\nm"
    assert inputs.single_input("v3", history, "m").startswith("[대화 이력]\nTurn 1")
    state["MVP_SCOPE"] = {"status": "CONFIRMED", "content": "매칭만 포함"}
    state["FEASIBILITY"] = {"status": "DRAFT", "content": "초안"}
    writer = inputs.writer_input("제목", state)
    assert "- MVP_SCOPE: 매칭만 포함" in writer and "FEASIBILITY" not in writer


def _schema_shape(schema: dict, defs: dict | None = None) -> dict:
    defs = defs or schema.get("$defs", {})
    if "$ref" in schema:
        return _schema_shape(defs[schema["$ref"].split("/")[-1]], defs)
    if "allOf" in schema:
        return _schema_shape(schema["allOf"][0], defs)
    if schema.get("type") == "object":
        return {
            "required": sorted(schema.get("required", [])),
            "props": {k: _schema_shape(v, defs) for k, v in schema["properties"].items()},
        }
    if schema.get("type") == "array":
        return {"items": _schema_shape(schema["items"], defs)}
    if "enum" in schema:
        return {"enum": sorted(map(str, schema["enum"]))}
    return {"type": schema.get("type")}


@pytest.mark.parametrize(
    "file,key,role",
    [
        ("v4/schemas_v4.json", "planner", Role.PLANNER),
        ("v4/schemas_v4.json", "interviewer", Role.INTERVIEWER),
        ("v4/schemas_v4.json", "critic", Role.CRITIC),
        ("v4/schemas_v4.json", "evaluator", Role.EVALUATOR),
        ("v4/schemas_v4.json", "writer", Role.WRITER),
        ("schemas_single.json", "single", Role.SINGLE),
    ],
)
def test_pydantic_models_match_prompt_schemas(settings, file, key, role):
    """프롬프트 담당자의 JSON 스키마가 바뀌면 이 테스트로 감지."""
    expected = json.loads((settings.prompts_dir / file).read_text(encoding="utf-8"))[key]
    actual = OUTPUT_MODELS[role].model_json_schema()
    exp, act = _schema_shape(expected), _schema_shape(actual)
    # score는 JSON에서 숫자 enum(0, 0.5, 1)
    assert exp["required"] == act["required"]
    assert exp["props"].keys() == act["props"].keys()
    assert json.dumps(exp, sort_keys=True).replace(".0", "") == json.dumps(
        act, sort_keys=True
    ).replace(".0", "")


def test_call_success_logs_metrics(fake, log_path):
    fake.push(Role.INTERVIEWER, INTERVIEWER_OK)
    result = call_llm(Role.INTERVIEWER, "v4", "input", state_before={"a": 1})
    assert result.ok and result.json_parse_ok and result.schema_valid
    log = last_log(log_path)
    for key in (
        "request_id", "role", "prompt_version", "model_id", "generation_params", "state_before",
        "rendered_prompt", "rendered_user_input", "raw_response", "json_parse_ok", "schema_valid",
        "error_type", "retry_count", "latency_ms", "prompt_tokens", "completion_tokens",
        "reasoning_tokens", "estimated_cost_usd",
    ):  # fmt: skip
        assert key in log
    assert log["rendered_user_input"] == "input" and log["latency_ms"] >= 0


def test_retry_then_success(fake):
    fake.push(Role.INTERVIEWER, RetryableLLMError("LLM_TIMEOUT", "timeout"))
    fake.push(Role.INTERVIEWER, INTERVIEWER_OK)
    result = call_llm(Role.INTERVIEWER, "v4", "x")
    assert result.ok and result.retry_count == 1 and result.error_type is None


def test_retry_exhausted(fake, settings):
    for _ in range(settings.llm_max_retries + 1):
        fake.push(Role.INTERVIEWER, RetryableLLMError("LLM_UNAVAILABLE", "503"))
    result = call_llm(Role.INTERVIEWER, "v4", "x")
    assert not result.ok and result.error_type == "LLM_UNAVAILABLE"
    assert result.retry_count == settings.llm_max_retries
    assert len(fake.calls) == settings.llm_max_retries + 1  # 무한 재시도 없음


def test_fatal_error_not_retried(fake):
    fake.push(Role.INTERVIEWER, FatalLLMError("LLM_CONFIG_ERROR", "401"))
    result = call_llm(Role.INTERVIEWER, "v4", "x")
    assert result.error_type == "LLM_CONFIG_ERROR" and len(fake.calls) == 1


def test_invalid_json_and_schema(fake):
    fake.push(Role.INTERVIEWER, "not json")
    result = call_llm(Role.INTERVIEWER, "v4", "x")
    assert not result.json_parse_ok and not result.schema_valid
    fake.push(Role.INTERVIEWER, {**INTERVIEWER_OK, "next_stage": "UNKNOWN"})
    result = call_llm(Role.INTERVIEWER, "v4", "x")
    assert result.json_parse_ok and not result.schema_valid
    assert result.error_type == "LLM_INVALID_RESPONSE" and len(fake.calls) == 2  # 재시도 없음


def test_rule_violations(fake):
    too_many = [
        {"category": c.value, "content": "c", "reason": "r"}
        for c in CATEGORIES[: MAX_SUGGESTIONS + 1]
    ]
    fake.push(Role.INTERVIEWER, {**INTERVIEWER_OK, "suggestions": too_many})
    result = call_llm(Role.INTERVIEWER, "v4", "x")
    assert result.schema_valid and not result.ok and result.rule_errors

    checklist = [
        {"category": "SERVICE_OVERVIEW", "score": 1, "met_elements": [], "missing_elements": [],
         "reason": "r"}
    ] * 10  # fmt: skip
    fake.push(Role.EVALUATOR, {"message": "m", "checklist": checklist})
    assert not call_llm(Role.EVALUATOR, "v4", "x").ok

    fake.push(Role.WRITER, {"title": "t", "sections": [{"category": "MVP_SCOPE", "content": "c"}]})
    result = call_llm(Role.WRITER, "v4", "x", confirmed={Category.TARGET_USER})
    assert not result.ok and "확정 항목과 불일치" in result.rule_errors[0]


def _fake_openai_response():
    usage = SimpleNamespace(
        input_tokens=100,
        output_tokens=50,
        output_tokens_details=SimpleNamespace(reasoning_tokens=20),
        input_tokens_details=SimpleNamespace(cached_tokens=0),
    )
    return SimpleNamespace(usage=usage, output_parsed=None, output_text=json.dumps(INTERVIEWER_OK))


def test_openai_provider_uses_env_model_and_effort():
    settings = Settings(
        llm_provider="openai",
        llm_model="model-a",
        llm_reasoning_effort="medium",
        openai_api_key="sk-test",
        llm_price_input_per_1m=1.0,
        llm_price_output_per_1m=5.0,
    )
    provider = OpenAIProvider(settings)
    captured = {}

    def parse(**kwargs):
        captured.update(kwargs)
        return _fake_openai_response()

    provider.client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    model = OUTPUT_MODELS[Role.INTERVIEWER]
    response = provider.generate(Role.INTERVIEWER, "sys", "user", model)
    assert captured["model"] == "model-a"
    assert captured["reasoning"] == {"effort": "medium"}
    assert captured["text_format"] is model and "temperature" not in captured
    assert response.prompt_tokens == 100 and response.reasoning_tokens == 20


def test_provider_switch_and_missing_config():
    with pytest.raises(FatalLLMError):
        OpenAIProvider(Settings(llm_provider="openai", llm_model="", openai_api_key="k"))
    gemini = GeminiProvider(Settings(llm_provider="gemini", llm_model="g", gemini_api_key="k"))
    gemini.settings = Settings(llm_reasoning_effort="minimal")
    assert gemini._thinking_level() == "low"
    gemini.settings = Settings(llm_reasoning_effort="medium")
    assert gemini._thinking_level() == "medium"


def test_cost_estimate_from_env(fake, monkeypatch, settings):
    from app.llm import client as llm_client
    from app.llm.providers import ProviderResponse

    priced = Settings(llm_price_input_per_1m=1.0, llm_price_output_per_1m=5.0)
    monkeypatch.setattr(
        fake,
        "generate",
        lambda *a, **k: ProviderResponse(
            raw_text=json.dumps(INTERVIEWER_OK), prompt_tokens=1000, completion_tokens=200
        ),
    )
    result = llm_client.call_llm(Role.INTERVIEWER, "v4", "x", settings=priced)
    assert result.estimated_cost_usd == round((1000 * 1.0 + 200 * 5.0) / 1_000_000, 6)


def test_issue_categories_normalized_to_three():
    """관련 항목을 4개 이상 적어도 응답 전체를 실패시키지 않고 앞 3개만 남긴다."""
    raw = {
        "message": "m",
        "issues": [
            {
                "type": "CONTRADICTION",
                "categories": [
                    "SERVICE_OVERVIEW",
                    "SOLUTION_STRATEGY",
                    "SERVICE_OVERVIEW",
                    "CORE_FEATURES",
                    "MVP_SCOPE",
                    "FEASIBILITY",
                ],
                "description": "d",
                "question": "q",
            }
        ],
    }
    output = CriticOutput.model_validate_json(json.dumps(raw))
    assert [c.value for c in output.issues[0].categories] == [
        "SERVICE_OVERVIEW",
        "SOLUTION_STRATEGY",
        "CORE_FEATURES",
    ]
    assert validate_rules(Role.CRITIC, output) == []
