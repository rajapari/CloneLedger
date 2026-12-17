-- Runs once, when the local database volume is created. The service connects as this role.
-- It must never be a superuser or have BYPASSRLS, because tenant isolation depends on it.
CREATE ROLE cloneledger_app LOGIN PASSWORD 'cloneledger_app' NOSUPERUSER NOBYPASSRLS;
