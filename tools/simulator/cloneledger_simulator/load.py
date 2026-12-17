"""Loading a simulated lab into a database, through the same path as real events."""

from uuid import UUID

from cloneledger.db.models import Worker
from cloneledger.events.store import append_event
from cloneledger.ids import new_label_code
from sqlalchemy.orm import Session

from cloneledger_simulator.lab import SimulatedLab


def load_lab(session: Session, org_id: UUID, lab: SimulatedLab) -> int:
    for number, worker_id in enumerate(lab.worker_ids, start=1):
        session.add(
            Worker(
                org_id=org_id, id=worker_id, name=f"Worker {number}", badge_code=new_label_code()
            )
        )
    session.flush()
    deliveries = lab.deliveries()
    for received_at, event in deliveries:
        append_event(session, org_id, event, recorded_at=received_at)
    return len(deliveries)
