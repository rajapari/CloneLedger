"""The event log: hashing, idempotency, corrections, rebuilds and tamper evidence."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from cloneledger.db.models import LotCountsRow, LotRow, ProductionEvent, ReconciliationTaskRow
from cloneledger.db.session import tenant_session
from cloneledger.domain.enums import (
    DiscardReason,
    IndicatorResult,
    LotOrigin,
    ObservationResult,
    Stage,
)
from cloneledger.events import schemas as ev
from cloneledger.events.hashing import canonical_json, chain_hash
from cloneledger.events.projections import HANDLERS, snapshot_projections
from cloneledger.events.store import (
    EventConflictError,
    append_event,
    rebuild_projections,
    verify_chain,
)
from cloneledger.ids import derived_id, new_label_code, uuid7
from factories import GENOTYPE, HOOD, MEDIA, T0, WORKER, at, close, event, lot, output, record
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

LOT = lot()
CHILD = output([LOT.lot_id], units=90)
CLOSE = close(
    {LOT.lot_id: 30},
    [CHILD],
    discards=(ev.SessionDiscardLine(lot_id=LOT.lot_id, units=4, reason=DiscardReason.BROWNING),),
)
CYCLE_ID = uuid7()
QUARANTINE_ID = uuid7()

# One of each event type, in an order that makes sense. Add new event types here.
SAMPLES: list[ev.Payload] = [
    ev.SterilizationCycleRecorded(
        cycle_id=CYCLE_ID,
        autoclave_location_id=uuid7(),
        started_at=at(-20),
        temperature_c=Decimal("121.5"),
        duration_min=20,
        indicator_result=IndicatorResult.PASS,
        document_ids=(uuid7(),),
    ),
    ev.MediaBatchPrepared(
        media_batch_id=MEDIA,
        code=new_label_code(),
        recipe_version_id=uuid7(),
        prepared_by_worker_id=WORKER,
        volume_l=Decimal("20.0"),
        measured_ph=Decimal("5.70"),
        vessel_count=400,
        sterilization_cycle_id=CYCLE_ID,
    ),
    LOT,
    ev.TransferSessionStarted(
        session_id=CLOSE.session_id,
        worker_id=WORKER,
        hood_id=HOOD,
        input_lot_ids=(LOT.lot_id,),
        media_batch_ids=(MEDIA,),
    ),
    CLOSE,
    ev.LotMoved(lot_id=CHILD.lot_id, to_location_id=uuid7()),
    ev.ObservationRecorded(
        observation_id=uuid7(),
        lot_id=CHILD.lot_id,
        units_inspected=90,
        findings=(ev.FindingLine(result=ObservationResult.FUNGAL_CONTAMINATION, units=8),),
    ),
    ev.LotDiscarded(
        lot_id=CHILD.lot_id, units=8, reason=DiscardReason.FUNGAL_CONTAMINATION, note="कवक"
    ),
    ev.LotsQuarantined(quarantine_id=QUARANTINE_ID, lot_ids=(CHILD.lot_id,), reason="hood 3"),
    ev.QuarantineReleased(quarantine_id=QUARANTINE_ID, reason="clean after 10 days"),
    ev.ReconciliationResolved(task_id=uuid7(), note="recounted"),
    ev.EventVoided(reason="entered twice"),
]


def record_all(session: Session) -> None:
    last: UUID | None = None
    for hours, payload in enumerate(SAMPLES):
        is_void = isinstance(payload, ev.EventVoided)
        last = record(session, payload, hours, supersedes_event_id=last if is_void else None)


# Schemas


def test_every_event_type_has_a_sample_and_a_handler() -> None:
    assert {type(sample) for sample in SAMPLES} == set(ev.PAYLOADS.values()) == set(HANDLERS)


@pytest.mark.parametrize("payload", SAMPLES, ids=lambda payload: payload.event_type)
def test_round_trip(session: Session, payload: ev.Payload) -> None:
    target = record(session, lot()) if isinstance(payload, ev.EventVoided) else None
    event_id = record(session, payload, supersedes_event_id=target)
    row = session.execute(
        select(ProductionEvent.type, ProductionEvent.payload).where(ProductionEvent.id == event_id)
    ).one()
    assert ev.parse_payload(row.type, row.payload) == payload


def test_malformed_payloads_are_rejected() -> None:
    with pytest.raises(ValueError, match="unknown event type"):
        ev.parse_payload("lot_teleported", {})
    with pytest.raises(ValueError, match="generation 0"):
        lot(origin=LotOrigin.INITIATION, mother_stock_id=uuid7(), generation=1)
    with pytest.raises(ValueError, match="mother stock"):
        lot(origin=LotOrigin.INITIATION, generation=0)
    with pytest.raises(ValueError, match="greater than 0"):
        lot(units=0)
    with pytest.raises(ValueError, match="exceed"):
        ev.ObservationRecorded(
            observation_id=uuid7(),
            lot_id=uuid7(),
            units_inspected=1,
            findings=(ev.FindingLine(result=ObservationResult.BROWNING, units=2),),
        )


# Hashing


def test_canonical_json_has_one_form_per_value() -> None:
    india = timezone(timedelta(hours=5, minutes=30))
    assert canonical_json({"b": T0, "a": [1, None]}) == canonical_json(
        {"a": (1, None), "b": T0.astimezone(india)}
    )
    with pytest.raises(TypeError, match="Decimal"):
        canonical_json({"ph": 5.7})
    with pytest.raises(TypeError, match="time zone"):
        canonical_json(datetime(2026, 1, 1))  # noqa: DTZ001


def test_hash_is_pinned() -> None:
    """A change here breaks the verification of every existing event log."""
    body = {"id": UUID(int=1), "at": datetime(2026, 1, 1, tzinfo=UTC), "units": 4, "note": "é"}
    assert canonical_json(body) == (
        '{"at":"2026-01-01T00:00:00.000000+00:00",'
        '"id":"00000000-0000-0000-0000-000000000001","note":"é","units":4}'
    )
    assert chain_hash("0" * 64, body) == PINNED_HASH


PINNED_HASH = "2abe88722690cb3eb831c6b15cb2be0bfec2de73bcb0bc869d0e2df738d368e8"


# Appending


def test_chain_links_and_verifies(session: Session, org_id: UUID) -> None:
    record_all(session)
    rows = session.execute(
        select(ProductionEvent.seq, ProductionEvent.prev_hash, ProductionEvent.hash).order_by(
            ProductionEvent.seq
        )
    ).all()
    assert [row.seq for row in rows] == list(range(1, len(SAMPLES) + 1))
    assert [row.prev_hash for row in rows] == ["0" * 64, *(row.hash for row in rows[:-1])]
    report = verify_chain(session, org_id)
    assert report.is_valid
    assert report.events_checked == len(SAMPLES)


def test_resending_an_event_changes_nothing(session: Session, org_id: UUID) -> None:
    first = event(lot(units=40))
    append_event(session, org_id, first)
    append_event(session, org_id, first)
    assert session.execute(select(LotCountsRow.units_created)).scalar_one() == 40
    assert verify_chain(session, org_id).events_checked == 1
    with pytest.raises(EventConflictError, match="other content"):
        append_event(session, org_id, event(lot(), id=first.id))


def test_concurrent_appends_form_one_chain(engine: Engine, org_id: UUID) -> None:
    def append(_: int) -> None:
        with tenant_session(engine, org_id) as session:
            record(session, lot())

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(append, range(24)))
    with tenant_session(engine, org_id) as session:
        report = verify_chain(session, org_id)
    assert report.is_valid
    assert report.events_checked == 24


# Corrections and rebuild


def test_rebuild_reproduces_the_live_tables(session: Session, org_id: UUID) -> None:
    record_all(session)
    # Also cover tasks: a shortfall, an unknown lot and a code used twice.
    record(session, close({LOT.lot_id: 50}), 50)
    record(session, ev.LotMoved(lot_id=uuid7(), to_location_id=uuid7()), 51)
    record(session, lot(code=LOT.code), 52)
    live = snapshot_projections(session, org_id)
    empty = {table for table, rows in live.items() if not rows}
    assert empty == set(), "every projection table needs a row for this test to mean something"

    rebuild_projections(session, org_id)
    assert snapshot_projections(session, org_id) == live


def test_correction_replaces_the_original_in_place(session: Session, org_id: UUID) -> None:
    parent = lot(units=40)
    record(session, parent)
    wrong = close({parent.lot_id: 40}, [child := output([parent.lot_id], units=12)])
    wrong_id = record(session, wrong, 1)
    record(session, ev.LotDiscarded(lot_id=child.lot_id, units=5, reason=DiscardReason.OTHER), 2)

    fixed_child = child.model_copy(update={"units": 120})
    fixed = wrong.model_copy(update={"outputs": (fixed_child,)})
    fixed_id = record(session, fixed, 1, supersedes_event_id=wrong_id)

    def units() -> int:
        return session.execute(
            select(LotCountsRow.units_current).where(LotCountsRow.lot_id == child.lot_id)
        ).scalar_one()

    assert units() == 115
    assert (
        session.execute(
            select(LotRow.created_event_id).where(LotRow.id == child.lot_id)
        ).scalar_one()
        == fixed_id
    )

    # The log still holds both versions, and a correction can itself be corrected.
    with pytest.raises(EventConflictError, match="already corrected"):
        record(session, wrong, 1, supersedes_event_id=wrong_id)
    record(session, wrong, 1, supersedes_event_id=fixed_id)
    assert units() == 7
    assert verify_chain(session, org_id).events_checked == 5


def test_voiding_withdraws_an_event(session: Session) -> None:
    target = lot(units=40)
    record(session, target)
    discard = ev.LotDiscarded(lot_id=target.lot_id, units=40, reason=DiscardReason.OTHER)
    discard_id = record(session, discard, 1)
    assert session.execute(select(LotRow.status)).scalar_one() == "discarded"

    void_id = record(session, ev.EventVoided(reason="wrong lot"), 2, supersedes_event_id=discard_id)
    assert session.execute(select(LotRow.status)).scalar_one() == "active"
    with pytest.raises(EventConflictError, match="record it again"):
        record(session, discard, 1, supersedes_event_id=void_id)


def test_invalid_corrections_are_refused(session: Session) -> None:
    lot_event = record(session, lot())
    with pytest.raises(EventConflictError, match="same type"):
        record(session, close({}), supersedes_event_id=lot_event)
    with pytest.raises(EventConflictError, match="does not exist"):
        record(session, lot(), supersedes_event_id=uuid7())
    with pytest.raises(EventConflictError, match="must name"):
        record(session, ev.EventVoided(reason="?"))


def test_tasks_can_be_resolved(session: Session, org_id: UUID) -> None:
    moved = record(session, ev.LotMoved(lot_id=LOT.lot_id, to_location_id=uuid7()))
    task_id = session.execute(select(ReconciliationTaskRow.id)).scalar_one()
    assert task_id == derived_id(moved, "unknown_lot", LOT.lot_id, "the lot is not recorded yet")
    record(session, ev.ReconciliationResolved(task_id=task_id, note="label was misread"), 1)
    live = snapshot_projections(session, org_id)
    assert live["reconciliation_task"][0][3] == "resolved"
    rebuild_projections(session, org_id)
    assert snapshot_projections(session, org_id) == live


# Protection


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE production_event SET source = 'web'",
        "DELETE FROM production_event",
        "TRUNCATE production_event",
    ],
)
def test_the_log_is_append_only(
    admin_engine: Engine, engine: Engine, org_id: UUID, statement: str
) -> None:
    with tenant_session(engine, org_id) as session:
        record(session, lot())
    with pytest.raises(DBAPIError, match="permission denied"), engine.begin() as connection:
        connection.execute(text(statement))
    with pytest.raises(DBAPIError, match="append-only"), admin_engine.begin() as connection:
        connection.execute(text(statement))


@pytest.mark.parametrize(
    ("statement", "bad_seq"),
    [
        (
            "UPDATE production_event SET payload = jsonb_set(payload, '{units}', '41') "
            "WHERE org_id = :org AND seq = 2",
            2,
        ),
        (
            "UPDATE production_event SET recorded_at = recorded_at + interval '1 hour' "
            "WHERE org_id = :org AND seq = 3",
            3,
        ),
        ("DELETE FROM production_event WHERE org_id = :org AND seq = 2", 2),
        ("DELETE FROM production_event WHERE org_id = :org AND seq = 3", 3),
    ],
)
def test_tampering_is_detected(
    admin_engine: Engine, engine: Engine, org_id: UUID, statement: str, bad_seq: int
) -> None:
    with tenant_session(engine, org_id) as session:
        for _ in range(3):
            record(session, lot())
    with admin_engine.begin() as connection:
        connection.execute(text("SET LOCAL session_replication_role = replica"))  # no triggers
        connection.execute(text(statement), {"org": org_id})
    with tenant_session(engine, org_id) as session:
        report = verify_chain(session, org_id)
    assert not report.is_valid
    assert report.first_bad_seq == bad_seq


def test_stage_names_match_the_architecture() -> None:
    assert [stage.value for stage in Stage][:3] == ["initiation", "establishment", "multiplication"]
    assert GENOTYPE.version == 7
