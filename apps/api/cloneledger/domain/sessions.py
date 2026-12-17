"""Transfer sessions: the main unit of capture.

`close_session` turns what the technician enters into output lots with derived
generations. `check_session` re-checks a recorded session. It reports issues and does not
raise, because a recorded production fact is never rejected (R9).
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from uuid import UUID

from cloneledger.domain.enums import ReconciliationKind, Stage
from cloneledger.domain.lots import child_generation


@dataclass(frozen=True, slots=True)
class SessionInput:
    """An input lot, with its identity as the device saw it when scanned."""

    lot_id: UUID
    genotype_id: UUID
    generation: int
    units_consumed: int


@dataclass(frozen=True, slots=True)
class OutputDraft:
    """An output lot as entered at close. No parents listed means all matching inputs."""

    lot_id: UUID
    code: str
    genotype_id: UUID
    stage: Stage
    media_batch_id: UUID
    units: int
    vessel_count: int
    generation_preserving: bool = False
    parent_lot_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionOutput:
    lot_id: UUID
    code: str
    genotype_id: UUID
    stage: Stage
    media_batch_id: UUID
    units: int
    vessel_count: int
    generation: int
    generation_preserving: bool
    parent_lot_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class SessionIssue:
    kind: ReconciliationKind
    lot_id: UUID | None
    message: str


class SessionError(ValueError):
    """The entered session cannot be turned into lineage. `code` says why."""

    def __init__(self, code: str, lot_id: UUID) -> None:
        super().__init__(f"{code}: output lot {lot_id}")
        self.code = code
        self.lot_id = lot_id


def close_session(
    inputs: Sequence[SessionInput], drafts: Sequence[OutputDraft]
) -> list[SessionOutput]:
    """Resolve parents and derive the generation of each output lot."""
    by_id = {item.lot_id: item for item in inputs}
    outputs = []
    for draft in drafts:
        parent_ids = draft.parent_lot_ids or tuple(
            item.lot_id for item in inputs if item.genotype_id == draft.genotype_id
        )
        if not parent_ids:
            raise SessionError("no_matching_input", draft.lot_id)
        unknown = [parent for parent in parent_ids if parent not in by_id]
        if unknown:
            raise SessionError("parent_not_an_input", draft.lot_id)
        parents = [by_id[parent] for parent in parent_ids]
        if any(parent.genotype_id != draft.genotype_id for parent in parents):
            raise SessionError("genotype_mismatch", draft.lot_id)
        outputs.append(
            SessionOutput(
                lot_id=draft.lot_id,
                code=draft.code,
                genotype_id=draft.genotype_id,
                stage=draft.stage,
                media_batch_id=draft.media_batch_id,
                units=draft.units,
                vessel_count=draft.vessel_count,
                generation=child_generation(
                    (parent.generation for parent in parents),
                    generation_preserving=draft.generation_preserving,
                ),
                generation_preserving=draft.generation_preserving,
                parent_lot_ids=parent_ids,
            )
        )
    return outputs


def check_session(
    inputs: Sequence[SessionInput], outputs: Sequence[SessionOutput]
) -> list[SessionIssue]:
    """Find breaks of the lineage rules inside one recorded session."""
    issues: list[SessionIssue] = []
    by_id = {item.lot_id: item for item in inputs}

    def report(lot_id: UUID, message: str) -> None:
        issues.append(SessionIssue(ReconciliationKind.INVALID_SESSION, lot_id, message))

    for lot_id, times in Counter(item.lot_id for item in outputs).items():
        if times > 1:
            report(lot_id, "output lot is listed more than once")
    for output in outputs:
        if output.lot_id in by_id:
            report(output.lot_id, "lot is both an input and an output")
        if not output.parent_lot_ids:
            report(output.lot_id, "output lot has no parent")
            continue
        if any(parent not in by_id for parent in output.parent_lot_ids):
            report(output.lot_id, "parent lot is not an input of the session")
            continue
        parents = [by_id[parent] for parent in output.parent_lot_ids]
        if any(parent.genotype_id != output.genotype_id for parent in parents):
            report(output.lot_id, "genotype differs from a parent")
        expected = child_generation(
            (parent.generation for parent in parents),
            generation_preserving=output.generation_preserving,
        )
        if output.generation != expected:
            report(output.lot_id, f"generation is {output.generation}, expected {expected}")
    return issues


def multiplication_rates(
    inputs: Sequence[SessionInput], outputs: Sequence[SessionOutput]
) -> dict[UUID, Fraction]:
    """Explants produced per explant consumed, for each output genotype.

    A genotype with nothing consumed has no rate and is left out.
    """
    consumed: Counter[UUID] = Counter()
    produced: Counter[UUID] = Counter()
    for item in inputs:
        consumed[item.genotype_id] += item.units_consumed
    for output in outputs:
        produced[output.genotype_id] += output.units
    return {
        genotype: Fraction(units, consumed[genotype])
        for genotype, units in produced.items()
        if consumed[genotype] > 0
    }
