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


class ZoneType(StrEnum):
    MEDIA_KITCHEN = "media_kitchen"
    STERILIZATION = "sterilization"
    TRANSFER_ROOM = "transfer_room"
    GROWTH_ROOM = "growth_room"
    HARDENING = "hardening"
    GREENHOUSE = "greenhouse"
    NET_HOUSE = "net_house"
    DISPATCH = "dispatch"


class LocationType(StrEnum):
    ROOM = "room"
    RACK = "rack"
    SHELF = "shelf"
    POSITION = "position"
    HOOD = "hood"
    AUTOCLAVE = "autoclave"


class ComponentKind(StrEnum):
    """Growth regulators are split up because cytokinin dose drives somaclonal risk."""

    BASAL_MEDIUM = "basal_medium"
    NUTRIENT = "nutrient"
    VITAMIN = "vitamin"
    AUXIN = "auxin"
    CYTOKININ = "cytokinin"
    OTHER_GROWTH_REGULATOR = "other_growth_regulator"
    OTHER = "other"


class ConcentrationUnit(StrEnum):
    MG_PER_L = "mg/L"
    G_PER_L = "g/L"
    ML_PER_L = "mL/L"
    UMOL_PER_L = "umol/L"
    MMOL_PER_L = "mmol/L"


class MediaBatchWarning(StrEnum):
    """Reasons to look at a batch before using it. A warning never blocks its use (R9)."""

    NOT_STERILIZED = "not_sterilized"
    INDICATOR_FAILED = "indicator_failed"
    STERILIZED_BEFORE_PREPARED = "sterilized_before_prepared"
    PH_OFF_TARGET = "ph_off_target"
    UNKNOWN_RECIPE_VERSION = "unknown_recipe_version"


class SessionWarning(StrEnum):
    """Things to check at the hood edge before a session. A warning never blocks it (R9)."""

    UNKNOWN_LOT = "unknown_lot"
    LOT_QUARANTINED = "lot_quarantined"
    LOT_EMPTY = "lot_empty"
    UNKNOWN_MEDIA_BATCH = "unknown_media_batch"
    MEDIA_BATCH_PROBLEM = "media_batch_problem"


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
    GENERATION_CAP_EXCEEDED = "generation_cap_exceeded"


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
