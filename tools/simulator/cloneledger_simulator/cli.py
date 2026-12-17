"""`cloneledger-simulate`: create an organization and fill it with a simulated lab."""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence

from cloneledger.auth.service import create_organization
from cloneledger.config import get_settings
from cloneledger.db.session import make_engine, tenant_session

from cloneledger_simulator.lab import LabConfig, simulate
from cloneledger_simulator.load import load_lab


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cloneledger-simulate")
    parser.add_argument("--name", default="Simulated lab")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true", help="only print the event counts")
    args = parser.parse_args(argv)

    lab = simulate(LabConfig(seed=args.seed, days=args.days))
    for event_type, count in Counter(e.payload.event_type for e in lab.events).most_common():
        print(f"{count:6} {event_type}")
    if args.dry_run:
        return 0
    engine = make_engine(get_settings().database_url)
    org_id = create_organization(engine, args.name)
    with tenant_session(engine, org_id) as session:
        loaded = load_lab(session, org_id, lab)
    print(f"loaded {loaded} events into organization {org_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
