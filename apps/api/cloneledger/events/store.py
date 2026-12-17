"""Appending to the event log and reading it back."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from cloneledger.db.models import EventChainHead, ProductionEvent
from cloneledger.domain.enums import EventSource
from cloneledger.events.hashing import GENESIS_HASH, chain_hash
from cloneledger.events.projections import AppliedEvent, apply_event, clear_projections
from cloneledger.events.schemas import EventVoided, Payload, parse_payload
from cloneledger.ids import uuid7

_BATCH_SIZE = 1_000


class EventConflictError(ValueError):
    """The event cannot be appended as given."""


@dataclass(frozen=True, slots=True)
class NewEvent:
    payload: Payload
    occurred_at: datetime
    source: EventSource
    id: UUID = field(default_factory=uuid7)
    recorded_by: UUID | None = None
    acting_worker_id: UUID | None = None
    device_id: UUID | None = None
    supersedes_event_id: UUID | None = None


def append_event(
    session: Session, org_id: UUID, event: NewEvent, *, recorded_at: datetime | None = None
) -> UUID:
    """Append one event and update the projections in the same transaction.

    Appending the same event again does nothing, so a phone may safely resend it.
    """
    event_type = event.payload.event_type
    head = _lock_chain(session, org_id)

    known = session.execute(
        select(
            ProductionEvent.type, ProductionEvent.payload, ProductionEvent.supersedes_event_id
        ).where(ProductionEvent.org_id == org_id, ProductionEvent.id == event.id)
    ).one_or_none()
    payload = event.payload.to_json()
    if known is not None:
        if tuple(known) == (event_type, payload, event.supersedes_event_id):
            return event.id
        raise EventConflictError(f"event {event.id} already exists with other content")
    _check_supersedes(session, org_id, event)

    body: dict[str, Any] = {
        "org_id": org_id,
        "id": event.id,
        "seq": head.seq + 1,
        "type": event_type,
        "payload": payload,
        "occurred_at": event.occurred_at,
        "recorded_at": recorded_at or datetime.now(UTC),
        "recorded_by": event.recorded_by,
        "acting_worker_id": event.acting_worker_id,
        "device_id": event.device_id,
        "source": event.source.value,
        "supersedes_event_id": event.supersedes_event_id,
    }
    event_hash = chain_hash(head.hash, body)
    session.execute(insert(ProductionEvent).values(**body, prev_hash=head.hash, hash=event_hash))
    session.execute(
        update(EventChainHead)
        .where(EventChainHead.org_id == org_id)
        .values(seq=body["seq"], hash=event_hash)
    )

    if event.supersedes_event_id is None:
        apply_event(
            session,
            AppliedEvent(
                org_id=org_id,
                event_id=event.id,
                payload=event.payload,
                occurred_at=event.occurred_at,
                recorded_at=body["recorded_at"],
            ),
        )
    else:
        # A correction changes history in the middle, so later events must be replayed.
        rebuild_projections(session, org_id)
    return event.id


def rebuild_projections(session: Session, org_id: UUID) -> int:
    """Regenerate all projection tables of an organization. Returns the events applied."""
    _lock_chain(session, org_id)
    clear_projections(session, org_id)
    applied = 0
    for event in effective_events(session, org_id):
        apply_event(session, event)
        applied += 1
    return applied


def effective_events(session: Session, org_id: UUID) -> Iterator[AppliedEvent]:
    """The history with corrections folded in.

    A superseding event takes the place of the original in the sequence. A voided event
    disappears.
    """
    corrections = {
        row.supersedes_event_id: row
        for row in session.execute(
            select(ProductionEvent.__table__).where(
                ProductionEvent.org_id == org_id,
                ProductionEvent.supersedes_event_id.is_not(None),
            )
        )
    }
    for original in _read_events(session, org_id):
        if original.supersedes_event_id is not None:
            continue
        row = original
        while (correction := corrections.get(row.id)) is not None:
            row = correction
        if row.type == EventVoided.event_type:
            continue
        yield AppliedEvent(
            org_id=org_id,
            event_id=row.id,
            payload=parse_payload(row.type, row.payload),
            occurred_at=row.occurred_at,
            recorded_at=row.recorded_at,
        )


@dataclass(frozen=True, slots=True)
class ChainReport:
    events_checked: int
    problem: str | None = None
    first_bad_seq: int | None = None

    @property
    def is_valid(self) -> bool:
        return self.problem is None


def verify_chain(session: Session, org_id: UUID) -> ChainReport:
    """Recompute every hash, and check that nothing is missing from the middle or the end."""
    # Read the head first, so that events appended meanwhile are simply not looked at.
    head = session.execute(
        select(EventChainHead.seq, EventChainHead.hash).where(EventChainHead.org_id == org_id)
    ).one_or_none()
    head_seq, head_hash = (head.seq, head.hash) if head else (0, GENESIS_HASH)

    prev_hash = GENESIS_HASH
    checked = 0
    for row in _read_events(session, org_id, up_to=head_seq):
        if row.seq != checked + 1:
            return ChainReport(checked, "an event is missing", checked + 1)
        body = {
            key: value for key, value in row._mapping.items() if key not in ("hash", "prev_hash")
        }
        if row.prev_hash != prev_hash or row.hash != chain_hash(prev_hash, body):
            return ChainReport(checked, "the hash does not match the event", row.seq)
        prev_hash = row.hash
        checked += 1
    if checked != head_seq or prev_hash != head_hash:
        return ChainReport(checked, "the end of the log is missing", checked + 1)
    return ChainReport(checked)


def _lock_chain(session: Session, org_id: UUID) -> Any:
    session.execute(
        insert(EventChainHead)
        .values(org_id=org_id, seq=0, hash=GENESIS_HASH)
        .on_conflict_do_nothing()
    )
    return session.execute(
        select(EventChainHead.seq, EventChainHead.hash)
        .where(EventChainHead.org_id == org_id)
        .with_for_update()
    ).one()


def _check_supersedes(session: Session, org_id: UUID, event: NewEvent) -> None:
    target_id = event.supersedes_event_id
    if target_id is None:
        if isinstance(event.payload, EventVoided):
            raise EventConflictError("a void must name the event it withdraws")
        return
    target = session.execute(
        select(ProductionEvent.type).where(
            ProductionEvent.org_id == org_id, ProductionEvent.id == target_id
        )
    ).one_or_none()
    if target is None:
        raise EventConflictError(f"event {target_id} does not exist")
    if target.type == EventVoided.event_type:
        raise EventConflictError("a voided event cannot be corrected; record it again")
    if event.payload.event_type not in (target.type, EventVoided.event_type):
        raise EventConflictError(f"a {target.type} event needs a correction of the same type")
    newer = session.execute(
        select(ProductionEvent.id).where(
            ProductionEvent.org_id == org_id, ProductionEvent.supersedes_event_id == target_id
        )
    ).scalar_one_or_none()
    if newer is not None:
        raise EventConflictError(f"event {target_id} was already corrected by {newer}")


def _read_events(session: Session, org_id: UUID, *, up_to: int | None = None) -> Iterator[Any]:
    last_seq = 0
    while True:
        query = (
            select(ProductionEvent.__table__)
            .where(ProductionEvent.org_id == org_id, ProductionEvent.seq > last_seq)
            .order_by(ProductionEvent.seq)
            .limit(_BATCH_SIZE)
        )
        if up_to is not None:
            query = query.where(ProductionEvent.seq <= up_to)
        rows = session.execute(query).all()
        yield from rows
        if len(rows) < _BATCH_SIZE:
            return
        last_seq = rows[-1].seq
