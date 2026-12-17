# 0006: Database tests run on an embedded PostgreSQL by default

**Status:** accepted, 2026-12-17

**Context.** Row-level security, triggers and recursive queries need a real PostgreSQL in tests.
Not every development machine has Docker.

**Decision.** Tests start an embedded PostgreSQL 16 from the `pgserver` package unless
`CLONELEDGER_TEST_DATABASE_URL` is set. CI sets it and uses the TimescaleDB image.

**Consequences.** `uv sync` is enough to run the tests. The embedded server has no TimescaleDB, so
Phase 3 sensor tests will need the container.
