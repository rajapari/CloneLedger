"""SQL that every migration adding a tenant table must run.

Migrations import these helpers. Do not change what an existing helper emits: released
migrations depend on it. Add a new one instead.
"""

APP_ROLE = "cloneledger_app"

# NULLIF: after a transaction that used SET LOCAL, the setting is '' and not NULL.
_CURRENT_ORG = "NULLIF(current_setting('app.org_id', true), '')::uuid"


def ensure_app_role() -> str:
    """Create the role without login if the deployment has not created it already."""
    return f"""
    DO $$ BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS;
        END IF;
    END $$
    """


def isolate_tenants(table: str, *, org_column: str = "org_id") -> list[str]:
    """Limit a table to the rows of the organization in `app.org_id`.

    FORCE applies the policy to the table owner too. Without the setting no row is visible.
    """
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({org_column} = {_CURRENT_ORG}) WITH CHECK ({org_column} = {_CURRENT_ORG})",
    ]


def grant(table: str, privileges: str) -> str:
    return f"GRANT {privileges} ON {table} TO {APP_ROLE}"
