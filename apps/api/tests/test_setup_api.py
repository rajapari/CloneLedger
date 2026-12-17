from collections.abc import Callable
from typing import Any

import pytest
from api_helpers import PASSWORD, Api
from cloneledger.domain.enums import Role
from cloneledger.ids import normalize_label_code, uuid7

SignIn = Callable[[Role], Api]


@pytest.fixture
def api(api_as: SignIn) -> Api:
    return api_as(Role.LAB_MANAGER)


def add_zone(api: Api, name: str = "Transfer") -> dict[str, Any]:
    site = api.post("/sites", {"name": f"Site of {name}"})
    zone: dict[str, Any] = api.post(
        "/zones", {"site_id": site["id"], "type": "transfer_room", "name": name}
    )
    return zone


def test_building_a_lab(api: Api) -> None:
    zone = add_zone(api)
    place = {"zone_id": zone["id"]}
    room = api.post("/locations", place | {"type": "room", "name": " Room 1 "})
    hood = api.post("/locations", place | {"type": "hood", "name": "H1", "parent_id": room["id"]})
    assert room["name"] == "Room 1"
    assert normalize_label_code(hood["code"]) == hood["code"]
    assert [row["id"] for row in api.get("/locations", type="hood")] == [hood["id"]]
    assert len(api.get("/locations", zone_id=zone["id"])) == 2
    assert api.get("/zones", site_id=str(uuid7())) == []


def test_location_placement_is_checked(api: Api) -> None:
    zone, other = add_zone(api), add_zone(api, "Other")
    room = api.post("/locations", {"zone_id": zone["id"], "type": "room", "name": "R"})

    def refused(zone_id: str, kind: str, parent: str | None) -> str:
        body = {"zone_id": zone_id, "type": kind, "name": "x", "parent_id": parent}
        detail: str = api.post("/locations", body, 422)["detail"]
        return detail

    assert refused(zone["id"], "position", room["id"]) == "invalid_parent_type"
    assert refused(other["id"], "rack", room["id"]) == "parent_not_in_zone"
    assert refused(zone["id"], "rack", str(uuid7())) == "parent_not_in_zone"
    assert refused(str(uuid7()), "room", None) == "unknown_reference"


def test_names_are_unique_in_their_place(api: Api) -> None:
    zone = add_zone(api)
    room = {"zone_id": zone["id"], "type": "room", "name": "R"}
    api.post("/locations", room)
    assert api.post("/locations", room, 409) == {"detail": "already_exists"}


def test_switching_off_and_renaming(api: Api) -> None:
    crop = api.post("/crops", {"name": "Banana", "scientific_name": "Musa"})
    edited = api.patch(f"/crops/{crop['id']}", {"is_active": False, "name": "केला"})
    assert edited == crop | {"is_active": False, "name": "केला"}
    assert api.get("/crops") == [edited]
    api.patch(f"/crops/{uuid7()}", {"is_active": False}, 404)


def test_protocol_stages(api: Api) -> None:
    crop = api.post("/crops", {"name": "Banana"})
    genotype = api.post("/genotypes", {"crop_id": crop["id"], "name": "Grand Naine"})
    body: dict[str, Any] = {
        "genotype_id": genotype["id"],
        "name": "Standard",
        "max_generation": 8,
        "stages": [
            {"stage": "initiation", "expected_days": 30},
            {"stage": "multiplication", "expected_days": 28},
            {"stage": "rooting", "expected_days": 21, "generation_preserving": False},
        ],
    }
    protocol = api.post("/protocols", body)
    assert [stage["stage"] for stage in protocol["stages"]] == [
        "initiation",
        "multiplication",
        "rooting",
    ]
    assert [s["generation_preserving"] for s in protocol["stages"]] == [True, False, False]
    assert api.get("/protocols", genotype_id=genotype["id"]) == [protocol]
    assert api.patch(f"/protocols/{protocol['id']}", {"name": "Old"})["stages"]

    api.post("/protocols", body | {"stages": []}, 422)
    api.post("/protocols", body | {"stages": body["stages"][:1] * 2}, 422)
    unknown = body["stages"][0] | {"recipe_version_id": str(uuid7())}
    refused = api.post("/protocols", body | {"name": "B", "stages": [unknown]}, 422)
    assert refused == {"detail": "unknown_reference"}
    assert len(api.get("/protocols")) == 1, "a refused protocol leaves nothing behind"


def test_bad_input_is_refused(api: Api) -> None:
    for body in ({"name": "  "}, {"name": "a\x00b"}, {"name": "x", "timezone": "Mars/Base"}, {}):
        api.post("/sites", body, 422)
    api.post("/crops", {"name": "x", "colour": "green"}, 422)


def test_workers(api: Api) -> None:
    worker = api.post("/workers", {"name": "Asha"})
    assert len(worker["badge_code"]) == 8
    assert api.patch(f"/workers/{worker['id']}", {"is_active": False})["is_active"] is False


def test_who_may_change_the_setup(api_as: SignIn) -> None:
    for role in Role:
        status = 201 if role in (Role.OWNER, Role.LAB_MANAGER) else 403
        api = api_as(role)
        api.post("/crops", {"name": f"Crop {role}"}, status)
        api.get("/crops")


def test_users(api: Api, api_as: SignIn) -> None:
    body = {"email": "Meena@Example.com", "password": PASSWORD, "role": "supervisor"}
    body["email"] = f"{uuid7()}@Example.com"
    user = api.post("/users", body)
    assert user["email"] == body["email"].lower()
    assert "password_hash" not in user
    assert api.post("/users", body, 409) == {"detail": "already_exists"}
    login = {"email": body["email"], "password": "a different secret"}
    api.patch(f"/users/{user['id']}", {"password": login["password"], "role": "qa_officer"})
    assert api.client.post("/auth/login", json=login).status_code == 200
    api.post("/users", body | {"password": "short"}, 422)
    api_as(Role.SUPERVISOR).get("/users", 403)


def test_access_cannot_be_escalated_or_lost(api: Api, api_as: SignIn) -> None:
    owner = api_as(Role.OWNER)
    new_owner = {"email": f"{uuid7()}@example.com", "password": PASSWORD, "role": "owner"}
    assert api.post("/users", new_owner, 403) == {"detail": "owner_required"}
    api.patch(f"/users/{owner.user.user_id}", {"is_active": False}, 403)
    api.patch(f"/users/{owner.user.user_id}", {"password": PASSWORD}, 403)
    api.patch(f"/users/{api.user.user_id}", {"role": "owner"}, 403)
    api.patch(f"/users/{api.user.user_id}", {"role": "technician"}, 409)
    owner.patch(f"/users/{owner.user.user_id}", {"is_active": False}, 409)
    owner.post("/users", new_owner)


def test_other_organizations_stay_invisible(
    api: Api, client: Any, settings: Any, engine: Any
) -> None:
    from api_helpers import add_user, headers
    from cloneledger.auth.service import create_organization

    crop = api.post("/crops", {"name": "Banana"})
    stranger = add_user(engine, create_organization(engine, "Rival"), Role.OWNER)
    rival = Api(client, headers(stranger, settings), stranger)
    assert rival.get("/crops") == []
    rival.patch(f"/crops/{crop['id']}", {"name": "stolen"}, 404)
    rival.patch(f"/users/{api.user.user_id}", {"is_active": False}, 404)
    rival.post("/genotypes", {"crop_id": crop["id"], "name": "x"}, 422)
