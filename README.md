# CloneLedger

Lineage tracking and analytics for plant tissue culture labs and the hardening, greenhouse and
nursery operations they feed. The design is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and
decisions made since are in [docs/adr](docs/adr).

**Status:** Phase 1 (core loop) has started. There is no user interface yet. What exists:

- the append-only event log with a hash chain, corrections, and projections that can be rebuilt
- domain rules for lots, sessions, lineage, media and observations
- organizations, users, workers and row-level security, with email login
- an API for setup (sites, locations, crops, protocols, workers, logins), mother stock, the media
  kitchen (recipes, media batches, autoclave cycles) and the transfer room (lots, sessions,
  lineage, supervisor review), with QR labels as PDF or ZPL
- a lab simulator that generates a month of sessions and inspections with known causes

## Getting started

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 if it is missing.

```
uv sync
uv run pytest        # starts its own embedded PostgreSQL
```

For the full stack you also need Docker and Make:

```
make up              # PostgreSQL with TimescaleDB, object storage, Mosquitto, migrations, API
make simulate        # fill an organization with a simulated month
```

The API documentation is then at http://localhost:8000/docs. Create a login with:

```
uv run cloneledger create-org "My lab" --owner-email owner@example.com
```

On Windows without Make, run the commands behind each target in the [Makefile](Makefile) directly.

## Layout

| Path | Content |
|---|---|
| `apps/api/cloneledger/domain` | Pure domain rules, no I/O |
| `apps/api/cloneledger/events` | Event schemas, hash chain, projection handlers |
| `apps/api/cloneledger/db` | Tables, migrations, lineage queries, tenant sessions |
| `tools/simulator` | Synthetic lab generator |
| `infra` | Local Docker Compose stack |
| `apps/worker`, `apps/web`, `apps/mobile`, `packages/api-client` | Start in Phase 1 |

## Adding an event type

1. Add the payload to `events/schemas.py` and a handler to `events/projections.py`.
2. Add a sample to `SAMPLES` in `apps/api/tests/test_events.py`. The round-trip and rebuild tests
   use it, and fail while a type has no sample or handler.
