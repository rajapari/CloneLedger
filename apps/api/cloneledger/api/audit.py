from fastapi import APIRouter, Depends
from pydantic import BaseModel

from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.auth.policy import Permission
from cloneledger.events.store import verify_chain

router = APIRouter(prefix="/audit", tags=["audit"])


class ChainVerification(BaseModel):
    is_valid: bool
    events_checked: int
    problem: str | None
    first_bad_seq: int | None


@router.get("/chain", dependencies=[Depends(requires(Permission.VERIFY_AUDIT_CHAIN))])
def check_chain(session: TenantSessionDep) -> ChainVerification:
    """Recompute the hash chain over all events of the organization."""
    report = verify_chain(session, session.info["org_id"])
    return ChainVerification(
        is_valid=report.is_valid,
        events_checked=report.events_checked,
        problem=report.problem,
        first_bad_seq=report.first_bad_seq,
    )
