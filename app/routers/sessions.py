from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import issue_token
from app.db.session import get_db
from app.schemas.api import SessionOut

router = APIRouter(tags=["sessions"])


@router.post("/sessions", response_model=SessionOut, status_code=201)
def create_session(db: Session = Depends(get_db)):
    return SessionOut(session_token=issue_token(db))
