"""Lot counts, status and generation rules (architecture section 3.3)."""

from collections.abc import Iterable
from dataclasses import dataclass, replace

from cloneledger.domain.enums import LotStatus


@dataclass(frozen=True, slots=True)
class LotCounts:
    """Running totals for one lot.

    Every field only grows, so events can be applied in any order and reach the same
    totals. That matters because phones sync late. Two devices can record more use than
    a lot holds; the excess shows up as `units_shortfall` and is never hidden (ADR 0003).
    """

    units_created: int = 0
    units_consumed: int = 0
    units_discarded: int = 0
    units_dispatched: int = 0

    @property
    def _balance(self) -> int:
        return (
            self.units_created - self.units_consumed - self.units_discarded - self.units_dispatched
        )

    @property
    def units_current(self) -> int:
        return max(self._balance, 0)

    @property
    def units_shortfall(self) -> int:
        """Units recorded as used that the lot never had."""
        return max(-self._balance, 0)

    def create(self, units: int) -> "LotCounts":
        return replace(self, units_created=self.units_created + _non_negative(units))

    def consume(self, units: int) -> "LotCounts":
        return replace(self, units_consumed=self.units_consumed + _non_negative(units))

    def discard(self, units: int) -> "LotCounts":
        return replace(self, units_discarded=self.units_discarded + _non_negative(units))

    def dispatch(self, units: int) -> "LotCounts":
        return replace(self, units_dispatched=self.units_dispatched + _non_negative(units))


def _non_negative(units: int) -> int:
    if units < 0:
        raise ValueError("units must not be negative; correct a mistake with a new event")
    return units


def derive_status(counts: LotCounts, *, quarantined: bool) -> LotStatus:
    if counts.units_current > 0:
        return LotStatus.QUARANTINED if quarantined else LotStatus.ACTIVE
    if counts.units_dispatched > 0:
        return LotStatus.DISPATCHED
    if counts.units_consumed > 0:
        return LotStatus.DEPLETED
    if counts.units_discarded > 0:
        return LotStatus.DISCARDED
    return LotStatus.DEPLETED


def can_allocate(status: LotStatus) -> bool:
    """Only active lots may be allocated or dispatched; quarantine blocks both."""
    return status is LotStatus.ACTIVE


def child_generation(parent_generations: Iterable[int], *, generation_preserving: bool) -> int:
    """The generation of a lot cut from these parents.

    A multiplication subculture adds one. Protocols may mark a step, such as moving to
    rooting medium, as generation-preserving.
    """
    highest = max(parent_generations, default=None)
    if highest is None:
        raise ValueError("a lot without parents has no derived generation")
    return highest if generation_preserving else highest + 1


def needs_generation_override(generation: int, max_generation: int | None) -> bool:
    return max_generation is not None and generation > max_generation
