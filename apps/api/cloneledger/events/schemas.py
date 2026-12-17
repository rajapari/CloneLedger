"""Event types and their payloads.

A payload is a fact as recorded. Validation here covers shape only: types, positive
counts, required fields. Facts that break a lineage rule are still stored, and the
projection turns them into reconciliation tasks.

Numbers that are not integers are `Decimal` and are stored as strings, so that the hash
of an event does not depend on float formatting.
"""

from decimal import Decimal
from typing import Annotated, Any, ClassVar, Self
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cloneledger.domain.enums import (
    DiscardReason,
    IndicatorResult,
    LotOrigin,
    ObservationResult,
    Stage,
)
from cloneledger.domain.observations import check_findings
from cloneledger.ids import normalize_label_code

# PostgreSQL text cannot hold a NUL character.
NO_NUL = r"^[^\x00]*$"

LabelCode = Annotated[str, AfterValidator(normalize_label_code)]
# The upper bound keeps running totals inside the bigint columns of the projections.
Units = Annotated[int, Field(gt=0, le=10_000_000)]
Generation = Annotated[int, Field(ge=0, le=1_000)]
Text = Annotated[str, Field(min_length=1, max_length=2_000, pattern=NO_NUL)]
Measure = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4, allow_inf_nan=False)]

PAYLOADS: dict[str, type["Payload"]] = {}


class Payload(BaseModel):
    """Base class. Subclasses that set `event_type` are registered by that name."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: ClassVar[str]

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        event_type = cls.__dict__.get("event_type")
        if event_type is None:
            return
        if event_type in PAYLOADS:
            raise RuntimeError(f"duplicate event type {event_type}")
        PAYLOADS[event_type] = cls

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class Part(BaseModel):
    """A nested piece of a payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")


# Media kitchen


class SterilizationCycleRecorded(Payload):
    event_type = "sterilization_cycle_recorded"

    cycle_id: UUID
    autoclave_location_id: UUID
    started_at: AwareDatetime
    temperature_c: Measure
    duration_min: Annotated[int, Field(gt=0, le=1_440)]
    indicator_result: IndicatorResult = IndicatorResult.NOT_RECORDED
    media_batch_ids: tuple[UUID, ...] = ()
    document_ids: tuple[UUID, ...] = ()


class MediaBatchPrepared(Payload):
    event_type = "media_batch_prepared"

    media_batch_id: UUID
    code: LabelCode
    recipe_version_id: UUID
    prepared_by_worker_id: UUID
    volume_l: Measure
    measured_ph: Measure | None = None
    measured_ec: Measure | None = None
    vessel_count: Units


# Lots and transfer sessions


class LotRegistered(Payload):
    """A lot that does not come from another lot: a new initiation, or opening stock."""

    event_type = "lot_registered"

    lot_id: UUID
    code: LabelCode
    origin: LotOrigin
    genotype_id: UUID
    mother_stock_id: UUID | None = None
    stage: Stage
    generation: Generation = 0
    units: Units
    vessel_count: Units
    media_batch_id: UUID | None = None
    location_id: UUID | None = None

    @model_validator(mode="after")
    def _origin_rules(self) -> Self:
        if self.origin is LotOrigin.TRANSFER:
            raise ValueError("lots made by a transfer session are recorded by closing it")
        if self.origin is LotOrigin.INITIATION:
            if self.generation != 0:
                raise ValueError("initiation from mother stock starts at generation 0")
            if self.mother_stock_id is None:
                raise ValueError("an initiation needs its mother stock")
        return self


class TransferSessionStarted(Payload):
    event_type = "transfer_session_started"

    session_id: UUID
    worker_id: UUID
    hood_id: UUID
    input_lot_ids: tuple[UUID, ...] = ()
    media_batch_ids: tuple[UUID, ...] = ()


class SessionInputLine(Part):
    """`genotype_id` and `generation` are what the device saw when it scanned the label."""

    lot_id: UUID
    genotype_id: UUID
    generation: Generation
    units_consumed: Units


class SessionOutputLine(Part):
    lot_id: UUID
    code: LabelCode
    genotype_id: UUID
    stage: Stage
    generation: Generation
    generation_preserving: bool = False
    max_generation: Generation | None = None
    """The cap of the protocol when this was recorded. Protocols can change later."""
    generation_override_reason: Text | None = None
    """Why a supervisor allowed a generation above the cap."""
    media_batch_id: UUID
    units: Units
    vessel_count: Units
    parent_lot_ids: tuple[UUID, ...]


class SessionDiscardLine(Part):
    lot_id: UUID
    units: Units
    reason: DiscardReason


class TransferSessionClosed(Payload):
    """Stands on its own: it repeats worker and hood in case the start was never synced."""

    event_type = "transfer_session_closed"

    session_id: UUID
    worker_id: UUID
    hood_id: UUID
    started_at: AwareDatetime
    inputs: tuple[SessionInputLine, ...]
    outputs: tuple[SessionOutputLine, ...] = ()
    discards: tuple[SessionDiscardLine, ...] = ()


# Growth room


class FindingLine(Part):
    result: ObservationResult
    units: Units


class ObservationRecorded(Payload):
    event_type = "observation_recorded"

    observation_id: UUID
    lot_id: UUID
    units_inspected: Units
    findings: tuple[FindingLine, ...] = ()
    document_ids: tuple[UUID, ...] = ()

    @model_validator(mode="after")
    def _finding_rules(self) -> Self:
        findings = {line.result: line.units for line in self.findings}
        if len(findings) != len(self.findings):
            raise ValueError("each result may be listed once")
        check_findings(self.units_inspected, findings)
        return self


class LotDiscarded(Payload):
    event_type = "lot_discarded"

    lot_id: UUID
    units: Units
    reason: DiscardReason
    note: Text | None = None


class LotMoved(Payload):
    event_type = "lot_moved"

    lot_id: UUID
    to_location_id: UUID


class LotsQuarantined(Payload):
    event_type = "lots_quarantined"

    quarantine_id: UUID
    lot_ids: Annotated[tuple[UUID, ...], Field(min_length=1)]
    reason: Text


class QuarantineReleased(Payload):
    event_type = "quarantine_released"

    quarantine_id: UUID
    reason: Text


# Supervision


class ReconciliationResolved(Payload):
    event_type = "reconciliation_resolved"

    task_id: UUID
    note: Text


class EventVoided(Payload):
    """Withdraws the superseded event. To replace its content, supersede it with an event
    of the same type instead."""

    event_type = "event_voided"

    reason: Text


def parse_payload(event_type: str, data: dict[str, Any]) -> Payload:
    try:
        model = PAYLOADS[event_type]
    except KeyError:
        raise ValueError(f"unknown event type {event_type!r}") from None
    return model.model_validate(data)
