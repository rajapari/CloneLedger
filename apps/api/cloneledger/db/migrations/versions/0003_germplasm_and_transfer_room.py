"""Mother stock, and what was scanned at the start of a session.

Run `make rebuild-projections` afterwards to fill the new session columns from the events.
"""

import sqlalchemy as sa
from alembic import op
from cloneledger.db.security import grant, isolate_tenants
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mother_stock",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("genotype_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=8), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("acquired_on", sa.Date(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "genotype_id"],
            ["genotype.org_id", "genotype.id"],
            name=op.f("fk_mother_stock_org_id_genotype_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_mother_stock_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_mother_stock")),
        sa.UniqueConstraint("org_id", "code", name=op.f("uq_mother_stock_org_id_code")),
        sa.UniqueConstraint(
            "org_id", "genotype_id", "name", name=op.f("uq_mother_stock_org_id_genotype_id_name")
        ),
    )
    op.add_column(
        "transfer_session",
        sa.Column(
            "scanned_lot_ids", postgresql.ARRAY(sa.UUID()), server_default="{}", nullable=False
        ),
    )
    op.add_column(
        "transfer_session",
        sa.Column(
            "scanned_media_batch_ids",
            postgresql.ARRAY(sa.UUID()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("transfer_session", sa.Column("started_event_id", sa.Uuid(), nullable=True))
    for statement in isolate_tenants("mother_stock"):
        op.execute(statement)
    op.execute(grant("mother_stock", "SELECT, INSERT, UPDATE"))


def downgrade() -> None:
    op.drop_column("transfer_session", "started_event_id")
    op.drop_column("transfer_session", "scanned_media_batch_ids")
    op.drop_column("transfer_session", "scanned_lot_ids")
    op.drop_table("mother_stock")
