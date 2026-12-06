from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.core.constants import PROMPT_VERSIONS, SINGLE_VERSIONS, Role

ROLE_FILES = {
    Role.PLANNER: "planner.md",
    Role.INTERVIEWER: "interviewer.md",
    Role.CRITIC: "critic.md",
    Role.EVALUATOR: "evaluator.md",
    Role.WRITER: "writer.md",
}


def prompt_path(version: str, role: Role) -> Path:
    if version not in PROMPT_VERSIONS:
        raise ValueError(f"지원하지 않는 프롬프트 버전: {version}")
    base = get_settings().prompts_dir
    if role == Role.SINGLE:
        if version not in SINGLE_VERSIONS:
            raise ValueError(f"{version}은 single 프롬프트가 없음")
        return base / version / "single.md"
    # V1~V3 최종 기획서와 완료 검증도 V4 역할 프롬프트를 공통 사용
    return base / "v4" / ROLE_FILES[role]


@lru_cache
def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_prompt(version: str, role: Role) -> str:
    return _read(prompt_path(version, role))
