"""Rules for setting up a lab: where locations go and what a protocol may contain."""

from collections.abc import Sequence

from cloneledger.domain.enums import LocationType, Stage

_T = LocationType

# None means directly in the zone. Small labs often skip rooms, so most types allow it.
_ALLOWED_PARENTS: dict[LocationType, frozenset[LocationType | None]] = {
    _T.ROOM: frozenset({None}),
    _T.RACK: frozenset({None, _T.ROOM}),
    _T.SHELF: frozenset({None, _T.ROOM, _T.RACK}),
    _T.POSITION: frozenset({_T.SHELF}),
    _T.HOOD: frozenset({None, _T.ROOM}),
    _T.AUTOCLAVE: frozenset({None, _T.ROOM}),
}


def can_contain(parent: LocationType | None, child: LocationType) -> bool:
    return parent in _ALLOWED_PARENTS[child]


def preserves_generation_by_default(stage: Stage) -> bool:
    """Only multiplication cuts plants into more plants. A protocol can say otherwise."""
    return stage is not Stage.MULTIPLICATION


def check_stages(stages: Sequence[Stage]) -> None:
    if not stages:
        raise ValueError("a protocol needs at least one stage")
    if len(set(stages)) != len(stages):
        raise ValueError("each stage may be listed once")
