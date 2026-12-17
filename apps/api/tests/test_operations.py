"""Migrations and operator commands."""

from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from cloneledger import cli
from cloneledger.config import get_settings
from cloneledger.db.models import LotRow
from cloneledger.db.session import tenant_session
from factories import lot, record
from sqlalchemy import Engine, update


@pytest.fixture
def cli_env(monkeypatch: pytest.MonkeyPatch, app_url: str, admin_url: str) -> None:
    monkeypatch.setenv("CLONELEDGER_DATABASE_URL", app_url)
    monkeypatch.setenv("CLONELEDGER_ADMIN_DATABASE_URL", admin_url)
    monkeypatch.setenv("CLONELEDGER_OWNER_PASSWORD", "correct horse battery")
    get_settings.cache_clear()


def test_models_and_migrations_agree(admin_url: str, alembic_config: Config) -> None:
    command.check(alembic_config)


@pytest.mark.usefixtures("cli_env")
def test_commands(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["create-org", "CLI lab", "--owner-email", "owner@cli.test"]) == 0
    org_id = UUID(capsys.readouterr().out.strip())
    with tenant_session(engine, org_id) as session:
        record(session, lot())
    org = ["--org", str(org_id)]
    assert cli.main(["verify-chain", *org]) == 0
    assert cli.main(["rebuild-projections", "--check", *org]) == 0

    with tenant_session(engine, org_id) as session:
        session.execute(update(LotRow).values(generation=99))
    assert cli.main(["rebuild-projections", "--check", *org]) == 1
    assert "differs in lot" in capsys.readouterr().err
    assert cli.main(["rebuild-projections", *org]) == 0
    assert cli.main(["rebuild-projections", "--check", *org]) == 0


@pytest.mark.usefixtures("cli_env", "org_id")
def test_commands_cover_all_organizations(org_id: UUID, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["verify-chain"])
    assert str(org_id) in capsys.readouterr().out
