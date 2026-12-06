"""LLM 호출 공통 진입점: 재시도, 응답 검증, 토큰·비용·응답 시간 측정, JSONL 로그."""

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings
from app.core.constants import Category, Role
from app.llm.prompts import load_prompt
from app.llm.providers import PROVIDERS, FatalLLMError, Provider, RetryableLLMError
from app.llm.schemas import OUTPUT_MODELS, validate_rules

_provider_cache: dict[tuple, Provider] = {}
_log_lock = threading.Lock()


@dataclass
class LLMResult:
    request_id: str
    role: Role
    prompt_version: str
    model_id: str
    provider: str
    output: BaseModel | None
    raw_response: str
    json_parse_ok: bool
    schema_valid: bool
    rule_errors: list[str] = field(default_factory=list)
    error_type: str | None = None
    error_detail: str | None = None
    retry_count: int = 0
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    estimated_cost_usd: float = 0.0
    log_record: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.output is not None and self.schema_valid and not self.rule_errors

    def summary(self) -> dict:
        return {
            "requestId": self.request_id,
            "role": self.role.value,
            "promptVersion": self.prompt_version,
            "modelId": self.model_id,
            "jsonParseOk": self.json_parse_ok,
            "schemaValid": self.schema_valid,
            "ruleErrors": self.rule_errors,
            "errorType": self.error_type,
            "retryCount": self.retry_count,
            "latencyMs": self.latency_ms,
            "promptTokens": self.prompt_tokens,
            "completionTokens": self.completion_tokens,
            "reasoningTokens": self.reasoning_tokens,
            "estimatedCostUsd": self.estimated_cost_usd,
        }


def generation_params(settings: Settings) -> dict:
    return {
        "provider": settings.llm_provider,
        "temperature": settings.llm_temperature,
        "reasoning_effort": settings.llm_reasoning_effort,
        "structured_outputs": True,
    }


def get_provider(settings: Settings) -> Provider:
    key = (settings.llm_provider, settings.llm_model, id(settings))
    if key not in _provider_cache:
        cls = PROVIDERS.get(settings.llm_provider)
        if cls is None:
            raise FatalLLMError(
                "LLM_CONFIG_ERROR", f"알 수 없는 LLM_PROVIDER: {settings.llm_provider}"
            )
        _provider_cache[key] = cls(settings)
    return _provider_cache[key]


def estimate_cost(settings: Settings, prompt_tokens: int, completion_tokens: int) -> float:
    cost = (
        prompt_tokens * settings.llm_price_input_per_1m
        + completion_tokens * settings.llm_price_output_per_1m
    ) / 1_000_000
    return round(cost, 6)


def write_log(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str)
    with _log_lock, path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def call_llm(
    role: Role,
    prompt_version: str,
    user_input: str,
    *,
    context: dict | None = None,
    confirmed: set[Category] | None = None,
    state_before: dict | None = None,
    log_extra: dict | None = None,
    settings: Settings | None = None,
    log_path: Path | None = None,
    defer_log: bool = False,
    sleep=None,
) -> LLMResult:
    settings = settings or get_settings()
    sleep = sleep or time.sleep
    request_id = str(uuid.uuid4())
    system_prompt = load_prompt(prompt_version, role)
    output_model = OUTPUT_MODELS[role]

    result = LLMResult(
        request_id=request_id,
        role=role,
        prompt_version=prompt_version,
        model_id=settings.llm_model or settings.llm_provider,
        provider=settings.llm_provider,
        output=None,
        raw_response="",
        json_parse_ok=False,
        schema_valid=False,
    )

    try:
        provider = get_provider(settings)
        result.model_id = provider.model_id
        response = None
        for attempt in range(settings.llm_max_retries + 1):
            result.retry_count = attempt
            started = time.perf_counter()
            try:
                response = provider.generate(role, system_prompt, user_input, output_model, context)
                result.latency_ms = round((time.perf_counter() - started) * 1000, 2)
                break
            except RetryableLLMError as exc:
                result.latency_ms = round((time.perf_counter() - started) * 1000, 2)
                result.error_type, result.error_detail = exc.error_type, str(exc)
                if attempt < settings.llm_max_retries:
                    sleep(0.5 * (3**attempt))
        if response is not None:
            result.error_type = result.error_detail = None
            _validate(result, response, output_model, role, confirmed, settings)
    except FatalLLMError as exc:
        result.error_type, result.error_detail = exc.error_type, str(exc)

    result.log_record = {
        "request_id": request_id,
        "created_at": datetime.now(UTC).isoformat(),
        "role": role.value,
        "prompt_version": prompt_version,
        "model_id": result.model_id,
        "provider": result.provider,
        "generation_params": generation_params(settings),
        "state_before": state_before,
        "rendered_prompt": system_prompt,
        "rendered_user_input": user_input,
        "raw_response": result.raw_response,
        "json_parse_ok": result.json_parse_ok,
        "schema_valid": result.schema_valid,
        "rule_errors": result.rule_errors,
        "error_type": result.error_type,
        "error_detail": result.error_detail,
        "retry_count": result.retry_count,
        "latency_ms": result.latency_ms,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "reasoning_tokens": result.reasoning_tokens,
        "cached_tokens": result.cached_tokens,
        "estimated_cost_usd": result.estimated_cost_usd,
        **(log_extra or {}),
    }
    if not defer_log:
        write_log(log_path or settings.llm_log_path, result.log_record)
    return result


def _validate(result, response, output_model, role, confirmed, settings) -> None:
    result.raw_response = response.raw_text
    result.prompt_tokens = response.prompt_tokens
    result.completion_tokens = response.completion_tokens
    result.reasoning_tokens = response.reasoning_tokens
    result.cached_tokens = response.cached_tokens
    result.estimated_cost_usd = estimate_cost(
        settings, response.prompt_tokens, response.completion_tokens
    )
    try:
        output = response.parsed or output_model.model_validate_json(response.raw_text)
        result.json_parse_ok = result.schema_valid = True
    except ValidationError as exc:
        result.json_parse_ok = not any(e.get("type") == "json_invalid" for e in exc.errors())
        result.error_type = "LLM_INVALID_RESPONSE"
        result.error_detail = str(exc)[:2000]
        return
    result.output = output
    result.rule_errors = validate_rules(role, output, confirmed)
    if result.rule_errors:
        result.error_type = "LLM_INVALID_RESPONSE"
        result.error_detail = "; ".join(result.rule_errors)
