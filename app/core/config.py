from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "IDEON API"
    app_env: str = "local"
    cors_origins: list[str] = ["http://localhost:5173"]

    database_url: str = f"sqlite:///{BASE_DIR / 'ideon.db'}"

    # LLM: 모델명·추론 수준은 코드에 고정하지 않고 환경변수로만 지정
    llm_provider: str = "mock"  # mock | openai | gemini
    llm_model: str = ""
    llm_reasoning_effort: str | None = "low"
    llm_temperature: float | None = None
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_price_input_per_1m: float = 0.0
    llm_price_output_per_1m: float = 0.0
    openai_api_key: str = ""
    gemini_api_key: str = ""

    prompt_version: str = "v4"
    prompts_dir: Path = BASE_DIR / "app" / "prompts"
    llm_log_path: Path = BASE_DIR / "logs" / "llm_calls.jsonl"

    # 완료 판정: Evaluator 항목 점수가 모두 이 값 이상이어야 완료
    completion_min_score: float = 1.0
    ai_lock_seconds: int = 180

    @field_validator("llm_reasoning_effort", "llm_temperature", mode="before")
    @classmethod
    def empty_to_none(cls, value):
        return None if value == "" else value

    @property
    def is_dev(self) -> bool:
        return self.app_env in ("local", "dev", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
