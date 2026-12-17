# CLAUDE.md: working rules for CloneLedger

CloneLedger is a lineage tracking and analytics platform for plant tissue culture labs and their hardening, greenhouse and nursery operations. The full design is in `docs/ARCHITECTURE.md`. Read sections 1 to 3 of it before you change domain code.

## Product rules you must not break
1. Never add a step to the lab's workflow. Each screen replaces a register or checkpoint the lab already has.
2. No device use inside the laminar flow hood. Capture happens before and after a transfer session.
3. Offline-first. No production action may need a network round trip.
4. Lot level by default. Every feature must work without vessel-level data.
5. Paper backfill is valid input (`source = paper_backfill`).
6. Production facts are append-only events. Correct with a new event; never update or delete in place.
7. Sync conflicts become supervisor reconciliation tasks. Never drop or block a production record.
8. Per-worker metrics use partial pooling, minimum sample sizes and intervals, and are visible only to supervisors and above.
9. Sensor and vendor code lives only in `apps/api/cloneledger/adapters/`.

## Stack
- Backend: Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, Alembic, PostgreSQL 16+ with TimescaleDB.
- Jobs and analytics: Postgres-backed queue, `apps/worker`.
- Web: React, TypeScript, Vite, TanStack Query. Mobile: Expo (React Native), expo-sqlite.
- TypeScript clients are generated from OpenAPI into `packages/api-client`. Never hand-edit them.

## Conventions
- Domain logic in `apps/api/cloneledger/domain/` is pure (no I/O) and is where invariants live.
- Every tenant table has `org_id` and a row-level security policy. Add a cross-tenant test for each new table.
- IDs are UUIDv7. Label codes are 8-character Crockford base32.
- Store both `occurred_at` (lab time) and `recorded_at` (server time). Analytics use `occurred_at`.
- Use the glossary names in section 3.1 of the architecture in code, tables and UI strings.
- All UI strings go through i18n resource files (en, hi, ta).
- A new event type needs: a schema, a projection handler, a round-trip test and a rebuild test.
- Every analytics model needs a parameter-recovery test on simulator data before it ships.

## Commands
- `make up`: start the local stack (Docker Compose).
- `make test`: run all tests. `make test-api`, `make test-web`, `make test-mobile` for one app.
- `make lint` and `make typecheck` must pass before a commit.
- `make migrate` applies migrations; `make rebuild-projections` regenerates projections from events.
(Create these Make targets in Phase 0.)

## Decisions
Record any design decision the architecture does not cover as an ADR in `docs/adr/NNNN-title.md` (context, decision, consequences). Keep ADRs short.

## Current phase
Phase 1, Core loop. Build in the order of section 6.1 of `docs/ARCHITECTURE.md`.
Done: setup, media kitchen, mother stock and transfer room API.
Next: growth room (shelf placement, inspection rounds, quarantine).
