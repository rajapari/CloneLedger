"""Foundations: accounts, event log, projections and row-level security."""

import sqlalchemy as sa
from alembic import op
from cloneledger.db.security import ensure_app_role, grant, isolate_tenants
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_PROJECTIONS = (
    "sterilization_cycle",
    "media_batch",
    "lot",
    "lot_counts",
    "lot_edge",
    "transfer_session",
    "session_input",
    "session_multiplication",
    "observation",
    "observation_finding",
    "discard",
    "lot_move",
    "quarantine",
    "quarantine_lot",
    "reconciliation_task",
)


def upgrade() -> None:
    op.create_table(
        "organization",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organization")),
    )
    op.create_table(
        "discard",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("units", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_discard_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_discard")),
    )
    op.create_index(op.f("ix_discard_org_id_lot_id"), "discard", ["org_id", "lot_id"], unique=False)
    op.create_table(
        "event_chain_head",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_event_chain_head_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", name=op.f("pk_event_chain_head")),
    )
    op.create_table(
        "lot",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=8), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("genotype_id", sa.Uuid(), nullable=False),
        sa.Column("mother_stock_id", sa.Uuid(), nullable=True),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("media_batch_id", sa.Uuid(), nullable=True),
        sa.Column("vessel_count", sa.BigInteger(), nullable=False),
        sa.Column("created_session_id", sa.Uuid(), nullable=True),
        sa.Column("created_event_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("is_quarantined", sa.Boolean(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_lot_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_lot")),
    )
    op.create_index(op.f("ix_lot_org_id_code"), "lot", ["org_id", "code"], unique=False)
    op.create_index(
        op.f("ix_lot_org_id_created_session_id"),
        "lot",
        ["org_id", "created_session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_lot_org_id_media_batch_id"), "lot", ["org_id", "media_batch_id"], unique=False
    )
    op.create_index(
        op.f("ix_lot_org_id_status_stage"), "lot", ["org_id", "status", "stage"], unique=False
    )
    op.create_table(
        "lot_counts",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("units_created", sa.BigInteger(), nullable=False),
        sa.Column("units_consumed", sa.BigInteger(), nullable=False),
        sa.Column("units_discarded", sa.BigInteger(), nullable=False),
        sa.Column("units_dispatched", sa.BigInteger(), nullable=False),
        sa.Column("units_current", sa.BigInteger(), nullable=False),
        sa.Column("units_shortfall", sa.BigInteger(), nullable=False),
        sa.Column("last_use_event_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "units_current - units_shortfall = units_created - units_consumed - units_discarded - units_dispatched",
            name=op.f("ck_lot_counts_count_conservation"),
        ),
        sa.CheckConstraint(
            "units_current >= 0 AND units_shortfall >= 0 AND (units_current = 0 OR units_shortfall = 0)",
            name=op.f("ck_lot_counts_never_negative"),
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_lot_counts_org_id")),
        sa.PrimaryKeyConstraint("org_id", "lot_id", name=op.f("pk_lot_counts")),
    )
    op.create_table(
        "lot_edge",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("parent_lot_id", sa.Uuid(), nullable=False),
        sa.Column("child_lot_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("parent_lot_id <> child_lot_id", name=op.f("ck_lot_edge_no_self_edge")),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_lot_edge_org_id")),
        sa.PrimaryKeyConstraint(
            "org_id", "parent_lot_id", "child_lot_id", name=op.f("pk_lot_edge")
        ),
    )
    op.create_index(
        op.f("ix_lot_edge_org_id_child_lot_id"),
        "lot_edge",
        ["org_id", "child_lot_id"],
        unique=False,
    )
    op.create_table(
        "lot_move",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("to_location_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_lot_move_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_lot_move")),
    )
    op.create_index(
        op.f("ix_lot_move_org_id_lot_id_occurred_at"),
        "lot_move",
        ["org_id", "lot_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "media_batch",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=8), nullable=False),
        sa.Column("recipe_version_id", sa.Uuid(), nullable=False),
        sa.Column("prepared_by_worker_id", sa.Uuid(), nullable=False),
        sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("volume_l", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("measured_ph", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("measured_ec", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("vessel_count", sa.BigInteger(), nullable=False),
        sa.Column("sterilization_cycle_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_media_batch_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_media_batch")),
    )
    op.create_index(
        op.f("ix_media_batch_org_id_code"), "media_batch", ["org_id", "code"], unique=False
    )
    op.create_index(
        op.f("ix_media_batch_org_id_sterilization_cycle_id"),
        "media_batch",
        ["org_id", "sterilization_cycle_id"],
        unique=False,
    )
    op.create_table(
        "observation",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("units_inspected", sa.BigInteger(), nullable=False),
        sa.Column("document_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_observation_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_observation")),
    )
    op.create_index(
        op.f("ix_observation_org_id_lot_id_occurred_at"),
        "observation",
        ["org_id", "lot_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "observation_finding",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("observation_id", sa.Uuid(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("units", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_observation_finding_org_id")
        ),
        sa.PrimaryKeyConstraint(
            "org_id", "observation_id", "result", name=op.f("pk_observation_finding")
        ),
    )
    op.create_table(
        "production_event",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("acting_worker_id", sa.Uuid(), nullable=True),
        sa.Column("device_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("supersedes_event_id", sa.Uuid(), nullable=True),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "supersedes_event_id"],
            ["production_event.org_id", "production_event.id"],
            name=op.f("fk_production_event_org_id_supersedes_event_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_production_event_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_production_event")),
        sa.UniqueConstraint("org_id", "seq", name=op.f("uq_production_event_org_id_seq")),
        sa.UniqueConstraint(
            "org_id",
            "supersedes_event_id",
            name=op.f("uq_production_event_org_id_supersedes_event_id"),
        ),
    )
    op.create_index(
        op.f("ix_production_event_org_id_type_occurred_at"),
        "production_event",
        ["org_id", "type", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "quarantine",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_quarantine_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_quarantine")),
    )
    op.create_table(
        "quarantine_lot",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("quarantine_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_quarantine_lot_org_id")
        ),
        sa.PrimaryKeyConstraint(
            "org_id", "quarantine_id", "lot_id", name=op.f("pk_quarantine_lot")
        ),
    )
    op.create_index(
        op.f("ix_quarantine_lot_org_id_lot_id"),
        "quarantine_lot",
        ["org_id", "lot_id"],
        unique=False,
    )
    op.create_table(
        "reconciliation_task",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=True),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("conflicting_event_id", sa.Uuid(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_reconciliation_task_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_reconciliation_task")),
    )
    op.create_index(
        op.f("ix_reconciliation_task_org_id_lot_id"),
        "reconciliation_task",
        ["org_id", "lot_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_reconciliation_task_org_id_status"),
        "reconciliation_task",
        ["org_id", "status"],
        unique=False,
    )
    op.create_table(
        "session_input",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("units_consumed", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_session_input_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "session_id", "lot_id", name=op.f("pk_session_input")),
    )
    op.create_index(
        op.f("ix_session_input_org_id_lot_id"), "session_input", ["org_id", "lot_id"], unique=False
    )
    op.create_table(
        "session_multiplication",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("genotype_id", sa.Uuid(), nullable=False),
        sa.Column("rate", sa.Numeric(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_session_multiplication_org_id")
        ),
        sa.PrimaryKeyConstraint(
            "org_id", "session_id", "genotype_id", name=op.f("pk_session_multiplication")
        ),
    )
    op.create_table(
        "sterilization_cycle",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("autoclave_location_id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("temperature_c", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("duration_min", sa.BigInteger(), nullable=False),
        sa.Column("indicator_result", sa.Text(), nullable=False),
        sa.Column("document_ids", postgresql.ARRAY(sa.UUID()), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_sterilization_cycle_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_sterilization_cycle")),
    )
    op.create_table(
        "transfer_session",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=False),
        sa.Column("hood_id", sa.Uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_event_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_transfer_session_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_transfer_session")),
    )
    op.create_index(
        op.f("ix_transfer_session_org_id_hood_id_started_at"),
        "transfer_session",
        ["org_id", "hood_id", "started_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_transfer_session_org_id_worker_id_started_at"),
        "transfer_session",
        ["org_id", "worker_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "worker",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("badge_code", sa.String(length=8), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_worker_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_worker")),
        sa.UniqueConstraint("org_id", "badge_code", name=op.f("uq_worker_org_id_badge_code")),
    )
    op.create_table(
        "user_account",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_user_account_email_lowercase")),
        sa.ForeignKeyConstraint(
            ["org_id", "worker_id"],
            ["worker.org_id", "worker.id"],
            name=op.f("fk_user_account_org_id_worker_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_user_account_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_user_account")),
        sa.UniqueConstraint("email", name=op.f("uq_user_account_email")),
    )

    op.execute(ensure_app_role())
    op.execute("GRANT USAGE ON SCHEMA public TO cloneledger_app")
    grants = {
        "organization": "SELECT, INSERT, UPDATE",
        "worker": "SELECT, INSERT, UPDATE",
        "user_account": "SELECT, INSERT, UPDATE",
        "event_chain_head": "SELECT, INSERT, UPDATE",
        "production_event": "SELECT, INSERT",
        **dict.fromkeys(_PROJECTIONS, "SELECT, INSERT, UPDATE, DELETE"),
    }
    for table, privileges in grants.items():
        org_column = "id" if table == "organization" else "org_id"
        for statement in isolate_tenants(table, org_column=org_column):
            op.execute(statement)
        op.execute(grant(table, privileges))

    # At login only the email is known. This opens the one matching row for reading.
    op.execute(
        "CREATE POLICY login_lookup ON user_account FOR SELECT "
        "USING (email = current_setting('app.login_email', true))"
    )

    # The event log is append-only even for the table owner.
    op.execute(
        """
        CREATE FUNCTION reject_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'production_event is append-only; record a correction instead';
        END $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER production_event_append_only
        BEFORE UPDATE OR DELETE OR TRUNCATE ON production_event
        FOR EACH STATEMENT EXECUTE FUNCTION reject_event_change()
        """
    )


def downgrade() -> None:
    for table in (*reversed(_PROJECTIONS), "production_event", "event_chain_head"):
        op.drop_table(table)
    op.execute("DROP FUNCTION reject_event_change()")
    for table in ("user_account", "worker", "organization"):
        op.drop_table(table)
