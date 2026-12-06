import os
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="ideon-test-"))
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite:///{_tmp / 'test.db'}",
        "LLM_PROVIDER": "mock",
        "LLM_MODEL": "",
        "LLM_LOG_PATH": str(_tmp / "llm_calls.jsonl"),
        "PROMPT_VERSION": "v4",
    }
)

import json  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import Base, engine  # noqa: E402
from app.llm import client as llm_client  # noqa: E402
from app.llm.providers import MockProvider, ProviderResponse  # noqa: E402
from app.main import app  # noqa: E402


class FakeProvider(MockProvider):
    """역할별로 준비한 응답을 순서대로 반환. 없으면 MockProvider 동작."""

    name = "fake"

    def __init__(self):
        self.queue: dict[str, list] = {}
        self.calls: list[tuple[str, str]] = []

    def push(self, role, response):
        self.queue.setdefault(role.value, []).append(response)

    def generate(self, role, system_prompt, user_input, output_model, context=None):
        self.calls.append((role.value, user_input))
        queued = self.queue.get(role.value)
        if queued:
            item = queued.pop(0)
            if isinstance(item, Exception):
                raise item
            if isinstance(item, dict):
                return ProviderResponse(raw_text=json.dumps(item, ensure_ascii=False))
            return ProviderResponse(raw_text=item)
        return super().generate(role, system_prompt, user_input, output_model, context)


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def fake(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr(llm_client, "get_provider", lambda settings: provider)
    monkeypatch.setattr(llm_client.time, "sleep", lambda _: None)
    return provider


@pytest.fixture
def settings():
    return get_settings()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth(client):
    token = client.post("/api/v1/sessions").json()["sessionToken"]
    return {"X-Session-Token": token}


@pytest.fixture
def log_path():
    return Path(os.environ["LLM_LOG_PATH"])
