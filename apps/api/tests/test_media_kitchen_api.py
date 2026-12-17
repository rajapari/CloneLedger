"""Step 1 of the core loop: recipe, media batch, autoclave cycle, label."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from api_helpers import Api
from cloneledger.db.models import ProductionEvent
from cloneledger.db.session import tenant_session
from cloneledger.domain.enums import Role
from cloneledger.events.projections import snapshot_projections
from cloneledger.events.store import rebuild_projections, verify_chain
from cloneledger.ids import uuid7
from cloneledger.labels.model import Label
from cloneledger.labels.pdf import render_pdf
from cloneledger.labels.zpl import render_zpl
from factories import at
from sqlalchemy import Engine, select

SignIn = Callable[[Role], Api]

VERSION = {
    "components": [
        {"name": "MS salts", "kind": "basal_medium", "concentration": "4.33", "unit": "g/L"},
        {"name": "BAP", "kind": "cytokinin", "concentration": "3", "unit": "mg/L"},
    ],
    "sucrose_g_per_l": "30",
    "gelling_agent": "Agar",
    "gelling_agent_g_per_l": "7.5",
    "target_ph": "5.8",
}


@pytest.fixture
def api(api_as: SignIn) -> Api:
    return api_as(Role.SUPERVISOR)


@pytest.fixture
def worker_id(api_as: SignIn) -> str:
    worker_id: str = api_as(Role.LAB_MANAGER).post("/workers", {"name": "Asha"})["id"]
    return worker_id


@pytest.fixture
def version(api: Api) -> dict[str, Any]:
    recipe = api.post("/media/recipes", {"name": "MS multiplication"})
    version: dict[str, Any] = api.post(f"/media/recipes/{recipe['id']}/versions", VERSION)
    return version


def fact(hours: float = 0, **values: Any) -> dict[str, Any]:
    return {
        "event_id": str(uuid7()),
        "id": str(uuid7()),
        "occurred_at": at(hours).isoformat(),
        **values,
    }


def batch(version_id: str, worker_id: str, hours: float = 0, **values: Any) -> dict[str, Any]:
    defaults = {
        "recipe_version_id": version_id,
        "prepared_by_worker_id": worker_id,
        "volume_l": "20",
        "measured_ph": "5.75",
        "vessel_count": 400,
    }
    return fact(hours, **(defaults | values))


def cycle(batch_ids: list[str], hours: float = 1, **values: Any) -> dict[str, Any]:
    defaults = {
        "autoclave_location_id": str(uuid7()),
        "media_batch_ids": batch_ids,
        "temperature_c": "121",
        "duration_min": 20,
        "indicator_result": "pass",
    }
    return fact(hours, **(defaults | values))


def test_recipe_versions_count_up(api: Api, version: dict[str, Any]) -> None:
    assert version["version"] == 1
    path = f"/media/recipes/{version['recipe_id']}/versions"
    second = api.post(path, VERSION | {"target_ph": "5.6", "note": "less browning"})
    assert second["version"] == 2
    assert api.get(path) == [version, second]
    api.post(path, VERSION | {"gelling_agent": None}, 422)
    api.post(path, VERSION | {"components": []}, 422)
    api.get(f"/media/recipes/{uuid7()}/versions", 404)


def test_batch_then_autoclave(api: Api, version: dict[str, Any], worker_id: str) -> None:
    bodies = [batch(version["id"], worker_id, hours) for hours in (0, 0.5)]
    first, second = (api.post("/media/batches", body) for body in bodies)
    assert first["warnings"] == ["not_sterilized"]
    assert len(first["code"]) == 8

    run = api.post("/media/sterilization-cycles", cycle([first["id"], second["id"]]))
    assert set(run["media_batch_ids"]) == {first["id"], second["id"]}
    sterile = api.get(f"/media/batches/{first['id']}")
    assert sterile["warnings"] == []
    assert sterile["sterilization_cycle_ids"] == [run["id"]]

    assert [row["id"] for row in api.get("/media/batches")] == [second["id"], first["id"]]
    page = api.get("/media/batches", limit=1, prepared_before=second["prepared_at"])
    assert [row["id"] for row in page] == [first["id"]]
    assert api.get("/media/sterilization-cycles") == [run]


def test_problems_warn_but_never_block(api: Api, version: dict[str, Any], worker_id: str) -> None:
    odd = api.post("/media/batches", batch(version["id"], worker_id, measured_ph="6.4"))
    assert odd["warnings"] == ["not_sterilized", "ph_off_target"]
    lost = api.post("/media/batches", batch(str(uuid7()), worker_id))
    assert "unknown_recipe_version" in lost["warnings"]
    api.post("/media/sterilization-cycles", cycle([odd["id"]], -2, indicator_result="fail"))
    assert api.get(f"/media/batches/{odd['id']}")["warnings"] == [
        "indicator_failed",
        "sterilized_before_prepared",
        "ph_off_target",
    ]
    # Run again, properly: the latest run counts.
    api.post("/media/sterilization-cycles", cycle([odd["id"]], 3))
    assert api.get(f"/media/batches/{odd['id']}")["warnings"] == ["ph_off_target"]


def test_cycle_recorded_before_its_batch(api: Api, version: dict[str, Any], worker_id: str) -> None:
    body = batch(version["id"], worker_id)
    run = api.post("/media/sterilization-cycles", cycle([body["id"]]))
    assert api.post("/media/batches", body)["sterilization_cycle_ids"] == [run["id"]]


def test_resending_is_safe(api: Api, version: dict[str, Any], worker_id: str) -> None:
    body = batch(version["id"], worker_id)
    assert api.post("/media/batches", body) == api.post("/media/batches", body)
    assert len(api.get("/media/batches")) == 1
    conflict = api.post("/media/batches", body | {"vessel_count": 1}, 409)
    assert conflict["detail"] == "event_conflict"


def test_events_say_who_and_how(
    api: Api, version: dict[str, Any], worker_id: str, engine: Engine, org_id: UUID
) -> None:
    body = batch(version["id"], worker_id, source="paper_backfill")
    api.post("/media/batches", body)
    with tenant_session(engine, org_id) as session:
        event = session.execute(select(ProductionEvent)).scalar_one()
        assert str(event.id) == body["event_id"]
        assert event.source == "paper_backfill"
        assert event.occurred_at == at(0)
        assert event.recorded_by == api.user.user_id
        assert str(event.acting_worker_id) == worker_id
    api.post("/media/batches", batch(version["id"], worker_id, source="sensor"), 422)


def test_corrections_need_a_supervisor(
    api: Api, api_as: SignIn, version: dict[str, Any], worker_id: str, engine: Engine, org_id: UUID
) -> None:
    technician = api_as(Role.TECHNICIAN)
    body = batch(version["id"], worker_id, vessel_count=40)
    wrong = technician.post("/media/batches", body)
    api.post("/media/sterilization-cycles", cycle([body["id"]]))
    fix = body | {
        "event_id": str(uuid7()),
        "vessel_count": 400,
        "supersedes_event_id": wrong["event_id"],
    }
    technician.post("/media/batches", fix, 403)
    fixed = api.post("/media/batches", fix)
    assert (fixed["vessel_count"], fixed["code"]) == (400, wrong["code"])
    assert fixed["warnings"] == [], "the autoclave run stays linked"

    void = {"event_id": str(uuid7()), "reason": "never made"}
    technician.post(f"/events/{fixed['event_id']}/void", void, 403)
    api.post(f"/events/{uuid7()}/void", void, 404)
    api.post(f"/events/{fixed['event_id']}/void", void, 204)
    api.get(f"/media/batches/{body['id']}", 404)
    with tenant_session(engine, org_id) as session:
        live = snapshot_projections(session, org_id)
        rebuild_projections(session, org_id)
        assert snapshot_projections(session, org_id) == live
        assert verify_chain(session, org_id).events_checked == 4


def test_who_may_do_what(api_as: SignIn, version: dict[str, Any], worker_id: str) -> None:
    recipes = {Role.OWNER, Role.LAB_MANAGER, Role.SUPERVISOR}
    recorders = recipes | {Role.TECHNICIAN, Role.QA_OFFICER}
    for role in Role:
        api = api_as(role)
        api.post("/media/recipes", {"name": f"R {role}"}, 201 if role in recipes else 403)
        status = 201 if role in recorders else 403
        api.post("/media/batches", batch(version["id"], worker_id), status)
        api.get("/media/batches")


# Labels


def print_labels(api: Api, kind: str, *items: dict[str, Any]) -> bytes:
    response = api.client.post(
        "/labels", json={"format": kind, "items": list(items)}, headers=api.headers
    )
    assert response.status_code == 200, response.text
    content: bytes = response.content
    return content


def test_labels(api: Api, api_as: SignIn, version: dict[str, Any], worker_id: str) -> None:
    manager = api_as(Role.LAB_MANAGER)
    site = manager.post("/sites", {"name": "Main"})
    zone = manager.post("/zones", {"site_id": site["id"], "type": "growth_room", "name": "G"})
    place = {"zone_id": zone["id"]}
    rack = manager.post("/locations", place | {"type": "rack", "name": "Rack 2"})
    shelf = manager.post(
        "/locations", place | {"type": "shelf", "name": "Shelf 3", "parent_id": rack["id"]}
    )
    # 20:00 UTC is already the next day in India.
    made = api.post("/media/batches", batch(version["id"], worker_id, 15.5))

    zpl = print_labels(
        api,
        "zpl",
        {"kind": "media_batch", "id": made["id"], "copies": 2},
        {"kind": "location", "id": shelf["id"]},
        {"kind": "worker", "id": worker_id},
    ).decode()
    assert zpl.count("^XA") == zpl.count("^XZ") == 4
    assert zpl.count(f"FDMA,https://trace.example.com/l/{made['code']}^FS") == 2
    for text in ("MS multiplication v1", "2026-03-03", "Shelf 3", "Rack 2", "Asha"):
        assert f"^FD{text}^FS" in zpl

    pdf = print_labels(api, "pdf", {"kind": "media_batch", "id": made["id"], "copies": 25})
    assert pdf.startswith(b"%PDF")
    missing = {"format": "pdf", "items": [{"kind": "worker", "id": str(uuid7())}]}
    api.post("/labels", missing, 404)
    too_many = {"kind": "worker", "id": worker_id, "copies": 50}
    api.post("/labels", {"format": "pdf", "items": [too_many] * 21}, 422)


def test_label_text_cannot_carry_printer_commands() -> None:
    zpl = render_zpl([Label("ABCD1234", ("a^XZ~JA_5E\\",))], "https://t.example")
    assert zpl.count("^XZ") == 1
    assert "~" not in zpl
    assert "a_5EXZ_7EJA_5F5E_5C" in zpl


def test_labels_leave_out_scripts_the_printer_cannot_draw() -> None:
    label = Label("ABCD1234", ("आशा", "2026-03-03"))
    zpl = render_zpl([label], "https://t.example")
    assert "आशा" not in zpl
    assert "ABCD1234" in zpl
    assert "2026-03-03" in zpl
    assert render_pdf([label], "https://t.example").startswith(b"%PDF")
