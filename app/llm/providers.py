"""LLM provider 호출부. provider별 SDK 차이는 이 파일 안에서만 처리한다."""

import json
from dataclasses import dataclass

from pydantic import BaseModel

from app.core.config import Settings
from app.core.constants import CATEGORIES, Category, ItemStatus, Role


@dataclass
class ProviderResponse:
    raw_text: str
    parsed: BaseModel | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0


class RetryableLLMError(Exception):
    def __init__(self, error_type: str, detail: str):
        super().__init__(detail)
        self.error_type = error_type


class FatalLLMError(Exception):
    def __init__(self, error_type: str, detail: str):
        super().__init__(detail)
        self.error_type = error_type


class Provider:
    name: str

    def generate(
        self,
        role: Role,
        system_prompt: str,
        user_input: str,
        output_model: type[BaseModel],
        context: dict | None = None,
    ) -> ProviderResponse:
        raise NotImplementedError

    @property
    def model_id(self) -> str:
        raise NotImplementedError


class OpenAIProvider(Provider):
    name = "openai"

    def __init__(self, settings: Settings):
        if not settings.openai_api_key or not settings.llm_model:
            raise FatalLLMError("LLM_CONFIG_ERROR", "OPENAI_API_KEY 또는 LLM_MODEL 미설정")
        from openai import OpenAI

        self.settings = settings
        self.client = OpenAI(
            api_key=settings.openai_api_key, timeout=settings.llm_timeout_seconds, max_retries=0
        )

    @property
    def model_id(self) -> str:
        return self.settings.llm_model

    def generate(self, role, system_prompt, user_input, output_model, context=None):
        import openai

        kwargs: dict = {
            "model": self.settings.llm_model,
            "instructions": system_prompt,
            "input": [{"role": "user", "content": user_input}],
            "text_format": output_model,
        }
        if self.settings.llm_reasoning_effort:
            kwargs["reasoning"] = {"effort": self.settings.llm_reasoning_effort}
        if self.settings.llm_temperature is not None:
            kwargs["temperature"] = self.settings.llm_temperature
        try:
            response = self.client.responses.parse(**kwargs)
        except openai.APITimeoutError as exc:
            raise RetryableLLMError("LLM_TIMEOUT", str(exc)) from exc
        except (
            openai.APIConnectionError,
            openai.RateLimitError,
            openai.InternalServerError,
        ) as exc:
            raise RetryableLLMError("LLM_UNAVAILABLE", f"{type(exc).__name__}: {exc}") from exc
        except openai.APIStatusError as exc:
            raise FatalLLMError("LLM_CONFIG_ERROR", f"{type(exc).__name__}: {exc}") from exc

        usage = getattr(response, "usage", None)
        out_details = getattr(usage, "output_tokens_details", None)
        in_details = getattr(usage, "input_tokens_details", None)
        parsed = getattr(response, "output_parsed", None)
        raw = getattr(response, "output_text", "") or ""
        if not raw and parsed is not None:
            raw = parsed.model_dump_json()
        return ProviderResponse(
            raw_text=raw,
            parsed=parsed,
            prompt_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            reasoning_tokens=int(getattr(out_details, "reasoning_tokens", 0) or 0),
            cached_tokens=int(getattr(in_details, "cached_tokens", 0) or 0),
        )


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, settings: Settings):
        if not settings.gemini_api_key or not settings.llm_model:
            raise FatalLLMError("LLM_CONFIG_ERROR", "GEMINI_API_KEY 또는 LLM_MODEL 미설정")
        from google import genai

        self.settings = settings
        self.client = genai.Client(api_key=settings.gemini_api_key)

    @property
    def model_id(self) -> str:
        return self.settings.llm_model

    def _thinking_level(self) -> str:
        # Gemini thinking_level은 none·minimal 미지원 → low로 대체 (evaluation 실행기와 동일)
        effort = self.settings.llm_reasoning_effort or "low"
        return "low" if effort in ("none", "minimal") else effort

    def generate(self, role, system_prompt, user_input, output_model, context=None):
        import httpx
        from google.genai import errors

        generation_config: dict = {"thinking_level": self._thinking_level()}
        if self.settings.llm_temperature is not None:
            generation_config["temperature"] = self.settings.llm_temperature
        try:
            interaction = self.client.interactions.create(
                model=self.settings.llm_model,
                system_instruction=system_prompt,
                input=user_input,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": output_model.model_json_schema(),
                },
                generation_config=generation_config,
                store=False,
                timeout=self.settings.llm_timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise RetryableLLMError("LLM_TIMEOUT", str(exc)) from exc
        except httpx.TransportError as exc:
            raise RetryableLLMError("LLM_UNAVAILABLE", str(exc)) from exc
        except errors.APIError as exc:
            code = getattr(exc, "code", 0) or 0
            if code == 429 or code >= 500:
                raise RetryableLLMError("LLM_UNAVAILABLE", f"{code}: {exc}") from exc
            raise FatalLLMError("LLM_CONFIG_ERROR", f"{code}: {exc}") from exc

        usage = getattr(interaction, "usage", None)
        reasoning = int(getattr(usage, "total_thought_tokens", 0) or 0)
        return ProviderResponse(
            raw_text=getattr(interaction, "output_text", None) or "",
            prompt_tokens=int(getattr(usage, "total_input_tokens", 0) or 0),
            # total_output_tokens는 thinking 토큰 제외 → 과금 기준에 맞춰 합산
            completion_tokens=int(getattr(usage, "total_output_tokens", 0) or 0) + reasoning,
            reasoning_tokens=reasoning,
            cached_tokens=int(getattr(usage, "total_cached_tokens", 0) or 0),
        )


class MockProvider(Provider):
    """실제 API 호출 없이 스키마를 통과하는 결정적 응답 생성. 로컬 개발·FE 연동·테스트용."""

    name = "mock"

    def __init__(self, settings: Settings | None = None):
        pass

    @property
    def model_id(self) -> str:
        return "mock"

    def generate(self, role, system_prompt, user_input, output_model, context=None):
        ctx = context or {}
        state = ctx.get("state") or {}
        message = (ctx.get("user_message") or "").strip()
        status = {c: state.get(c.value, {}).get("status", ItemStatus.EMPTY) for c in CATEGORIES}
        pending = [c for c in CATEGORIES if status[c] != ItemStatus.CONFIRMED]
        # 빈 항목부터 채우고, 빈 항목이 없으면 미확정 항목 보완
        order = [c for c in pending if status[c] == ItemStatus.EMPTY] + [
            c for c in pending if status[c] == ItemStatus.DRAFT
        ]
        target = order[0] if order else None
        next_stage = (order[1] if len(order) > 1 else target) if target else None
        question = f"[Mock] {next_stage.value if next_stage else '정리'} 관련 내용을 알려주세요."

        if role == Role.PLANNER:
            data = {
                "project_title": message[:15] or "새 프로젝트",
                "message": "[Mock Planner] 아이디어를 정리했어요.",
                "drafts": [{"category": "SERVICE_OVERVIEW", "content": message[:300]}],
                "missing_categories": [c.value for c in CATEGORIES[1:]],
                "next_stage": "PROBLEM_DEFINITION",
                "next_question": "[Mock] 어떤 문제를 해결하려고 하나요?",
            }
        elif role == Role.INTERVIEWER:
            data = {
                "message": "[Mock Interviewer] 답변을 반영했어요.",
                "suggestions": (
                    [{"category": target.value, "content": message, "reason": "[Mock] 답변 반영"}]
                    if target and message
                    else []
                ),
                "next_stage": next_stage.value if next_stage else "DONE",
                "next_question": question,
            }
        elif role == Role.SINGLE:
            data = {
                "project_title": message[:15] or "새 프로젝트",
                "message": "[Mock Single] 답변을 반영했어요.",
                "drafts": (
                    [{"category": target.value, "content": message}] if target and message else []
                ),
                "missing_categories": [c.value for c in order[1:] if status[c] == ItemStatus.EMPTY],
                "issues": [],
                "next_stage": next_stage.value if next_stage else "DONE",
                "next_question": question,
            }
        elif role == Role.CRITIC:
            data = {"message": "[Mock Critic] 검토 결과 큰 문제는 없어요.", "issues": []}
        elif role == Role.EVALUATOR:
            checklist = []
            for c in CATEGORIES:
                content = state.get(c.value, {}).get("content", "")
                score = 1 if len(content) >= 20 else (0.5 if content else 0)
                checklist.append(
                    {
                        "category": c.value,
                        "score": score,
                        "met_elements": [] if score < 1 else ["[Mock]"],
                        "missing_elements": [] if score == 1 else ["[Mock] 내용 부족"],
                        "reason": "[Mock] content 길이 기준",
                    }
                )
            data = {"message": "[Mock Evaluator] 체크리스트 평가 완료", "checklist": checklist}
        elif role == Role.WRITER:
            confirmed: set[Category] = ctx.get("confirmed") or set()
            data = {
                "title": ctx.get("title") or "기획서",
                "sections": [
                    {"category": c.value, "content": state[c.value]["content"]}
                    for c in CATEGORIES
                    if c in confirmed
                ],
            }
        else:
            raise FatalLLMError("LLM_CONFIG_ERROR", f"unknown role {role}")
        return ProviderResponse(raw_text=json.dumps(data, ensure_ascii=False))


PROVIDERS: dict[str, type[Provider]] = {
    "openai": OpenAIProvider,
    "gemini": GeminiProvider,
    "mock": MockProvider,
}
