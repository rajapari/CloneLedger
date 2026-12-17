"""Tenant isolation, checked on the database itself."""

from uuid import UUID

import pytest
from cloneledger.auth.service import create_organization, create_user, create_worker
from cloneledger.db.models import (
    Base,
    Crop,
    Genotype,
    Location,
    MotherStock,
    Organization,
    Protocol,
    ProtocolStage,
    Recipe,
    RecipeVersion,
    Site,
    Worker,
    Zone,
)
from cloneledger.db.session import role_bypasses_rls, set_local, tenant_session
from cloneledger.domain.enums import Role
from cloneledger.events import schemas as ev
from cloneledger.ids import uuid7
from factories import lot, record
from sqlalchemy import Engine, Table, insert, inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_events import record_all

TABLES = list(Base.metadata.tables.values())


def add_setup(session: Session, org_id: UUID) -> None:
    """One row in every reference table."""

    def add(model: type[Base], **values: object) -> UUID:
        row_id = uuid7()
        session.add(model(org_id=org_id, id=row_id, **values))
        session.flush()
        return row_id

    site = add(Site, name="Main", timezone="Asia/Kolkata")
    zone = add(Zone, name="Growth", site_id=site, type="growth_room")
    add(Location, name="Room 1", zone_id=zone, type="room", code="00000001")
    crop = add(Crop, name="Banana")
    genotype = add(Genotype, name="Grand Naine", crop_id=crop)
    add(MotherStock, name="GN-01", genotype_id=genotype, code="00000002")
    recipe = add(Recipe, name="MS multiplication")
    add(
        RecipeVersion,
        recipe_id=recipe,
        version=1,
        components=[],
        sucrose_g_per_l=30,
        target_ph=5,
        created_by=uuid7(),
    )
    protocol = add(Protocol, name="Standard", genotype_id=genotype)
    session.add(
        ProtocolStage(
            org_id=org_id,
            protocol_id=protocol,
            position=1,
            stage="multiplication",
            expected_days=28,
            generation_preserving=False,
        )
    )
    session.flush()


@pytest.fixture(scope="module")
def filled_org(engine: Engine) -> UUID:
    """An organization with at least one row in every table."""
    org_id = create_organization(engine, "Other lab")
    with tenant_session(engine, org_id) as session:
        worker_id = create_worker(session, org_id, "Asha")
        create_user(
            session,
            org_id,
            email=f"{org_id}@example.test",
            password="correct horse battery",
            role=Role.OWNER,
            worker_id=worker_id,
        )
        add_setup(session, org_id)
        record_all(session)
        record(session, ev.LotMoved(lot_id=uuid7(), to_location_id=uuid7()))
    return org_id


def rows_of(session: Session, table: Table, org_id: UUID) -> int:
    column = table.c.id if table.name == "organization" else table.c.org_id
    return len(session.execute(select(column).where(column == org_id)).all())


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_cross_tenant_reads_return_nothing(
    engine: Engine, filled_org: UUID, org_id: UUID, table: Table
) -> None:
    with tenant_session(engine, filled_org) as session:
        assert rows_of(session, table, filled_org) > 0, "the fixture must fill every table"
    with tenant_session(engine, org_id) as session:
        assert rows_of(session, table, filled_org) == 0
    with Session(engine) as session:
        assert rows_of(session, table, filled_org) == 0, "visible without any tenant set"


def test_every_table_in_the_database_is_isolated(admin_engine: Engine) -> None:
    """Catches a new table whose migration forgot row-level security."""
    with admin_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT relname, relrowsecurity AND relforcerowsecurity AS isolated "
                "FROM pg_class WHERE relkind IN ('r', 'p') "
                "AND relnamespace = 'public'::regnamespace AND relname <> 'alembic_version'"
            )
        ).all()
        columns = {
            row.relname: {c["name"] for c in inspect(connection).get_columns(row.relname)}
            for row in rows
        }
    assert {row.relname for row in rows} == set(Base.metadata.tables)
    assert [row.relname for row in rows if not row.isolated] == []
    assert [name for name, names in columns.items() if "org_id" not in names] == ["organization"]


def test_writes_into_another_tenant_fail(engine: Engine, filled_org: UUID, org_id: UUID) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(engine, org_id) as session,
    ):
        session.execute(
            insert(Worker).values(org_id=filled_org, id=uuid7(), name="x", badge_code="00000000")
        )
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(engine, org_id) as session,
    ):
        session.execute(insert(Organization).values(id=uuid7(), name="x"))


def test_tenants_may_use_the_same_ids(engine: Engine, org_id: UUID) -> None:
    other = create_organization(engine, "Second lab")
    shared = lot()
    event_id = uuid7()
    for org in (org_id, other):
        with tenant_session(engine, org) as session:
            record(session, shared, id=event_id)


def test_tenant_scope_ends_with_the_transaction(engine: Engine, org_id: UUID) -> None:
    with engine.connect() as connection, Session(connection) as session:
        with session.begin():
            set_local(session, "app.org_id", str(org_id))
            assert session.execute(select(Organization.id)).scalars().all() == [org_id]
        with session.begin():
            assert session.execute(select(Organization.id)).scalars().all() == []


def test_login_lookup_opens_one_account_only(engine: Engine, filled_org: UUID) -> None:
    with Session(engine) as session, session.begin():
        set_local(session, "app.login_email", f"{filled_org}@example.test")
        emails = session.execute(text("SELECT email FROM user_account")).scalars().all()
        assert emails == [f"{filled_org}@example.test"]
        assert session.execute(select(Worker.id)).all() == []
        changed = session.execute(text("UPDATE user_account SET role = 'owner' RETURNING 1"))
        assert changed.all() == [], "the login lookup must be read-only"


def test_references_cannot_cross_tenants(engine: Engine, filled_org: UUID, org_id: UUID) -> None:
    with tenant_session(engine, filled_org) as session:
        foreign_crop = session.execute(select(Crop.id)).scalar_one()
    with (
        pytest.raises(DBAPIError, match="foreign key"),
        tenant_session(engine, org_id) as session,
    ):
        session.add(Genotype(org_id=org_id, id=uuid7(), name="x", crop_id=foreign_crop))


@pytest.mark.parametrize(
    "statement",
    ["UPDATE recipe_version SET target_ph = 1", "UPDATE protocol_stage SET expected_days = 1"],
)
def test_recipe_versions_and_stages_never_change(
    engine: Engine, filled_org: UUID, statement: str
) -> None:
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        tenant_session(engine, filled_org) as session,
    ):
        session.execute(text(statement))


def test_service_role_is_subject_to_rls(engine: Engine, admin_engine: Engine) -> None:
    with Session(engine) as session:
        assert not role_bypasses_rls(session)
    with Session(admin_engine) as session:
        assert role_bypasses_rls(session)
