"""Facts that do not fit, or arrive in an odd order, are kept and flagged (R9)."""

from collections import Counter
from typing import Any
from uuid import UUID

from cloneledger.db.lineage import ancestors, descendants
from cloneledger.db.models import (
    LotCountsRow,
    LotEdgeRow,
    LotRow,
    ReconciliationTaskRow,
    SessionInputRow,
    SessionMultiplicationRow,
    TransferSessionRow,
)
from cloneledger.domain.enums import DiscardReason
from cloneledger.events import schemas as ev
from cloneledger.ids import uuid7
from factories import GENOTYPE, HOOD, WORKER, at, close, lot, output, record
from sqlalchemy import select
from sqlalchemy.orm import Session


def get_lot(session: Session, lot_id: UUID) -> Any:
    return session.execute(
        select(LotRow.__table__, LotCountsRow.units_current, LotCountsRow.units_shortfall)
        .join(LotCountsRow, LotCountsRow.lot_id == LotRow.id)
        .where(LotRow.id == lot_id)
    ).one()


def tasks(session: Session, status: str = "open") -> Counter[str]:
    return Counter(
        session.execute(
            select(ReconciliationTaskRow.kind).where(ReconciliationTaskRow.status == status)
        ).scalars()
    )


def test_session_creates_lineage_and_moves_units(session: Session) -> None:
    first, second = lot(units=40), lot(units=20, generation=4)
    record(session, first)
    record(session, second)
    child = output([first.lot_id, second.lot_id], units=150, generation=5)
    closing = close({first.lot_id: 40, second.lot_id: 10}, [child])
    mixed = closing.inputs[1].model_copy(update={"generation": 4})
    record(session, closing.model_copy(update={"inputs": (closing.inputs[0], mixed)}), 2)

    assert tasks(session) == {}
    assert get_lot(session, first.lot_id).status == "depleted"
    assert get_lot(session, second.lot_id).units_current == 10
    created = get_lot(session, child.lot_id)
    assert (created.generation, created.units_current, created.origin) == (5, 150, "transfer")
    assert created.created_session_id == closing.session_id
    org_id = session.info["org_id"]
    assert ancestors(session, org_id, [child.lot_id]) == {first.lot_id, second.lot_id}
    assert descendants(session, org_id, [first.lot_id]) == {child.lot_id}
    assert session.execute(select(SessionMultiplicationRow.rate)).scalar_one() == 3


def test_two_devices_overdraw_a_lot(session: Session) -> None:
    """Section 9.3: accept both facts, show both events to a supervisor."""
    shared = lot(units=40)
    record(session, shared)
    first = record(session, close({shared.lot_id: 30}), 1)
    second = record(session, close({shared.lot_id: 30}), 2)

    state = get_lot(session, shared.lot_id)
    assert (state.units_current, state.units_shortfall) == (0, 20)
    task = session.execute(select(ReconciliationTaskRow.__table__)).one()
    assert (task.kind, task.lot_id) == ("count_shortfall", shared.lot_id)
    assert (task.event_id, task.conflicting_event_id) == (second, first)


def test_session_synced_before_its_input_lot(session: Session) -> None:
    late = lot(units=40)
    child = output([late.lot_id])
    record(session, close({late.lot_id: 40}, [child]), 5)
    record(session, ev.LotMoved(lot_id=late.lot_id, to_location_id=(shelf := uuid7())), 2)
    assert tasks(session) == {"unknown_lot": 2}

    record(session, late)
    assert tasks(session) == {}
    assert tasks(session, "cleared") == {"unknown_lot": 2}
    state = get_lot(session, late.lot_id)
    assert (state.units_current, state.units_shortfall, state.status) == (0, 0, "depleted")
    assert state.location_id == shelf
    assert ancestors(session, session.info["org_id"], [child.lot_id]) == {late.lot_id}


def test_late_lot_that_contradicts_its_children(session: Session) -> None:
    late = lot(units=10, generation=9)
    record(session, close({late.lot_id: 30}, [output([late.lot_id])]), 5)
    record(session, late)
    assert tasks(session) == {"lineage_mismatch": 1, "count_shortfall": 1}


def test_input_seen_with_another_identity(session: Session) -> None:
    parent = lot(generation=2)
    record(session, parent)
    child = output([parent.lot_id], generation=5)
    record(session, close({parent.lot_id: 1}, [child], generation=4))
    assert tasks(session) == {"lineage_mismatch": 1}


def test_wrong_generation_is_flagged_but_kept(session: Session) -> None:
    parent = lot(generation=2)
    record(session, parent)
    child = output([parent.lot_id], generation=7)
    record(session, close({parent.lot_id: 40}, [child]))
    assert tasks(session) == {"invalid_session": 1}
    assert get_lot(session, child.lot_id).generation == 7


def test_session_closed_twice_counts_once(session: Session) -> None:
    parent = lot(units=40)
    record(session, parent)
    closing = close({parent.lot_id: 15})
    record(session, closing, 1)
    record(session, closing, 2)
    assert get_lot(session, parent.lot_id).units_current == 25
    assert tasks(session) == {"session_closed_twice": 1}


def test_session_start_is_optional_and_may_be_late(session: Session) -> None:
    parent = lot(units=40)
    record(session, parent)
    closing = close({parent.lot_id: 40}, started_at=at(1))
    start = ev.TransferSessionStarted(session_id=closing.session_id, worker_id=WORKER, hood_id=HOOD)
    record(session, closing, 3)
    record(session, start, 1)
    row = session.execute(select(TransferSessionRow.__table__)).one()
    assert (row.started_at, row.ended_at) == (at(1), at(3))
    assert tasks(session) == {}

    other = start.model_copy(update={"session_id": uuid7()})
    record(session, other, 4)
    record(session, other, 5)
    assert tasks(session) == {"duplicate_record": 1}


def test_same_lot_scanned_twice_adds_up(session: Session) -> None:
    parent = lot(units=40)
    record(session, parent)
    closing = close({parent.lot_id: 10})
    record(session, closing.model_copy(update={"inputs": closing.inputs * 2}))
    assert session.execute(select(SessionInputRow.units_consumed)).scalar_one() == 20
    assert get_lot(session, parent.lot_id).units_current == 20


def test_duplicate_lot_and_code(session: Session) -> None:
    original = lot(units=40)
    record(session, original)
    record(session, original.model_copy(update={"units": 99}), 1)
    assert get_lot(session, original.lot_id).units_current == 40
    twin = lot(code=original.code)
    record(session, twin, 2)
    assert get_lot(session, twin.lot_id).code == original.code
    assert tasks(session) == {"duplicate_record": 1, "duplicate_code": 1}


def test_lineage_stays_acyclic(session: Session) -> None:
    """Only broken data can do this: each lot is recorded as made from the other."""
    first, second = uuid7(), uuid7()
    record(session, close({first: 1}, [output([first], lot_id=second)]), 1)
    record(session, close({second: 1}, [output([second], lot_id=first)]), 2)
    edges = session.execute(select(LotEdgeRow.parent_lot_id, LotEdgeRow.child_lot_id)).all()
    assert [tuple(edge) for edge in edges] == [(first, second)]
    assert tasks(session)["lineage_cycle"] == 1


def test_latest_move_by_lab_time_wins(session: Session) -> None:
    target = lot(location_id=uuid7())
    record(session, target)
    early, late = uuid7(), uuid7()
    record(session, ev.LotMoved(lot_id=target.lot_id, to_location_id=late), 9)
    record(session, ev.LotMoved(lot_id=target.lot_id, to_location_id=early), 3)
    assert get_lot(session, target.lot_id).location_id == late


def test_overlapping_quarantines(session: Session) -> None:
    target = lot(units=40)
    record(session, target)
    holds = [
        ev.LotsQuarantined(quarantine_id=uuid7(), lot_ids=(target.lot_id,), reason="check")
        for _ in range(2)
    ]
    for hold in holds:
        record(session, hold, 1)
    release = [ev.QuarantineReleased(quarantine_id=h.quarantine_id, reason="ok") for h in holds]
    record(session, release[0], 2)
    assert get_lot(session, target.lot_id).status == "quarantined"
    record(session, release[1], 3)
    assert get_lot(session, target.lot_id).status == "active"


def test_quarantine_release_synced_first(session: Session) -> None:
    target = lot()
    quarantine_id = uuid7()
    record(session, target)
    record(session, ev.QuarantineReleased(quarantine_id=quarantine_id, reason="ok"), 5)
    hold = ev.LotsQuarantined(
        quarantine_id=quarantine_id, lot_ids=(target.lot_id, late := uuid7()), reason="check"
    )
    record(session, hold, 1)
    assert get_lot(session, target.lot_id).status == "active"
    assert tasks(session) == {"unknown_lot": 1}
    record(session, hold, 6)
    record(session, lot(lot_id=late), 7)
    assert get_lot(session, late).status == "active"
    assert tasks(session) == {"duplicate_record": 1}


def test_quarantine_applies_to_a_lot_that_arrives_later(session: Session) -> None:
    late = lot()
    hold = ev.LotsQuarantined(quarantine_id=uuid7(), lot_ids=(late.lot_id,), reason="check")
    record(session, hold)
    record(session, late)
    assert get_lot(session, late.lot_id).status == "quarantined"


def test_discards_inside_and_outside_a_session(session: Session) -> None:
    target = lot(units=40)
    record(session, target)
    line = ev.SessionDiscardLine(lot_id=target.lot_id, units=5, reason=DiscardReason.NECROSIS)
    record(session, close({target.lot_id: 20}, discards=(line, line)), 1)
    record(session, ev.LotDiscarded(lot_id=target.lot_id, units=3, reason=DiscardReason.OTHER), 2)
    assert get_lot(session, target.lot_id).units_current == 7
    assert GENOTYPE == get_lot(session, target.lot_id).genotype_id
