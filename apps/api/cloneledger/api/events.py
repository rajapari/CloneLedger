"""Corrections that apply to any event."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from cloneledger.api.common import Body
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.auth.policy import Permission
from cloneledger.auth.service import Principal
from cloneledger.db.models import ProductionEvent
from cloneledger.domain.enums import EventSource
from cloneledger.events.schemas import EventVoided, Text
from cloneledger.events.store import NewEvent, append_event

router = APIRouter(prefix="/events", tags=["events"])


class VoidBody(Body):
    event_id: UUID
    reason: Text


@router.post("/{target_id}/void", status_code=status.HTTP_204_NO_CONTENT)
def void_event(
    target_id: UUID,
    body: VoidBody,
    session: TenantSessionDep,
    principal: Annotated[Principal, Depends(requires(Permission.CORRECT_EVENTS))],
) -> None:
    """Withdraw an event that should not have been recorded. It stays in the log."""
    if session.get(ProductionEvent, (principal.org_id, target_id)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    append_event(
        session,
        principal.org_id,
        NewEvent(
            id=body.event_id,
            payload=EventVoided(reason=body.reason),
            occurred_at=datetime.now(UTC),
            source=EventSource.WEB,
            recorded_by=principal.user_id,
            supersedes_event_id=target_id,
        ),
    )
