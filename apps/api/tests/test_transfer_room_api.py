"""Steps 2 to 4 of the core loop: lots, transfer sessions and what supervisors review."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from api_helpers import Api
from cloneledger.db.session import tenant_session
from cloneledger.domain.enums import Role
from cloneledger.events.projections import snapshot_projections
from cloneledger.events.store import rebuild_projections, verify_chain
from cloneledger.ids import uuid7
from factories import at
from sqlalchemy import Engine

SignIn = Callable[[Role], Api]


def new_id() -> str:
    return str(uuid7())


def fact(hours: float, **values: Any) -> dict[str, Any]:
    return {"event_id": new_id(), "occurred_at": at(hours).isoformat(), **values}


@dataclass
class Lab:
    """A lab with one genotype, capped at generation 3, and a technician at work."""

    manager: Api
    technician: Api
    genotype_id: str
    mother_stock_id: str
    worker_id: str
    hood_id: str
    media_batch_id: str

    def lot(self, units: int = 40, generation: int = 1, **values: Any) -> dict[str, Any]:
        body = fact(
            0,
            id=new_id(),
            origin="opening_stock",
            mother_stock_id=self.mother_stock_id,
            stage="multiplication",
            generation=generation,
            units=units,
            vessel_count=10,
        )
        row: dict[str, Any] = self.technician.post("/lots", body | values)
        return row

    def start(self, *lot_ids: str, hours: float = 1) -> dict[str, Any]:
        body = fact(
            hours,
            id=new_id(),
            worker_id=self.worker_id,
            hood_id=self.hood_id,
            input_lot_ids=lot_ids,
            media_batch_ids=[self.media_batch_id],
        )
        row: dict[str, Any] = self.technician.post("/transfer-sessions", body)
        return row

    def output(self, units: int = 120, **values: Any) -> dict[str, Any]:
        return {
            "id": new_id(),
            "stage": "multiplication",
            "media_batch_id": self.media_batch_id,
            "units": units,
            "vessel_count": 30,
            **values,
        }

    def close(
        self,
        session_id: str,
        used: dict[str, int],
        *outputs: dict[str, Any],
        by: Api | None = None,
        status: int = 200,
        **values: Any,
    ) -> Any:
        body = fact(
            3,
            inputs=[{"lot_id": lot, "units_consumed": units} for lot, units in used.items()],
            outputs=list(outputs),
        )
        path = f"/transfer-sessions/{session_id}/close"
        return (by or self.technician).post(path, body | values, status)


@pytest.fixture
def lab(api_as: SignIn) -> Lab:
    manager = api_as(Role.LAB_MANAGER)
    crop = manager.post("/crops", {"name": "Banana"})
    genotype = manager.post("/genotypes", {"crop_id": crop["id"], "name": "Grand Naine"})
    stages = ["initiation", "multiplication", "rooting"]
    manager.post(
        "/protocols",
        {
            "genotype_id": genotype["id"],
            "name": "Standard",
            "max_generation": 3,
            "stages": [{"stage": stage, "expected_days": 28} for stage in stages],
        },
    )
    stock = manager.post("/mother-stocks", {"genotype_id": genotype["id"], "name": "GN-01"})
    worker = manager.post("/workers", {"name": "Asha"})
    site = manager.post("/sites", {"name": "Main"})
    zone = manager.post("/zones", {"site_id": site["id"], "type": "transfer_room", "name": "T"})
    hood = manager.post("/locations", {"zone_id": zone["id"], "type": "hood", "name": "H1"})
    recipe = manager.post("/media/recipes", {"name": "MS"})
    version = manager.post(
        f"/media/recipes/{recipe['id']}/versions",
        {
            "components": [
                {"name": "MS", "kind": "basal_medium", "concentration": "4.3", "unit": "g/L"}
            ],
            "sucrose_g_per_l": "30",
            "target_ph": "5.8",
        },
    )
    batch = manager.post(
        "/media/batches",
        fact(
            -5,
            id=new_id(),
            recipe_version_id=version["id"],
            prepared_by_worker_id=worker["id"],
            volume_l="20",
            vessel_count=400,
        ),
    )
    manager.post(
        "/media/sterilization-cycles",
        fact(
            -4,
            id=new_id(),
            autoclave_location_id=new_id(),
            media_batch_ids=[batch["id"]],
            temperature_c="121",
            duration_min=20,
            indicator_result="pass",
        ),
    )
    return Lab(
        manager=manager,
        technician=api_as(Role.TECHNICIAN),
        genotype_id=genotype["id"],
        mother_stock_id=stock["id"],
        worker_id=worker["id"],
        hood_id=hood["id"],
        media_batch_id=batch["id"],
    )


# Mother stock


def test_mother_stock_registry(lab: Lab, api_as: SignIn) -> None:
    body = {
        "genotype_id": lab.genotype_id,
        "name": "GN-02",
        "source": "Field block 4",
        "acquired_on": "2026-01-15",
    }
    stock = api_as(Role.SUPERVISOR).post("/mother-stocks", body)
    assert len(stock["code"]) == 8
    assert lab.manager.post("/mother-stocks", body, 409) == {"detail": "already_exists"}
    edited = lab.manager.patch(f"/mother-stocks/{stock['id']}", {"note": "vigorous"})
    assert (edited["note"], edited["source"]) == ("vigorous", "Field block 4")
    lab.manager.patch(f"/mother-stocks/{stock['id']}", {"genotype_id": new_id()}, 422)
    names = [row["name"] for row in lab.technician.get("/mother-stocks")]
    assert names == ["GN-01", "GN-02"]
    lab.technician.post("/mother-stocks", body, 403)


# Registering lots


def test_initiation_follows_the_mother_stock(lab: Lab) -> None:
    lot = lab.lot(origin="initiation", generation=0, stage="initiation")
    assert lot["genotype_id"] == lab.genotype_id
    assert (lot["generation"], lot["status"]) == (0, "active")
    assert lot["counts"]["units_current"] == 40
    assert lab.technician.get("/lots", code=lot["code"].lower()) == [lot]
    assert lab.technician.get("/lots", stage="rooting") == []


@pytest.mark.parametrize(
    ("values", "detail"),
    [
        ({"origin": "initiation", "mother_stock_id": None}, "mother_stock_required"),
        ({"origin": "initiation"}, "initiation_starts_at_generation_0"),
        ({"mother_stock_id": None}, "genotype_required"),
        ({"mother_stock_id": None, "genotype_id": new_id()}, "unknown_genotype"),
        ({"mother_stock_id": new_id()}, "unknown_mother_stock"),
        ({"genotype_id": new_id()}, "genotype_mismatch"),
    ],
)
def test_impossible_lots_are_refused(lab: Lab, values: dict[str, Any], detail: str) -> None:
    body = fact(0, id=new_id(), origin="opening_stock", units=4, vessel_count=1, generation=2)
    body |= {"mother_stock_id": lab.mother_stock_id} | values
    assert lab.technician.post("/lots", body, 422) == {"detail": detail}


# Sessions


def test_the_core_loop(lab: Lab, engine: Engine, org_id: UUID) -> None:
    first, second = lab.lot(units=40), lab.lot(units=30, generation=0)
    started = lab.start(first["id"], second["id"])
    assert started["warnings"] == []
    assert started["scanned_lot_ids"] == [first["id"], second["id"]]
    assert [row["id"] for row in lab.technician.get("/transfer-sessions", is_open=True)] == [
        started["id"]
    ]

    closed = lab.close(
        started["id"],
        {first["id"]: 35, second["id"]: 25},
        lab.output(units=140),
        lab.output(units=40, stage="rooting"),
        discards=[{"lot_id": first["id"], "units": 5, "reason": "fungal_contamination"}],
    )
    assert closed["needs_review"] == []
    assert (closed["worker_id"], closed["hood_id"]) == (lab.worker_id, lab.hood_id)
    assert [item["rate"] for item in closed["multiplication"]] == ["3.0000"]
    by_stage = {lot["stage"]: lot for lot in closed["outputs"]}
    assert by_stage["multiplication"]["generation"] == 2
    assert by_stage["rooting"]["generation"] == 1, "rooting keeps the generation"
    assert all(len(lot["code"]) == 8 for lot in closed["outputs"])

    assert lab.technician.get(f"/lots/{first['id']}")["status"] == "depleted"
    assert lab.technician.get(f"/lots/{second['id']}")["counts"]["units_current"] == 5
    assert lab.technician.get("/transfer-sessions", is_open=True) == []
    assert lab.technician.get(f"/transfer-sessions/{started['id']}") == closed

    child = by_stage["multiplication"]["id"]
    lineage = lab.technician.get(f"/lots/{child}/lineage")
    assert set(lineage["ancestor_ids"]) == {first["id"], second["id"]}
    assert lineage["descendant_ids"] == []
    assert {edge["parent_lot_id"] for edge in lineage["edges"]} == {first["id"], second["id"]}
    assert {lot["mother_stock_id"] for lot in lineage["lots"]} == {lab.mother_stock_id, None}
    down = lab.technician.get(f"/lots/{first['id']}/lineage")
    assert set(down["descendant_ids"]) == {lot["id"] for lot in closed["outputs"]}

    with tenant_session(engine, org_id) as session:
        live = snapshot_projections(session, org_id)
        rebuild_projections(session, org_id)
        assert snapshot_projections(session, org_id) == live
        assert verify_chain(session, org_id).is_valid


def test_warnings_at_the_hood_edge(lab: Lab) -> None:
    empty = lab.lot(units=5)
    lab.close(lab.start(empty["id"])["id"], {empty["id"]: 5})
    unknown_lot, unknown_batch = new_id(), new_id()
    body = fact(
        5,
        id=new_id(),
        worker_id=lab.worker_id,
        hood_id=lab.hood_id,
        input_lot_ids=[empty["id"], unknown_lot],
        media_batch_ids=[unknown_batch],
    )
    started = lab.technician.post("/transfer-sessions", body)
    assert started["warnings"] == [
        {"code": "lot_empty", "id": empty["id"]},
        {"code": "unknown_lot", "id": unknown_lot},
        {"code": "unknown_media_batch", "id": unknown_batch},
    ]


def test_resending_a_close_is_safe(lab: Lab) -> None:
    lot = lab.lot()
    session_id = lab.start(lot["id"])["id"]
    same: dict[str, Any] = {"event_id": new_id(), "outputs": [lab.output()]}
    first = lab.close(session_id, {lot["id"]: 40}, **same)
    assert lab.close(session_id, {lot["id"]: 40}, **same) == first
    assert len(lab.technician.get("/lots")) == 2


def test_closing_twice_is_reviewed_not_counted(lab: Lab) -> None:
    lot = lab.lot()
    session_id = lab.start(lot["id"])["id"]
    first = lab.close(session_id, {lot["id"]: 20}, lab.output())
    second = lab.close(session_id, {lot["id"]: 20}, lab.output())
    assert second["outputs"] == first["outputs"]
    assert second["needs_review"] == ["session_closed_twice"]
    assert lab.technician.get(f"/lots/{lot['id']}")["counts"]["units_current"] == 20


def test_a_paper_register_needs_no_start(lab: Lab) -> None:
    lot = lab.lot()
    assert lab.close(new_id(), {lot["id"]: 40}, status=422) == {"detail": "session_start_required"}
    closed = lab.close(
        new_id(),
        {lot["id"]: 40},
        lab.output(),
        worker_id=lab.worker_id,
        hood_id=lab.hood_id,
        started_at=at(1).isoformat(),
        source="paper_backfill",
    )
    assert closed["started_event_id"] is None
    assert len(closed["outputs"]) == 1


def test_a_lot_the_server_has_not_seen(lab: Lab) -> None:
    unseen = new_id()
    session_id = lab.start(unseen)["id"]
    refused = lab.close(session_id, {unseen: 10}, status=422)
    assert refused == {"detail": {"code": "unknown_lot", "lot_id": unseen}}
    entry = {
        "lot_id": unseen,
        "units_consumed": 10,
        "genotype_id": lab.genotype_id,
        "generation": 0,
    }
    closed = lab.close(session_id, {}, lab.output(), inputs=[entry])
    assert closed["outputs"][0]["generation"] == 1
    assert closed["needs_review"] == ["unknown_lot"]
    lab.lot(id=unseen, generation=0)
    assert lab.technician.get(f"/transfer-sessions/{session_id}")["needs_review"] == []


def test_mixed_genotypes_need_a_choice(lab: Lab) -> None:
    crop = lab.manager.post("/crops", {"name": "Potato"})
    other = lab.manager.post("/genotypes", {"crop_id": crop["id"], "name": "Kufri Jyoti"})
    banana = lab.lot()
    potato = lab.lot(mother_stock_id=None, genotype_id=other["id"])
    session_id = lab.start(banana["id"], potato["id"])["id"]
    inputs = {banana["id"]: 40, potato["id"]: 10}

    def refused(**values: Any) -> str:
        detail = lab.close(session_id, inputs, lab.output(**values), status=422)["detail"]
        code: str = detail["code"]
        return code

    assert refused() == "genotype_required"
    assert refused(parent_lot_ids=[new_id()]) == "parent_not_an_input"
    assert refused(genotype_id=new_id()) == "no_matching_input"
    both = [banana["id"], potato["id"]]
    assert refused(genotype_id=other["id"], parent_lot_ids=both) == "genotype_mismatch"

    closed = lab.close(
        session_id,
        inputs,
        lab.output(units=100, genotype_id=lab.genotype_id),
        lab.output(units=25, parent_lot_ids=[potato["id"]]),
    )
    rates = {item["genotype_id"]: item["rate"] for item in closed["multiplication"]}
    assert rates == {lab.genotype_id: "2.5000", other["id"]: "2.5000"}


def test_overdrawn_lot_reaches_the_supervisor(lab: Lab, api_as: SignIn) -> None:
    lot = lab.lot(units=40)
    lab.close(lab.start(lot["id"])["id"], {lot["id"]: 30})
    closed = lab.close(lab.start(lot["id"])["id"], {lot["id"]: 30})
    assert closed["needs_review"] == ["count_shortfall"]

    supervisor = api_as(Role.SUPERVISOR)
    (task,) = supervisor.get("/reconciliation-tasks")
    assert (task["kind"], task["lot_id"]) == ("count_shortfall", lot["id"])
    assert task["event_id"] == closed["closed_event_id"]
    assert task["conflicting_event_id"] not in (None, task["event_id"])
    body = {"event_id": new_id(), "note": "recounted, label misread"}
    path = f"/reconciliation-tasks/{task['id']}/resolve"
    lab.technician.post(path, body, 403)
    lab.technician.get("/reconciliation-tasks", 403)
    done = supervisor.post(path, body, 200)
    assert (done["status"], done["resolution_note"]) == ("resolved", body["note"])
    assert supervisor.post(path, body, 200) == done, "resending is safe"
    supervisor.post(path, body | {"event_id": new_id()}, 409)
    assert supervisor.get("/reconciliation-tasks") == []
    assert supervisor.get("/reconciliation-tasks", status="resolved") == [done]


# Generation cap


def test_over_the_cap_is_recorded_and_flagged(lab: Lab) -> None:
    lot = lab.lot(generation=3)
    closed = lab.close(lab.start(lot["id"])["id"], {lot["id"]: 40}, lab.output())
    assert closed["outputs"][0]["generation"] == 4
    assert closed["needs_review"] == ["generation_cap_exceeded"]


def test_rooting_at_the_cap_is_fine(lab: Lab) -> None:
    lot = lab.lot(generation=3)
    output = lab.output(units=40, stage="rooting")
    closed = lab.close(lab.start(lot["id"])["id"], {lot["id"]: 40}, output)
    assert closed["needs_review"] == []


def test_supervisor_override(lab: Lab, api_as: SignIn) -> None:
    lot = lab.lot(generation=3)
    session_id = lab.start(lot["id"])["id"]
    output = lab.output(generation_override_reason="last batch of the order")
    refused = lab.close(session_id, {lot["id"]: 40}, output, status=403)
    assert refused == {"detail": "override_needs_supervisor"}
    supervisor = api_as(Role.SUPERVISOR)
    closed = lab.close(session_id, {lot["id"]: 40}, output, by=supervisor)
    assert closed["needs_review"] == []


def test_later_protocol_changes_do_not_rewrite_history(
    lab: Lab, engine: Engine, org_id: UUID
) -> None:
    lot = lab.lot(generation=3)
    session_id = lab.start(lot["id"])["id"]
    lab.close(session_id, {lot["id"]: 40}, lab.output())
    (protocol,) = lab.manager.get("/protocols")
    lab.manager.patch(f"/protocols/{protocol['id']}", {"is_active": False})
    with tenant_session(engine, org_id) as session:
        rebuild_projections(session, org_id)
    view = lab.technician.get(f"/transfer-sessions/{session_id}")
    assert view["needs_review"] == ["generation_cap_exceeded"]


# Corrections, access and labels


def test_correcting_a_close(lab: Lab, api_as: SignIn) -> None:
    lot = lab.lot()
    session_id = lab.start(lot["id"])["id"]
    output = lab.output(units=12)
    wrong = lab.close(session_id, {lot["id"]: 40}, output)
    fix = {"supersedes_event_id": wrong["closed_event_id"]}
    right = output | {"units": 120}
    lab.close(session_id, {lot["id"]: 40}, right, status=403, **fix)
    fixed = lab.close(session_id, {lot["id"]: 40}, right, by=api_as(Role.SUPERVISOR), **fix)
    assert fixed["needs_review"] == []
    assert fixed["outputs"][0]["counts"]["units_current"] == 120
    assert fixed["outputs"][0]["code"] == wrong["outputs"][0]["code"], "the label still fits"
    assert lab.technician.get(f"/lots/{lot['id']}")["counts"]["units_consumed"] == 40


def test_who_may_record(lab: Lab, api_as: SignIn) -> None:
    for role in (Role.AUDITOR, Role.SALES_DISPATCH):
        reader = api_as(role)
        reader.get("/lots")
        reader.get("/transfer-sessions")
        reader.post("/lots", {}, 403)
        reader.post("/transfer-sessions", {}, 403)
        reader.post(f"/transfer-sessions/{new_id()}/close", {}, 403)


def test_lot_labels(lab: Lab) -> None:
    lot = lab.lot(generation=2)
    items = [
        {"kind": "lot", "id": lot["id"], "copies": 10},
        {"kind": "mother_stock", "id": lab.mother_stock_id},
    ]
    response = lab.technician.client.post(
        "/labels", json={"format": "zpl", "items": items}, headers=lab.technician.headers
    )
    assert response.status_code == 200
    assert response.text.count(f"/l/{lot['code']}^FS") == 10
    for text in ("Grand Naine G2", "2026-03-02", "GN-01"):
        assert f"^FD{text}^FS" in response.text
