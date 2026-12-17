"""The simulated lab obeys the domain rules and carries the effects we inject."""

from collections import Counter
from dataclasses import replace
from random import Random
from uuid import UUID

import pytest
from cloneledger.auth.service import create_organization
from cloneledger.db.lineage import LotSelector, ancestors, descendants, quarantine_set
from cloneledger.db.models import (
    LotCountsRow,
    LotEdgeRow,
    LotMoveRow,
    LotRow,
    MediaBatchRow,
    ReconciliationTaskRow,
    SterilizationLoadRow,
    TransferSessionRow,
)
from cloneledger.db.session import tenant_session
from cloneledger.domain.enums import CONTAMINATION_RESULTS
from cloneledger.domain.lineage import LineageGraph, LineageNode, LotEdge
from cloneledger.events.projections import snapshot_projections
from cloneledger.events.schemas import ObservationRecorded, TransferSessionClosed
from cloneledger.events.store import append_event, rebuild_projections, verify_chain
from cloneledger_simulator import LabConfig, SimulatedLab, simulate
from cloneledger_simulator.load import load_lab
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

SMALL = LabConfig(days=14, opening_lots=28)


@pytest.fixture(scope="module")
def month() -> SimulatedLab:
    return simulate()


@pytest.fixture(scope="module")
def loaded_org(engine: Engine, month: SimulatedLab) -> UUID:
    org_id = create_organization(engine, "Simulated lab")
    with tenant_session(engine, org_id) as session:
        load_lab(session, org_id, month)
    return org_id


def test_same_seed_same_lab(month: SimulatedLab) -> None:
    assert simulate().events == month.events
    assert simulate(LabConfig(seed=2)).events != month.events


def test_some_devices_sync_late_but_in_their_own_order(month: SimulatedLab) -> None:
    delivered = [event for _, event in month.deliveries()]
    assert delivered != month.events
    assert Counter(e.id for e in delivered) == Counter(e.id for e in month.events)
    for device in {event.device_id for event in month.events}:
        assert [e for e in delivered if e.device_id == device] == [
            e for e in month.events if e.device_id == device
        ]


def test_a_month_loads_cleanly(engine: Engine, loaded_org: UUID, month: SimulatedLab) -> None:
    with tenant_session(engine, loaded_org) as session:
        open_tasks = session.execute(
            select(ReconciliationTaskRow.kind).where(ReconciliationTaskRow.status == "open")
        ).all()
        assert open_tasks == [], "late syncs must sort themselves out"
        assert (
            session.execute(
                select(LotCountsRow.lot_id).where(LotCountsRow.units_shortfall > 0)
            ).all()
            == []
        )
        assert verify_chain(session, loaded_org).events_checked == len(month.events)


def test_rebuild_reproduces_a_month(engine: Engine, loaded_org: UUID) -> None:
    with tenant_session(engine, loaded_org) as session:
        live = snapshot_projections(session, loaded_org)
        rebuild_projections(session, loaded_org)
        assert snapshot_projections(session, loaded_org) == live


@pytest.mark.parametrize("seed", range(3))
def test_any_sync_order_gives_the_same_lots(engine: Engine, seed: int) -> None:
    """Even a full shuffle: lots, counts, lineage and places end up identical."""
    lab = simulate(replace(SMALL, seed=seed))
    shuffled = list(lab.events)
    Random(seed).shuffle(shuffled)
    results = []
    for events in (lab.events, shuffled):
        org_id = create_organization(engine, "Order test")
        with tenant_session(engine, org_id) as session:
            for event in events:
                append_event(session, org_id, event)
            results.append(_final_state(session, org_id))
    assert results[0] == results[1]


def _final_state(session: Session, org_id: UUID) -> dict[str, object]:
    state: dict[str, object] = {}
    for table, rows in snapshot_projections(session, org_id).items():
        if table == "reconciliation_task":
            state["open_tasks"] = [row for row in rows if "open" in row]
        elif table == "lot_counts":
            # The last column names the last use that was synced, so it may differ.
            state[table] = [row[1:-1] for row in rows]
        else:
            state[table] = [row[1:] for row in rows]
    return state


def test_lineage_queries_match_the_in_memory_graph(engine: Engine, loaded_org: UUID) -> None:
    with tenant_session(engine, loaded_org) as session:
        graph = LineageGraph()
        lots = session.execute(select(LotRow.__table__)).all()
        for lot in lots:
            graph.add_lot(
                LineageNode(lot.id, lot.generation, lot.media_batch_id, lot.created_session_id)
            )
        for edge in session.execute(select(LotEdgeRow.__table__)):
            graph.add_edge(LotEdge(edge.parent_lot_id, edge.child_lot_id, edge.session_id))

        for lot in lots[::7]:
            assert ancestors(session, loaded_org, [lot.id]) == graph.ancestors([lot.id])
            assert descendants(session, loaded_org, [lot.id]) == graph.descendants([lot.id])

        batches = session.execute(select(MediaBatchRow.__table__)).all()
        loads = session.execute(
            select(SterilizationLoadRow.media_batch_id, SterilizationLoadRow.cycle_id)
        ).all()
        cycle_of = {load.media_batch_id: load.cycle_id for load in loads}
        for batch in batches:
            expected = graph.quarantine_set(lambda node, b=batch: node.media_batch_id == b.id)  # type: ignore[misc]
            by_batch = LotSelector(media_batch_id=batch.id)
            by_cycle = LotSelector(sterilization_cycle_id=cycle_of[batch.id])
            assert quarantine_set(session, loaded_org, by_batch) == expected
            assert quarantine_set(session, loaded_org, by_cycle) == expected

        work = session.execute(
            select(TransferSessionRow.__table__).order_by(TransferSessionRow.started_at)
        ).all()
        middle = work[len(work) // 2]
        hood_since = {
            item.id
            for item in work
            if item.hood_id == middle.hood_id and item.started_at >= middle.started_at
        }
        selected = quarantine_set(
            session, loaded_org, LotSelector(hood_id=middle.hood_id, since=middle.started_at)
        )
        assert selected == graph.quarantine_set(lambda node: node.session_id in hood_since)
        assert selected
        with pytest.raises(ValueError, match="whole lab"):
            quarantine_set(session, loaded_org, LotSelector())


def test_produced_lots_are_shelved(engine: Engine, loaded_org: UUID) -> None:
    with tenant_session(engine, loaded_org) as session:
        produced = set(
            session.execute(select(LotRow.id).where(LotRow.origin == "transfer")).scalars()
        )
        assert produced == set(session.execute(select(LotMoveRow.lot_id)).scalars())


def test_injected_hood_effect_is_in_the_data() -> None:
    """Hood 3 at three times the risk shows up at about three times the contamination."""
    lab = simulate(
        LabConfig(
            opening_lots=600,
            days=42,
            hood_risk=(1.0, 1.0, 3.0, 1.0),
            endophyte_lines=0,
            media_failure_chance=0,
        )
    )
    hood_of_lot: dict[UUID, UUID] = {}
    made: Counter[UUID] = Counter()
    contaminated: Counter[UUID] = Counter()
    for event in lab.events:
        payload = event.payload
        if isinstance(payload, TransferSessionClosed):
            for line in payload.outputs:
                hood_of_lot[line.lot_id] = payload.hood_id
        elif isinstance(payload, ObservationRecorded) and payload.lot_id in hood_of_lot:
            hood = hood_of_lot[payload.lot_id]
            made[hood] += payload.units_inspected
            contaminated[hood] += sum(
                line.units for line in payload.findings if line.result in CONTAMINATION_RESULTS
            )
    rates = {hood: contaminated[hood] / made[hood] for hood in made}
    bad = next(hood for hood, risk in lab.truth.hood_risk.items() if risk == 3.0)
    others = [rate for hood, rate in rates.items() if hood != bad]
    assert rates[bad] / (sum(others) / len(others)) == pytest.approx(3.0, rel=0.3)
