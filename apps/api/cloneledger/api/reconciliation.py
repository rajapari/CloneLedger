"""Tasks for a supervisor: recorded facts that do not fit together."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi import status as http
from sqlalchemy import select

from cloneledger.api.common import Body, View, find_row
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.auth.policy import Permission
from cloneledger.auth.service import Principal
from cloneledger.db.models import ProductionEvent, ReconciliationTaskRow
from cloneledger.domain.enums import EventSource, ReconciliationKind, ReconciliationStatus
from cloneledger.events.schemas import ReconciliationResolved, Text
from cloneledger.events.store import NewEvent, append_event

router = APIRouter(prefix="/reconciliation-tasks", tags=["reconciliation"])

Supervisor = Annotated[Principal, Depends(requires(Permission.RESOLVE_RECONCILIATION))]


class TaskView(View):
    kind: ReconciliationKind
    status: ReconciliationStatus
    lot_id: UUID | None
    event_id: UUID
    conflicting_event_id: UUID | None
    message: str
    """A technical note in English. Apps show a translated text for `kind`."""
    opened_at: datetime
    closed_at: datetime | None
    resolution_note: str | None


class ResolveBody(Body):
    event_id: UUID
    note: Text


@router.get("")
def list_tasks(
    session: TenantSessionDep,
    _: Supervisor,
    status: ReconciliationStatus = ReconciliationStatus.OPEN,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[TaskView]:
    """Oldest first."""
    rows = session.execute(
        select(ReconciliationTaskRow)
        .where(ReconciliationTaskRow.status == status.value)
        .order_by(ReconciliationTaskRow.opened_at, ReconciliationTaskRow.id)
        .limit(limit)
    ).scalars()
    return [TaskView.model_validate(row) for row in rows]


@router.post("/{task_id}/resolve")
def resolve_task(
    task_id: UUID, body: ResolveBody, session: TenantSessionDep, principal: Supervisor
) -> TaskView:
    """Close a task with a note. To change the facts, correct or void the event instead."""
    task = find_row(session, ReconciliationTaskRow, task_id)
    is_resend = session.get(ProductionEvent, (principal.org_id, body.event_id)) is not None
    if task.status != ReconciliationStatus.OPEN and not is_resend:
        raise HTTPException(http.HTTP_409_CONFLICT, detail="task_not_open")
    append_event(
        session,
        principal.org_id,
        NewEvent(
            id=body.event_id,
            payload=ReconciliationResolved(task_id=task_id, note=body.note),
            occurred_at=datetime.now(UTC),
            source=EventSource.WEB,
            recorded_by=principal.user_id,
        ),
    )
    session.refresh(task)
    return TaskView.model_validate(task)
