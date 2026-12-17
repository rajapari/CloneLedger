"""Media batches and sterilization cycles."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from cloneledger.domain.enums import IndicatorResult, MediaBatchWarning

PH_TOLERANCE = Decimal("0.2")


@dataclass(frozen=True, slots=True)
class SterilizationCycle:
    cycle_id: UUID
    started_at: datetime
    indicator_result: IndicatorResult


@dataclass(frozen=True, slots=True)
class MediaBatch:
    batch_id: UUID
    prepared_at: datetime
    measured_ph: Decimal | None = None


def media_batch_warnings(
    batch: MediaBatch, cycles: Sequence[SterilizationCycle], *, target_ph: Decimal | None
) -> list[MediaBatchWarning]:
    """Check a batch against its autoclave runs and its recipe.

    If a batch was run more than once, the latest run counts. Without a target pH the recipe
    version is not known.
    """
    warnings = []
    if not cycles:
        warnings.append(MediaBatchWarning.NOT_STERILIZED)
    else:
        latest = max(cycles, key=lambda cycle: cycle.started_at)
        if latest.indicator_result is IndicatorResult.FAIL:
            warnings.append(MediaBatchWarning.INDICATOR_FAILED)
        if latest.started_at < batch.prepared_at:
            warnings.append(MediaBatchWarning.STERILIZED_BEFORE_PREPARED)
    if target_ph is None:
        warnings.append(MediaBatchWarning.UNKNOWN_RECIPE_VERSION)
    elif batch.measured_ph is not None and abs(batch.measured_ph - target_ph) > PH_TOLERANCE:
        warnings.append(MediaBatchWarning.PH_OFF_TARGET)
    return warnings
