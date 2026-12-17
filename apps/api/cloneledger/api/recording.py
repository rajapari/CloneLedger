"""How a production fact entered on the web becomes an event."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, status
from pydantic import AwareDatetime, Field
from sqlalchemy.orm import Session

from cloneledger.api.common import Body
from cloneledger.api.deps import requires
from cloneledger.auth.policy import Permission, is_allowed
from cloneledger.auth.service import Principal
from cloneledger.domain.enums import EventSource
from cloneledger.events.schemas import Payload
from cloneledger.events.store import NewEvent, append_event

Recorder = Annotated[Principal, Depends(requires(Permission.RECORD_PRODUCTION))]


class RecordBody(Body):
    """What every recorded fact carries.

    The client creates `event_id` and the ID of the recorded item, both UUIDv7. Sending the
    same request again is then safe.
    """

    event_id: UUID
    id: UUID
    occurred_at: AwareDatetime
    source: Literal[EventSource.WEB, EventSource.PAPER_BACKFILL] = EventSource.WEB
    supersedes_event_id: UUID | None = Field(
        default=None, description="Set to correct an earlier event; needs a supervisor."
    )


def record_fact(
    session: Session,
    principal: Principal,
    body: RecordBody,
    payload: Payload,
    *,
    worker_id: UUID | None = None,
) -> None:
    if body.supersedes_event_id and not is_allowed(principal.role, Permission.CORRECT_EVENTS):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="not_allowed")
    append_event(
        session,
        principal.org_id,
        NewEvent(
            id=body.event_id,
            payload=payload,
            occurred_at=body.occurred_at,
            source=body.source,
            recorded_by=principal.user_id,
            acting_worker_id=worker_id,
            supersedes_event_id=body.supersedes_event_id,
        ),
    )
