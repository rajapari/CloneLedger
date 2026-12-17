"""Controlled vocabularies from section 3 of the architecture."""

from enum import StrEnum


class Stage(StrEnum):
    INITIATION = "initiation"
    ESTABLISHMENT = "establishment"
    MULTIPLICATION = "multiplication"
    ELONGATION = "elongation"
    ROOTING = "rooting"
    PRIMARY_HARDENING = "primary_hardening"
    SECONDARY_HARDENING = "secondary_hardening"
    NURSERY = "nursery"
    DISPATCHED = "dispatched"


class LotStatus(StrEnum):
    ACTIVE = "active"
    QUARANTINED = "quarantined"
    DEPLETED = "depleted"
    DISCARDED = "discarded"
    DISPATCHED = "dispatched"


class LotOrigin(StrEnum):
    INITIATION = "initiation"
    """Explants taken from mother stock."""
    OPENING_STOCK = "opening_stock"
    """A lot that already existed when the lab started using CloneLedger."""
    TRANSFER = "transfer"
    """Produced by a transfer session."""


class ObservationResult(StrEnum):
    HEALTHY = "healthy"
    FUNGAL_CONTAMINATION = "fungal_contamination"
    BACTERIAL_CONTAMINATION = "bacterial_contamination"
    HYPERHYDRICITY = "hyperhydricity"
    BROWNING = "browning"
    NECROSIS = "necrosis"
    OFF_TYPE = "off_type"


CONTAMINATION_RESULTS = frozenset(
    {ObservationResult.FUNGAL_CONTAMINATION, ObservationResult.BACTERIAL_CONTAMINATION}
)


class DiscardReason(StrEnum):
    FUNGAL_CONTAMINATION = "fungal_contamination"
    BACTERIAL_CONTAMINATION = "bacterial_contamination"
    HYPERHYDRICITY = "hyperhydricity"
    BROWNING = "browning"
    NECROSIS = "necrosis"
    OFF_TYPE = "off_type"
    HANDLING_DAMAGE = "handling_damage"
    SURPLUS = "surplus"
    OTHER = "other"


class IndicatorResult(StrEnum):
    PASS = "pass"  # noqa: S105
    FAIL = "fail"
    NOT_RECORDED = "not_recorded"


class EventSource(StrEnum):
    APP = "app"
    WEB = "web"
    PAPER_BACKFILL = "paper_backfill"
    OCR_IMPORT = "ocr_import"
    SENSOR = "sensor"
    SYSTEM = "system"


class ReconciliationKind(StrEnum):
    """Why a supervisor has to look at a recorded fact."""

    COUNT_SHORTFALL = "count_shortfall"
    UNKNOWN_LOT = "unknown_lot"
    DUPLICATE_RECORD = "duplicate_record"
    DUPLICATE_CODE = "duplicate_code"
    SESSION_CLOSED_TWICE = "session_closed_twice"
    LINEAGE_MISMATCH = "lineage_mismatch"
    LINEAGE_CYCLE = "lineage_cycle"
    INVALID_SESSION = "invalid_session"


class ReconciliationStatus(StrEnum):
    OPEN = "open"
    CLEARED = "cleared"
    """A later event made the problem go away, for example a late sync."""
    RESOLVED = "resolved"
    """A supervisor closed it."""


class Role(StrEnum):
    OWNER = "owner"
    LAB_MANAGER = "lab_manager"
    SUPERVISOR = "supervisor"
    TECHNICIAN = "technician"
    QA_OFFICER = "qa_officer"
    SALES_DISPATCH = "sales_dispatch"
    AUDITOR = "auditor"
