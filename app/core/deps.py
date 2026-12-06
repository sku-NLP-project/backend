import hashlib
import secrets

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.models import AnonSession
from app.db.session import get_db
from app.services.planning import Ctx


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session) -> str:
    token = secrets.token_urlsafe(32)
    db.add(AnonSession(token_hash=hash_token(token)))
    db.commit()
    return token


def find_session(db: Session, token: str | None) -> AnonSession | None:
    if not token:
        return None
    return db.scalars(
        select(AnonSession).where(AnonSession.token_hash == hash_token(token))
    ).first()


def optional_session(
    x_session_token: str | None = Header(default=None), db: Session = Depends(get_db)
) -> AnonSession | None:
    return find_session(db, x_session_token)


def require_session(session: AnonSession | None = Depends(optional_session)) -> AnonSession:
    if session is None:
        raise AppError(401, "SESSION_REQUIRED", "세션이 없거나 만료되었습니다. 새로 시작해 주세요.")
    return session


def get_ctx(db: Session = Depends(get_db)) -> Ctx:
    return Ctx(db=db, settings=get_settings())


def debug_enabled(x_debug: str | None = Header(default=None)) -> bool:
    # 디버그 정보는 로컬·개발 환경에서만 응답에 포함
    return get_settings().is_dev and (x_debug or "").lower() in ("1", "true")
