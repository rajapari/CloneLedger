"""Setup tables, recipes and the autoclave load.

`event_id` is required on two projections, so this fails on a database that already holds
media batches. No lab runs on 0001; recreate a development database instead.
"""

import sqlalchemy as sa
from alembic import op
from cloneledger.db.security import grant, isolate_tenants
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Reference data may be edited or switched off, but not deleted.
_SETUP = ("site", "zone", "location", "crop", "genotype", "recipe", "protocol")
_IMMUTABLE = ("recipe_version", "protocol_stage")


def upgrade() -> None:
    op.create_table(
        "crop",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scientific_name", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_crop_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_crop")),
        sa.UniqueConstraint("org_id", "name", name=op.f("uq_crop_org_id_name")),
    )
    op.create_table(
        "recipe",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_recipe_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_recipe")),
        sa.UniqueConstraint("org_id", "name", name=op.f("uq_recipe_org_id_name")),
    )
    op.create_table(
        "site",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_site_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_site")),
        sa.UniqueConstraint("org_id", "name", name=op.f("uq_site_org_id_name")),
    )
    op.create_table(
        "sterilization_load",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("cycle_id", sa.Uuid(), nullable=False),
        sa.Column("media_batch_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_sterilization_load_org_id")
        ),
        sa.PrimaryKeyConstraint(
            "org_id", "cycle_id", "media_batch_id", name=op.f("pk_sterilization_load")
        ),
    )
    op.create_index(
        op.f("ix_sterilization_load_org_id_media_batch_id"),
        "sterilization_load",
        ["org_id", "media_batch_id"],
        unique=False,
    )
    op.create_table(
        "genotype",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("crop_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "crop_id"],
            ["crop.org_id", "crop.id"],
            name=op.f("fk_genotype_org_id_crop_id"),
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_genotype_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_genotype")),
        sa.UniqueConstraint(
            "org_id", "crop_id", "name", name=op.f("uq_genotype_org_id_crop_id_name")
        ),
    )
    op.create_table(
        "recipe_version",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recipe_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sucrose_g_per_l", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("gelling_agent", sa.Text(), nullable=True),
        sa.Column("gelling_agent_g_per_l", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("target_ph", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "recipe_id"],
            ["recipe.org_id", "recipe.id"],
            name=op.f("fk_recipe_version_org_id_recipe_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_recipe_version_org_id")
        ),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_recipe_version")),
        sa.UniqueConstraint(
            "org_id",
            "recipe_id",
            "version",
            name=op.f("uq_recipe_version_org_id_recipe_id_version"),
        ),
    )
    op.create_table(
        "zone",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "site_id"], ["site.org_id", "site.id"], name=op.f("fk_zone_org_id_site_id")
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_zone_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_zone")),
        sa.UniqueConstraint("org_id", "site_id", "name", name=op.f("uq_zone_org_id_site_id_name")),
    )
    op.create_table(
        "location",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("zone_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("code", sa.String(length=8), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "parent_id"],
            ["location.org_id", "location.id"],
            name=op.f("fk_location_org_id_parent_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "zone_id"],
            ["zone.org_id", "zone.id"],
            name=op.f("fk_location_org_id_zone_id"),
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_location_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_location")),
        sa.UniqueConstraint("org_id", "code", name=op.f("uq_location_org_id_code")),
        sa.UniqueConstraint(
            "org_id",
            "zone_id",
            "parent_id",
            "name",
            name=op.f("uq_location_org_id_zone_id_parent_id_name"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_table(
        "protocol",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("genotype_id", sa.Uuid(), nullable=False),
        sa.Column("max_generation", sa.BigInteger(), nullable=True),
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
            name=op.f("fk_protocol_org_id_genotype_id"),
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organization.id"], name=op.f("fk_protocol_org_id")),
        sa.PrimaryKeyConstraint("org_id", "id", name=op.f("pk_protocol")),
        sa.UniqueConstraint(
            "org_id", "genotype_id", "name", name=op.f("uq_protocol_org_id_genotype_id_name")
        ),
    )
    op.create_table(
        "protocol_stage",
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("protocol_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.BigInteger(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("recipe_version_id", sa.Uuid(), nullable=True),
        sa.Column("expected_days", sa.BigInteger(), nullable=False),
        sa.Column("generation_preserving", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id", "protocol_id"],
            ["protocol.org_id", "protocol.id"],
            name=op.f("fk_protocol_stage_org_id_protocol_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id", "recipe_version_id"],
            ["recipe_version.org_id", "recipe_version.id"],
            name=op.f("fk_protocol_stage_org_id_recipe_version_id"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organization.id"], name=op.f("fk_protocol_stage_org_id")
        ),
        sa.PrimaryKeyConstraint(
            "org_id", "protocol_id", "position", name=op.f("pk_protocol_stage")
        ),
        sa.UniqueConstraint(
            "org_id",
            "protocol_id",
            "stage",
            name=op.f("uq_protocol_stage_org_id_protocol_id_stage"),
        ),
    )
    op.add_column("media_batch", sa.Column("event_id", sa.Uuid(), nullable=False))
    op.drop_index(op.f("ix_media_batch_org_id_sterilization_cycle_id"), table_name="media_batch")
    op.create_index(
        op.f("ix_media_batch_org_id_prepared_at"),
        "media_batch",
        ["org_id", "prepared_at"],
        unique=False,
    )
    op.drop_column("media_batch", "sterilization_cycle_id")
    op.add_column("sterilization_cycle", sa.Column("event_id", sa.Uuid(), nullable=False))

    grants = {
        **dict.fromkeys(_SETUP, "SELECT, INSERT, UPDATE"),
        **dict.fromkeys(_IMMUTABLE, "SELECT, INSERT"),
        "sterilization_load": "SELECT, INSERT, UPDATE, DELETE",
    }
    for table, privileges in grants.items():
        for statement in isolate_tenants(table):
            op.execute(statement)
        op.execute(grant(table, privileges))


def downgrade() -> None:
    op.drop_column("sterilization_cycle", "event_id")
    op.add_column(
        "media_batch",
        sa.Column("sterilization_cycle_id", sa.UUID(), autoincrement=False, nullable=True),
    )
    op.drop_index(op.f("ix_media_batch_org_id_prepared_at"), table_name="media_batch")
    op.create_index(
        op.f("ix_media_batch_org_id_sterilization_cycle_id"),
        "media_batch",
        ["org_id", "sterilization_cycle_id"],
        unique=False,
    )
    op.drop_column("media_batch", "event_id")
    op.drop_table("protocol_stage")
    op.drop_table("protocol")
    op.drop_table("location")
    op.drop_table("zone")
    op.drop_table("recipe_version")
    op.drop_table("genotype")
    op.drop_index(
        op.f("ix_sterilization_load_org_id_media_batch_id"), table_name="sterilization_load"
    )
    op.drop_table("sterilization_load")
    op.drop_table("site")
    op.drop_table("recipe")
    op.drop_table("crop")
