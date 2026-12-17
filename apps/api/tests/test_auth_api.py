"""Login, tokens, the permission matrix and the HTTP routes."""

from collections.abc import Iterator
from uuid import UUID

import jwt
import pytest
from cloneledger.auth.policy import ROLE_PERMISSIONS, Permission, is_allowed
from cloneledger.auth.service import Principal, create_user, issue_token
from cloneledger.config import Settings
from cloneledger.db.models import UserAccount
from cloneledger.db.session import tenant_session
from cloneledger.domain.enums import Role
from cloneledger.main import create_app
from factories import lot, record
from fastapi.testclient import TestClient
from sqlalchemy import Engine, update

PASSWORD = "correct horse battery"
P = Permission

# Written out on purpose: a change to the policy must be made in two places.
MATRIX = {
    P.MANAGE_ORGANIZATION: {Role.OWNER},
    P.MANAGE_USERS: {Role.OWNER, Role.LAB_MANAGER},
    P.MANAGE_SETUP: {Role.OWNER, Role.LAB_MANAGER},
    P.RECORD_PRODUCTION: {
        Role.OWNER,
        Role.LAB_MANAGER,
        Role.SUPERVISOR,
        Role.TECHNICIAN,
        Role.QA_OFFICER,
    },
    P.CORRECT_EVENTS: {Role.OWNER, Role.LAB_MANAGER, Role.SUPERVISOR},
    P.RESOLVE_RECONCILIATION: {Role.OWNER, Role.LAB_MANAGER, Role.SUPERVISOR},
    P.MANAGE_QUARANTINE: {Role.OWNER, Role.LAB_MANAGER, Role.SUPERVISOR, Role.QA_OFFICER},
    P.OVERRIDE_GENERATION_CAP: {Role.OWNER, Role.LAB_MANAGER, Role.SUPERVISOR},
    P.VIEW_PRODUCTION: set(Role),
    P.VIEW_WORKER_METRICS: {Role.OWNER, Role.LAB_MANAGER, Role.SUPERVISOR},
    P.VERIFY_AUDIT_CHAIN: {Role.OWNER, Role.LAB_MANAGER, Role.QA_OFFICER, Role.AUDITOR},
    P.MANAGE_ORDERS: {Role.OWNER, Role.LAB_MANAGER, Role.SALES_DISPATCH},
    P.EXPORT_DATA: {Role.OWNER, Role.LAB_MANAGER},
}


@pytest.fixture(scope="module")
def settings(app_url: str) -> Settings:
    return Settings(_env_file=None, environment="test", database_url=app_url)


@pytest.fixture(scope="module")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client


def add_user(engine: Engine, org_id: UUID, role: Role) -> Principal:
    email = f"{role}.{org_id}@example.test"
    with tenant_session(engine, org_id) as session:
        user_id = create_user(session, org_id, email=email, password=PASSWORD, role=role)
    return Principal(user_id, org_id, email, role)


def headers(principal: Principal, settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(principal, settings)}"}


def test_permission_matrix() -> None:
    assert set(MATRIX) == set(Permission)
    assert set(ROLE_PERMISSIONS) == set(Role)
    for permission, roles in MATRIX.items():
        assert {role for role in Role if is_allowed(role, permission)} == roles, permission


def test_login_and_me(client: TestClient, engine: Engine, org_id: UUID) -> None:
    user = add_user(engine, org_id, Role.SUPERVISOR)
    response = client.post(
        "/auth/login", json={"email": f" {user.email.upper()} ", "password": PASSWORD}
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json() == {
        "id": str(user.user_id),
        "org_id": str(org_id),
        "email": user.email,
        "role": "supervisor",
    }


def test_failed_logins_look_the_same(client: TestClient, engine: Engine, org_id: UUID) -> None:
    user = add_user(engine, org_id, Role.OWNER)
    wrong = client.post("/auth/login", json={"email": user.email, "password": "wrong"})
    unknown = client.post("/auth/login", json={"email": "no@example.test", "password": "wrong"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_deactivated_users_are_locked_out(
    client: TestClient, engine: Engine, org_id: UUID, settings: Settings
) -> None:
    user = add_user(engine, org_id, Role.OWNER)
    auth = headers(user, settings)
    assert client.get("/auth/me", headers=auth).status_code == 200
    with tenant_session(engine, org_id) as session:
        session.execute(update(UserAccount).values(is_active=False))
    assert client.get("/auth/me", headers=auth).status_code == 401
    login = client.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert login.status_code == 401


def test_bad_tokens_are_refused(
    client: TestClient, engine: Engine, org_id: UUID, settings: Settings
) -> None:
    user = add_user(engine, org_id, Role.OWNER)
    claims = {"sub": str(user.user_id), "org": str(org_id), "exp": 4_000_000_000}
    secret = settings.jwt_secret.get_secret_value()
    bad = [
        "nonsense",
        jwt.encode(claims, "x" * 40, algorithm="HS256"),
        jwt.encode(claims, None, algorithm="none"),
        jwt.encode(claims | {"exp": 1}, secret, algorithm="HS256"),
        jwt.encode({"sub": claims["sub"], "org": claims["org"]}, secret, algorithm="HS256"),
        jwt.encode(claims | {"org": str(user.user_id)}, secret, algorithm="HS256"),
    ]
    for token in bad:
        response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
    assert client.get("/auth/me").status_code == 401


def test_audit_route(client: TestClient, engine: Engine, org_id: UUID, settings: Settings) -> None:
    with tenant_session(engine, org_id) as session:
        record(session, lot())
    auditor = headers(add_user(engine, org_id, Role.AUDITOR), settings)
    technician = headers(add_user(engine, org_id, Role.TECHNICIAN), settings)
    assert client.get("/audit/chain", headers=auditor).json() == {
        "is_valid": True,
        "events_checked": 1,
        "problem": None,
        "first_bad_seq": None,
    }
    assert client.get("/audit/chain", headers=technician).status_code == 403
    assert client.get("/audit/chain").status_code == 401


def test_health(client: TestClient, admin_url: str) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/health/ready").status_code == 200
    unsafe = Settings(_env_file=None, environment="test", database_url=admin_url)
    with TestClient(create_app(unsafe)) as misconfigured:
        response = misconfigured.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "database_role_bypasses_rls"}


def test_production_needs_a_real_secret() -> None:
    with pytest.raises(ValueError, match="CLONELEDGER_JWT_SECRET"):
        Settings(_env_file=None, environment="production")


def test_short_passwords_are_refused(engine: Engine, org_id: UUID) -> None:
    with tenant_session(engine, org_id) as session, pytest.raises(ValueError, match="at least"):
        create_user(session, org_id, email="a@b.c", password="short", role=Role.OWNER)
