"""Shared fixtures. Database tests run on a real PostgreSQL.

By default an embedded server is started, so no Docker is needed. Set
CLONELEDGER_TEST_DATABASE_URL to a superuser connection to use another server; a temporary
database is created in it and dropped afterwards.
"""

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from api_helpers import Api, add_user, headers
from cloneledger.auth.service import create_organization
from cloneledger.config import Settings
from cloneledger.db.session import make_engine, tenant_session
from cloneledger.domain.enums import Role
from cloneledger.main import create_app
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).parent
APP_PASSWORD = "cloneledger_app"  # noqa: S105


@pytest.fixture(scope="session")
def server_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    if url := os.environ.get("CLONELEDGER_TEST_DATABASE_URL"):
        yield url
        return
    from pgserver.postgres_server import get_server

    server = get_server(tmp_path_factory.mktemp("postgres"))
    yield server.get_uri().replace("postgresql://", "postgresql+psycopg://")
    server.cleanup()


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config(ROOT / "apps" / "api" / "alembic.ini")


@pytest.fixture(scope="session")
def admin_url(server_url: str, alembic_config: Config) -> Iterator[str]:
    name = f"cloneledger_test_{uuid4().hex[:12]}"
    server = create_engine(server_url, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
    url = make_url(server_url).set(database=name).render_as_string(hide_password=False)
    alembic_config.attributes["url"] = url
    command.upgrade(alembic_config, "head")
    with server.connect() as connection:
        connection.execute(text(f"ALTER ROLE cloneledger_app LOGIN PASSWORD '{APP_PASSWORD}'"))
    yield url
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
    server.dispose()


@pytest.fixture(scope="session")
def app_url(admin_url: str) -> str:
    """The connection of the service: a role without any way around row-level security."""
    url = make_url(admin_url).set(username="cloneledger_app", password=APP_PASSWORD)
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine(app_url: str) -> Iterator[Engine]:
    engine = make_engine(app_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def admin_engine(admin_url: str) -> Iterator[Engine]:
    engine = make_engine(admin_url)
    yield engine
    engine.dispose()


@pytest.fixture
def org_id(engine: Engine) -> UUID:
    """A fresh organization. Tests never share data, so nothing needs cleaning up."""
    return create_organization(engine, "Test lab")


@pytest.fixture
def session(engine: Engine, org_id: UUID) -> Iterator[Session]:
    with tenant_session(engine, org_id) as session:
        yield session


# HTTP


@pytest.fixture(scope="session")
def settings(app_url: str) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=app_url,
        trace_base_url="https://trace.example.com/",
    )


@pytest.fixture(scope="session")
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def api_as(
    client: TestClient, settings: Settings, engine: Engine, org_id: UUID
) -> Callable[[Role], Api]:
    """Sign in to a fresh organization with the given role."""

    def sign_in(role: Role) -> Api:
        user = add_user(engine, org_id, role)
        return Api(client, headers(user, settings), user)

    return sign_in
