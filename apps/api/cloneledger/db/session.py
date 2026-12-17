"""Engine creation and tenant-scoped transactions."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session


def make_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def set_local(session: Session, name: str, value: str) -> None:
    """Set a Postgres setting that ends with the current transaction."""
    session.execute(text("SELECT set_config(:name, :value, true)"), {"name": name, "value": value})


@contextmanager
def tenant_session(engine: Engine, org_id: UUID) -> Iterator[Session]:
    """One transaction that can only see and write rows of `org_id`.

    Commits on success and rolls back on error. The caller must not commit: that would
    end the transaction and with it the tenant scope. `session.info["org_id"]` holds the
    organization.
    """
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.info["org_id"] = org_id
        set_local(session, "app.org_id", str(org_id))
        yield session


def role_bypasses_rls(session: Session) -> bool:
    """True if the connected role ignores row-level security, which the API must never do."""
    return bool(
        session.execute(
            text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).scalar_one()
    )
