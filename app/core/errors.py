from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.extra = extra


# LLM 오류 코드 → (HTTP 상태, 안내 문구, 재시도 가능 여부)
LLM_ERRORS: dict[str, tuple[int, str, bool]] = {
    "LLM_TIMEOUT": (504, "AI 응답 시간이 초과되었습니다. 다시 시도해 주세요.", True),
    "LLM_UNAVAILABLE": (502, "AI 서비스 호출에 실패했습니다. 잠시 후 다시 시도해 주세요.", True),
    "LLM_INVALID_RESPONSE": (
        502,
        "AI 응답 형식이 올바르지 않아 반영하지 않았습니다. 다시 시도해 주세요.",
        True,
    ),
    "LLM_CONFIG_ERROR": (500, "AI 서비스 설정 오류입니다. 관리자에게 문의해 주세요.", False),
}


def llm_error(error_type: str | None, request_id: str | None = None) -> AppError:
    status, message, retryable = LLM_ERRORS.get(error_type or "", LLM_ERRORS["LLM_UNAVAILABLE"])
    return AppError(
        status, error_type or "LLM_UNAVAILABLE", message, retryable, requestId=request_id
    )


def _body(code: str, message: str, retryable: bool, **extra) -> dict:
    return {"error": {"code": code, "message": message, "retryable": retryable, **extra}}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(
            status_code=exc.status, content=_body(exc.code, exc.message, exc.retryable, **exc.extra)
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        details = [
            {"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_body("VALIDATION_ERROR", "입력값을 확인해 주세요.", False, details=details),
        )
