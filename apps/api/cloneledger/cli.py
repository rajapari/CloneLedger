"""Operator commands: `cloneledger <command>`."""

import argparse
import getpass
import os
import sys
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from cloneledger.auth.service import create_organization, create_user
from cloneledger.config import get_settings
from cloneledger.db.models import Organization
from cloneledger.db.session import make_engine, tenant_session
from cloneledger.domain.enums import Role
from cloneledger.events.projections import snapshot_projections
from cloneledger.events.store import rebuild_projections, verify_chain


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cloneledger")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-org", help="create an organization and its owner")
    create.add_argument("name")
    create.add_argument("--owner-email", required=True)
    for name, text in (
        ("rebuild-projections", "regenerate the projection tables from events"),
        ("verify-chain", "check the hash chain of the event log"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--org", type=UUID, help="one organization; default is all")
        if name == "rebuild-projections":
            command.add_argument(
                "--check",
                action="store_true",
                help="change nothing; fail if a rebuild would differ from the live tables",
            )
    args = parser.parse_args(argv)

    engine = make_engine(get_settings().database_url)
    if args.command == "create-org":
        return _create_org(engine, args.name, args.owner_email)
    org_ids = [args.org] if args.org else _all_org_ids()
    if args.command == "rebuild-projections":
        return _check_rebuild(engine, org_ids) if args.check else _rebuild(engine, org_ids)
    return _verify(engine, org_ids)


def _create_org(engine: Engine, name: str, owner_email: str) -> int:
    # Not a command-line option: those end up in the shell history.
    password = os.environ.get("CLONELEDGER_OWNER_PASSWORD") or getpass.getpass("Owner password: ")
    org_id = create_organization(engine, name)
    with tenant_session(engine, org_id) as session:
        create_user(session, org_id, email=owner_email, password=password, role=Role.OWNER)
    print(org_id)
    return 0


def _all_org_ids() -> list[UUID]:
    """Row-level security hides other organizations, so this needs the admin connection."""
    with Session(make_engine(get_settings().admin_database_url)) as session:
        return list(session.execute(select(Organization.id).order_by(Organization.id)).scalars())


def _rebuild(engine: Engine, org_ids: list[UUID]) -> int:
    for org_id in org_ids:
        with tenant_session(engine, org_id) as session:
            applied = rebuild_projections(session, org_id)
        print(f"{org_id}: rebuilt from {applied} events")
    return 0


def _check_rebuild(engine: Engine, org_ids: list[UUID]) -> int:
    failed = False
    for org_id in org_ids:
        with tenant_session(engine, org_id) as session:
            live = snapshot_projections(session, org_id)
            savepoint = session.begin_nested()
            applied = rebuild_projections(session, org_id)
            rebuilt = snapshot_projections(session, org_id)
            savepoint.rollback()
        different = [table for table, rows in live.items() if rows != rebuilt[table]]
        if different:
            failed = True
            print(f"{org_id}: rebuild differs in {', '.join(different)}", file=sys.stderr)
        else:
            print(f"{org_id}: {applied} events reproduce the live tables")
    return 1 if failed else 0


def _verify(engine: Engine, org_ids: list[UUID]) -> int:
    failed = False
    for org_id in org_ids:
        with tenant_session(engine, org_id) as session:
            report = verify_chain(session, org_id)
        if report.is_valid:
            print(f"{org_id}: {report.events_checked} events, chain is valid")
        else:
            failed = True
            print(f"{org_id}: {report.problem} at event {report.first_bad_seq}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
