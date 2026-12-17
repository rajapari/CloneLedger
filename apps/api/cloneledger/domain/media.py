"""Media batches and sterilization cycles."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from cloneledger.domain.enums import IndicatorResult


@dataclass(frozen=True, slots=True)
class SterilizationCycle:
    cycle_id: UUID
    started_at: datetime
    temperature_c: Decimal
    duration_min: int
    indicator_result: IndicatorResult


@dataclass(frozen=True, slots=True)
class MediaBatch:
    batch_id: UUID
    recipe_version_id: UUID
    prepared_at: datetime
    measured_ph: Decimal | None = None
    sterilization_cycle_id: UUID | None = None


def media_batch_warnings(
    batch: MediaBatch,
    cycle: SterilizationCycle | None,
    *,
    target_ph: Decimal | None = None,
    ph_tolerance: Decimal = Decimal("0.2"),
) -> list[str]:
    """Reasons to look at a batch before using it. Warnings never block its use (R9)."""
    warnings = []
    if cycle is None:
        warnings.append("no sterilization cycle recorded")
    else:
        if cycle.indicator_result is IndicatorResult.FAIL:
            warnings.append("sterilization indicator failed")
        if cycle.started_at < batch.prepared_at:
            warnings.append("sterilization cycle started before the batch was prepared")
    if (
        target_ph is not None
        and batch.measured_ph is not None
        and abs(batch.measured_ph - target_ph) > ph_tolerance
    ):
        warnings.append(f"measured pH {batch.measured_ph} is off the target {target_ph}")
    return warnings
