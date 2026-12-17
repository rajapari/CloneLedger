from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from cloneledger.api.deps import EngineDep
from cloneledger.db.session import role_bypasses_rls

router = APIRouter(prefix="/health", tags=["health"])


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@router.get("")
def live() -> Health:
    """The process is up."""
    return Health()


@router.get("/ready")
def ready(engine: EngineDep) -> Health:
    """The database answers, and row-level security applies to our connection."""
    try:
        with Session(engine) as session:
            bypasses_rls = role_bypasses_rls(session)
    except SQLAlchemyError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="database_unavailable"
        ) from None
    if bypasses_rls:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="database_role_bypasses_rls"
        )
    return Health()
