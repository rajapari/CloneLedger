"""Tables.

Every tenant table has `org_id` as the first part of its primary key, so an ID chosen by
one organization can never collide with, or point at, a row of another one.

Three groups:
- accounts and reference data, edited in place
- the event log, append-only
- projections, written only by the handlers in `cloneledger.events.projections`
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[UUID]: ARRAY(PG_UUID(as_uuid=True)),
        Decimal: Numeric(12, 4),
        int: BigInteger,
        str: Text,
    }


class TenantMixin:
    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organization.id"), primary_key=True, sort_order=-10
    )


class KeyedTenantMixin(TenantMixin):
    id: Mapped[UUID] = mapped_column(primary_key=True, sort_order=-9)


# Accounts and reference data


class Organization(Base):
    """A tenant. Row-level security applies to its own `id`."""

    __tablename__ = "organization"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Worker(KeyedTenantMixin, Base):
    """A person who does lab work, with or without a login."""

    __tablename__ = "worker"
    __table_args__ = (UniqueConstraint("org_id", "badge_code"),)

    name: Mapped[str]
    badge_code: Mapped[str] = mapped_column(String(8))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserAccount(KeyedTenantMixin, Base):
    """A login. Email is unique across organizations because it is all we have at login."""

    __tablename__ = "user_account"
    __table_args__ = (
        UniqueConstraint("email"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        ForeignKeyConstraint(["org_id", "worker_id"], ["worker.org_id", "worker.id"]),
    )

    email: Mapped[str]
    password_hash: Mapped[str]
    role: Mapped[str]
    worker_id: Mapped[UUID | None]
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


def _tenant_key(column: str, target: str) -> ForeignKeyConstraint:
    """A reference that can only point at a row of the same organization."""
    return ForeignKeyConstraint(["org_id", column], [f"{target}.org_id", f"{target}.id"])


class SetupMixin(KeyedTenantMixin):
    """Reference data. Rows are switched off, never deleted, because events refer to them."""

    name: Mapped[str]
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Site(SetupMixin, Base):
    __tablename__ = "site"
    __table_args__ = (UniqueConstraint("org_id", "name"),)

    timezone: Mapped[str]


class Zone(SetupMixin, Base):
    __tablename__ = "zone"
    __table_args__ = (
        _tenant_key("site_id", "site"),
        UniqueConstraint("org_id", "site_id", "name"),
    )

    site_id: Mapped[UUID]
    type: Mapped[str]


class Location(SetupMixin, Base):
    __tablename__ = "location"
    __table_args__ = (
        _tenant_key("zone_id", "zone"),
        _tenant_key("parent_id", "location"),
        UniqueConstraint("org_id", "code"),
        UniqueConstraint(
            "org_id", "zone_id", "parent_id", "name", postgresql_nulls_not_distinct=True
        ),
    )

    zone_id: Mapped[UUID]
    parent_id: Mapped[UUID | None]
    type: Mapped[str]
    code: Mapped[str] = mapped_column(String(8))


class Crop(SetupMixin, Base):
    __tablename__ = "crop"
    __table_args__ = (UniqueConstraint("org_id", "name"),)

    scientific_name: Mapped[str | None]


class Genotype(SetupMixin, Base):
    __tablename__ = "genotype"
    __table_args__ = (
        _tenant_key("crop_id", "crop"),
        UniqueConstraint("org_id", "crop_id", "name"),
    )

    crop_id: Mapped[UUID]


class MotherStock(SetupMixin, Base):
    """An indexed source plant or stock line from which initiations come."""

    __tablename__ = "mother_stock"
    __table_args__ = (
        _tenant_key("genotype_id", "genotype"),
        UniqueConstraint("org_id", "code"),
        UniqueConstraint("org_id", "genotype_id", "name"),
    )

    genotype_id: Mapped[UUID]
    code: Mapped[str] = mapped_column(String(8))
    source: Mapped[str | None]
    acquired_on: Mapped[date | None]
    note: Mapped[str | None]


class Recipe(SetupMixin, Base):
    __tablename__ = "recipe"
    __table_args__ = (UniqueConstraint("org_id", "name"),)


class RecipeVersion(KeyedTenantMixin, Base):
    """Never changes after it is created; the service role cannot update it."""

    __tablename__ = "recipe_version"
    __table_args__ = (
        _tenant_key("recipe_id", "recipe"),
        UniqueConstraint("org_id", "recipe_id", "version"),
    )

    recipe_id: Mapped[UUID]
    version: Mapped[int]
    components: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    sucrose_g_per_l: Mapped[Decimal]
    gelling_agent: Mapped[str | None]
    gelling_agent_g_per_l: Mapped[Decimal | None]
    target_ph: Mapped[Decimal]
    note: Mapped[str | None]
    created_by: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Protocol(SetupMixin, Base):
    __tablename__ = "protocol"
    __table_args__ = (
        _tenant_key("genotype_id", "genotype"),
        UniqueConstraint("org_id", "genotype_id", "name"),
    )

    genotype_id: Mapped[UUID]
    max_generation: Mapped[int | None]


class ProtocolStage(TenantMixin, Base):
    __tablename__ = "protocol_stage"
    __table_args__ = (
        _tenant_key("protocol_id", "protocol"),
        _tenant_key("recipe_version_id", "recipe_version"),
        UniqueConstraint("org_id", "protocol_id", "stage"),
    )

    protocol_id: Mapped[UUID] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    stage: Mapped[str]
    recipe_version_id: Mapped[UUID | None]
    expected_days: Mapped[int]
    generation_preserving: Mapped[bool] = mapped_column(Boolean)


# Event log


class EventChainHead(TenantMixin, Base):
    """The last link of each organization's chain. Locking this row serializes appends."""

    __tablename__ = "event_chain_head"

    seq: Mapped[int]
    hash: Mapped[str] = mapped_column(String(64))


class ProductionEvent(KeyedTenantMixin, Base):
    __tablename__ = "production_event"
    __table_args__ = (
        UniqueConstraint("org_id", "seq"),
        # An event is superseded at most once; a second correction targets the first one.
        UniqueConstraint("org_id", "supersedes_event_id"),
        ForeignKeyConstraint(
            ["org_id", "supersedes_event_id"], ["production_event.org_id", "production_event.id"]
        ),
        Index(None, "org_id", "type", "occurred_at"),
    )

    seq: Mapped[int]
    type: Mapped[str]
    payload: Mapped[dict[str, Any]]
    occurred_at: Mapped[datetime]
    recorded_at: Mapped[datetime]
    recorded_by: Mapped[UUID | None]
    acting_worker_id: Mapped[UUID | None]
    device_id: Mapped[UUID | None]
    source: Mapped[str]
    supersedes_event_id: Mapped[UUID | None]
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


# Projections. References between them have no foreign keys on purpose: phones sync in any
# order, so an event may mention a lot that has not arrived yet.


class SterilizationCycleRow(KeyedTenantMixin, Base):
    __tablename__ = "sterilization_cycle"

    event_id: Mapped[UUID]
    autoclave_location_id: Mapped[UUID]
    started_at: Mapped[datetime]
    temperature_c: Mapped[Decimal]
    duration_min: Mapped[int]
    indicator_result: Mapped[str]
    document_ids: Mapped[list[UUID]]


class MediaBatchRow(KeyedTenantMixin, Base):
    __tablename__ = "media_batch"
    __table_args__ = (Index(None, "org_id", "code"), Index(None, "org_id", "prepared_at"))

    event_id: Mapped[UUID]
    code: Mapped[str] = mapped_column(String(8))
    recipe_version_id: Mapped[UUID]
    prepared_by_worker_id: Mapped[UUID]
    prepared_at: Mapped[datetime]
    volume_l: Mapped[Decimal]
    measured_ph: Mapped[Decimal | None]
    measured_ec: Mapped[Decimal | None]
    vessel_count: Mapped[int]


class SterilizationLoadRow(TenantMixin, Base):
    """Which batches went into which autoclave run. A batch can be run more than once."""

    __tablename__ = "sterilization_load"
    __table_args__ = (Index(None, "org_id", "media_batch_id"),)

    cycle_id: Mapped[UUID] = mapped_column(primary_key=True)
    media_batch_id: Mapped[UUID] = mapped_column(primary_key=True)


class LotRow(KeyedTenantMixin, Base):
    __tablename__ = "lot"
    __table_args__ = (
        # Not unique: two offline phones can print the same code, and neither lot may be
        # refused. A clash opens a reconciliation task.
        Index(None, "org_id", "code"),
        Index(None, "org_id", "media_batch_id"),
        Index(None, "org_id", "created_session_id"),
        Index(None, "org_id", "status", "stage"),
    )

    code: Mapped[str] = mapped_column(String(8))
    origin: Mapped[str]
    genotype_id: Mapped[UUID]
    mother_stock_id: Mapped[UUID | None]
    stage: Mapped[str]
    generation: Mapped[int]
    media_batch_id: Mapped[UUID | None]
    vessel_count: Mapped[int]
    created_session_id: Mapped[UUID | None]
    created_event_id: Mapped[UUID]
    created_at: Mapped[datetime]
    location_id: Mapped[UUID | None]
    is_quarantined: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str]


class LotCountsRow(TenantMixin, Base):
    """Exists as soon as any event mentions the lot, even before the lot itself arrives."""

    __tablename__ = "lot_counts"
    __table_args__ = (
        CheckConstraint(
            "units_current - units_shortfall = units_created - units_consumed"
            " - units_discarded - units_dispatched",
            name="count_conservation",
        ),
        CheckConstraint(
            "units_current >= 0 AND units_shortfall >= 0"
            " AND (units_current = 0 OR units_shortfall = 0)",
            name="never_negative",
        ),
    )

    lot_id: Mapped[UUID] = mapped_column(primary_key=True)
    units_created: Mapped[int]
    units_consumed: Mapped[int]
    units_discarded: Mapped[int]
    units_dispatched: Mapped[int]
    units_current: Mapped[int]
    units_shortfall: Mapped[int]
    last_use_event_id: Mapped[UUID | None]


class LotEdgeRow(TenantMixin, Base):
    __tablename__ = "lot_edge"
    __table_args__ = (
        Index(None, "org_id", "child_lot_id"),
        CheckConstraint("parent_lot_id <> child_lot_id", name="no_self_edge"),
    )

    parent_lot_id: Mapped[UUID] = mapped_column(primary_key=True)
    child_lot_id: Mapped[UUID] = mapped_column(primary_key=True)
    session_id: Mapped[UUID]


class TransferSessionRow(KeyedTenantMixin, Base):
    __tablename__ = "transfer_session"
    __table_args__ = (
        Index(None, "org_id", "worker_id", "started_at"),
        Index(None, "org_id", "hood_id", "started_at"),
    )

    worker_id: Mapped[UUID]
    hood_id: Mapped[UUID]
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    scanned_lot_ids: Mapped[list[UUID]] = mapped_column(server_default="{}")
    scanned_media_batch_ids: Mapped[list[UUID]] = mapped_column(server_default="{}")
    started_event_id: Mapped[UUID | None]
    closed_event_id: Mapped[UUID | None]


class SessionInputRow(TenantMixin, Base):
    __tablename__ = "session_input"
    __table_args__ = (Index(None, "org_id", "lot_id"),)

    session_id: Mapped[UUID] = mapped_column(primary_key=True)
    lot_id: Mapped[UUID] = mapped_column(primary_key=True)
    units_consumed: Mapped[int]


class SessionMultiplicationRow(TenantMixin, Base):
    __tablename__ = "session_multiplication"

    session_id: Mapped[UUID] = mapped_column(primary_key=True)
    genotype_id: Mapped[UUID] = mapped_column(primary_key=True)
    rate: Mapped[Decimal] = mapped_column(Numeric)


class ObservationRow(KeyedTenantMixin, Base):
    __tablename__ = "observation"
    __table_args__ = (Index(None, "org_id", "lot_id", "occurred_at"),)

    lot_id: Mapped[UUID]
    occurred_at: Mapped[datetime]
    units_inspected: Mapped[int]
    document_ids: Mapped[list[UUID]]


class ObservationFindingRow(TenantMixin, Base):
    __tablename__ = "observation_finding"

    observation_id: Mapped[UUID] = mapped_column(primary_key=True)
    result: Mapped[str] = mapped_column(primary_key=True)
    units: Mapped[int]


class DiscardRow(KeyedTenantMixin, Base):
    __tablename__ = "discard"
    __table_args__ = (Index(None, "org_id", "lot_id"),)

    lot_id: Mapped[UUID]
    session_id: Mapped[UUID | None]
    units: Mapped[int]
    reason: Mapped[str]
    occurred_at: Mapped[datetime]


class LotMoveRow(KeyedTenantMixin, Base):
    __tablename__ = "lot_move"
    __table_args__ = (Index(None, "org_id", "lot_id", "occurred_at"),)

    lot_id: Mapped[UUID]
    to_location_id: Mapped[UUID]
    occurred_at: Mapped[datetime]


class QuarantineRow(KeyedTenantMixin, Base):
    """`reason` is empty while only the release has arrived."""

    __tablename__ = "quarantine"

    reason: Mapped[str | None]
    started_at: Mapped[datetime | None]
    released_at: Mapped[datetime | None]


class QuarantineLotRow(TenantMixin, Base):
    __tablename__ = "quarantine_lot"
    __table_args__ = (Index(None, "org_id", "lot_id"),)

    quarantine_id: Mapped[UUID] = mapped_column(primary_key=True)
    lot_id: Mapped[UUID] = mapped_column(primary_key=True)


class ReconciliationTaskRow(KeyedTenantMixin, Base):
    __tablename__ = "reconciliation_task"
    __table_args__ = (
        Index(None, "org_id", "status"),
        Index(None, "org_id", "lot_id"),
    )

    kind: Mapped[str]
    status: Mapped[str]
    lot_id: Mapped[UUID | None]
    event_id: Mapped[UUID]
    conflicting_event_id: Mapped[UUID | None]
    message: Mapped[str]
    opened_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]
    resolution_note: Mapped[str | None]


PROJECTION_TABLES = (
    SterilizationCycleRow,
    MediaBatchRow,
    SterilizationLoadRow,
    LotRow,
    LotCountsRow,
    LotEdgeRow,
    TransferSessionRow,
    SessionInputRow,
    SessionMultiplicationRow,
    ObservationRow,
    ObservationFindingRow,
    DiscardRow,
    LotMoveRow,
    QuarantineRow,
    QuarantineLotRow,
    ReconciliationTaskRow,
)
