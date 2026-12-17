"""Alembic environment. Runs on the admin connection, because it creates policies."""

from alembic import context
from cloneledger.config import get_settings
from cloneledger.db.models import Base
from cloneledger.db.session import make_engine


def run() -> None:
    # Tests pass their own URL through the Alembic config.
    url = context.config.attributes.get("url") or get_settings().admin_database_url
    engine = make_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection, target_metadata=Base.metadata, compare_server_default=True
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline migrations are not supported")
run()
