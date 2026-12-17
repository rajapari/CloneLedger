"""Short builders for events, with sensible defaults."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from cloneledger.domain.enums import EventSource, LotOrigin, Stage
from cloneledger.events import schemas as ev
from cloneledger.events.store import NewEvent, append_event
from cloneledger.ids import new_label_code, uuid7
from sqlalchemy.orm import Session

T0 = datetime(2026, 3, 2, 4, 30, tzinfo=UTC)
GENOTYPE = uuid7()
WORKER = uuid7()
HOOD = uuid7()
MEDIA = uuid7()


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def event(payload: ev.Payload, hours: float = 0, **kwargs: Any) -> NewEvent:
    return NewEvent(payload=payload, occurred_at=at(hours), source=EventSource.APP, **kwargs)


def record(session: Session, payload: ev.Payload, hours: float = 0, **kwargs: Any) -> UUID:
    return append_event(session, session.info["org_id"], event(payload, hours, **kwargs))


def lot(units: int = 40, **kwargs: Any) -> ev.LotRegistered:
    values: dict[str, Any] = {
        "lot_id": uuid7(),
        "code": new_label_code(),
        "origin": LotOrigin.OPENING_STOCK,
        "genotype_id": GENOTYPE,
        "stage": Stage.MULTIPLICATION,
        "generation": 2,
        "units": units,
        "vessel_count": 10,
    }
    return ev.LotRegistered(**(values | kwargs))


def output(
    parents: Sequence[UUID], units: int = 40, generation: int = 3, **kwargs: Any
) -> ev.SessionOutputLine:
    values: dict[str, Any] = {
        "lot_id": uuid7(),
        "code": new_label_code(),
        "genotype_id": GENOTYPE,
        "stage": Stage.MULTIPLICATION,
        "generation": generation,
        "media_batch_id": MEDIA,
        "units": units,
        "vessel_count": 10,
        "parent_lot_ids": tuple(parents),
    }
    return ev.SessionOutputLine(**(values | kwargs))


def close(
    inputs: dict[UUID, int],
    outputs: Sequence[ev.SessionOutputLine] = (),
    *,
    generation: int = 2,
    **kwargs: Any,
) -> ev.TransferSessionClosed:
    values: dict[str, Any] = {
        "session_id": uuid7(),
        "worker_id": WORKER,
        "hood_id": HOOD,
        "started_at": T0,
        "inputs": tuple(
            ev.SessionInputLine(
                lot_id=lot_id,
                genotype_id=GENOTYPE,
                generation=generation,
                units_consumed=units,
            )
            for lot_id, units in inputs.items()
        ),
        "outputs": tuple(outputs),
    }
    return ev.TransferSessionClosed(**(values | kwargs))
