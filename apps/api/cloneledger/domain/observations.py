"""Inspection results on a lot."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from cloneledger.domain.enums import CONTAMINATION_RESULTS, ObservationResult


@dataclass(frozen=True, slots=True)
class Observation:
    """One inspection of one lot.

    Disorders can overlap (a plant can be both browning and hyperhydric), so findings may
    add up to more than `units_inspected`, but no single finding may exceed it.
    """

    lot_id: UUID
    occurred_at: datetime
    units_inspected: int
    findings: Mapping[ObservationResult, int]

    def __post_init__(self) -> None:
        check_findings(self.units_inspected, self.findings)

    @property
    def is_contaminated(self) -> bool:
        return any(self.findings.get(result, 0) > 0 for result in CONTAMINATION_RESULTS)


def check_findings(units_inspected: int, findings: Mapping[ObservationResult, int]) -> None:
    for result, units in findings.items():
        if units > units_inspected:
            raise ValueError(f"{result.value}: {units} units exceed {units_inspected} inspected")


def detection_delay_days(created_at: datetime, observations: Iterable[Observation]) -> int | None:
    """Days from the creating session to the first contamination observation.

    A short delay points to handling, hood or media. A long one points to latent
    endophytes in the mother line.
    """
    first = min((item.occurred_at for item in observations if item.is_contaminated), default=None)
    return None if first is None else (first - created_at).days
