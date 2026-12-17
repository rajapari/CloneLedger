"""The lot, session and lineage rules of architecture section 3.3."""

from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

import pytest
from cloneledger.domain.enums import (
    IndicatorResult,
    LocationType,
    LotStatus,
    MediaBatchWarning,
    ObservationResult,
    ReconciliationKind,
    Stage,
)
from cloneledger.domain.lineage import LineageCycleError, LineageGraph, LineageNode, LotEdge
from cloneledger.domain.lots import (
    LotCounts,
    can_allocate,
    child_generation,
    derive_status,
    needs_generation_override,
)
from cloneledger.domain.media import MediaBatch, SterilizationCycle, media_batch_warnings
from cloneledger.domain.observations import Observation, detection_delay_days
from cloneledger.domain.sessions import (
    OutputDraft,
    SessionError,
    SessionInput,
    SessionOutput,
    check_session,
    close_session,
    lots_over_generation_cap,
    multiplication_rates,
)
from cloneledger.domain.setup import can_contain, check_stages, preserves_generation_by_default
from factories import T0
from hypothesis import given
from hypothesis import strategies as st

CHANGES = st.lists(
    st.tuples(st.sampled_from(["create", "consume", "discard", "dispatch"]), st.integers(0, 1000)),
    max_size=20,
)


def apply(changes: list[tuple[str, int]]) -> LotCounts:
    counts = LotCounts()
    for name, units in changes:
        counts = getattr(counts, name)(units)
    return counts


# Counts


@given(CHANGES)
def test_counts_are_conserved_and_never_negative(changes: list[tuple[str, int]]) -> None:
    counts = apply(changes)
    total = {name: sum(u for n, u in changes if n == name) for name, _ in changes}
    used = sum(units for name, units in total.items() if name != "create")
    assert counts.units_current - counts.units_shortfall == total.get("create", 0) - used
    assert counts.units_current >= 0
    assert counts.units_shortfall >= 0
    assert 0 in (counts.units_current, counts.units_shortfall)


@given(CHANGES, st.randoms())
def test_counts_do_not_depend_on_the_order_of_sync(changes, random) -> None:  # type: ignore[no-untyped-def]
    shuffled = list(changes)
    random.shuffle(shuffled)
    assert apply(shuffled) == apply(changes)


def test_negative_units_are_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        LotCounts().consume(-1)


@pytest.mark.parametrize(
    ("counts", "quarantined", "expected"),
    [
        (LotCounts(10), False, LotStatus.ACTIVE),
        (LotCounts(10), True, LotStatus.QUARANTINED),
        (LotCounts(10, units_consumed=10), False, LotStatus.DEPLETED),
        (LotCounts(10, units_consumed=10), True, LotStatus.DEPLETED),
        (LotCounts(10, units_consumed=4, units_discarded=6), False, LotStatus.DEPLETED),
        (LotCounts(10, units_discarded=10), False, LotStatus.DISCARDED),
        (LotCounts(10, units_discarded=1, units_dispatched=9), False, LotStatus.DISPATCHED),
    ],
)
def test_status(counts: LotCounts, quarantined: bool, expected: LotStatus) -> None:
    assert derive_status(counts, quarantined=quarantined) is expected


def test_only_active_lots_can_be_allocated() -> None:
    assert [status for status in LotStatus if can_allocate(status)] == [LotStatus.ACTIVE]


# Generation


@given(st.lists(st.integers(0, 50), min_size=1), st.booleans())
def test_child_generation(parents: list[int], preserving: bool) -> None:
    expected = max(parents) + (0 if preserving else 1)
    assert child_generation(parents, generation_preserving=preserving) == expected


def test_generation_cap() -> None:
    assert not needs_generation_override(8, 8)
    assert needs_generation_override(9, 8)
    assert not needs_generation_override(99, None)


# Sessions


def uid(number: int) -> UUID:
    return UUID(int=number)


A, B = uid(101), uid(102)


def draft(lot: int, genotype: UUID = A, units: int = 10, **kwargs: object) -> OutputDraft:
    return OutputDraft(
        lot_id=uid(lot),
        code="00000000",
        genotype_id=genotype,
        stage=Stage.MULTIPLICATION,
        media_batch_id=uid(200),
        units=units,
        vessel_count=1,
        **kwargs,  # type: ignore[arg-type]
    )


def test_pooled_parents_are_matched_by_genotype() -> None:
    inputs = [
        SessionInput(uid(1), A, 2, 10),
        SessionInput(uid(2), A, 5, 10),
        SessionInput(uid(3), B, 1, 10),
    ]
    first, second, rooted = close_session(
        inputs, [draft(11), draft(12, B), draft(13, B, generation_preserving=True)]
    )
    assert (first.parent_lot_ids, first.generation) == ((uid(1), uid(2)), 6)
    assert (second.parent_lot_ids, second.generation) == ((uid(3),), 2)
    assert rooted.generation == 1
    assert check_session(inputs, [first, second, rooted]) == []
    assert lots_over_generation_cap([first, second], 5) == [uid(11)]


@pytest.mark.parametrize(
    "bad",
    [draft(11, B), draft(11, parent_lot_ids=(uid(9),)), draft(11, B, parent_lot_ids=(uid(1),))],
)
def test_impossible_parentage_cannot_be_entered(bad: OutputDraft) -> None:
    with pytest.raises(SessionError):
        close_session([SessionInput(uid(1), A, 0, 10)], [bad])


def test_recorded_sessions_are_checked_without_raising() -> None:
    inputs = [SessionInput(uid(1), A, 2, 10)]

    def recorded(lot: int, generation: int, genotype: UUID, *parents: UUID) -> SessionOutput:
        return SessionOutput(
            lot_id=uid(lot),
            code="00000000",
            genotype_id=genotype,
            stage=Stage.MULTIPLICATION,
            media_batch_id=uid(200),
            units=1,
            vessel_count=1,
            generation=generation,
            generation_preserving=False,
            parent_lot_ids=parents,
        )

    issues = check_session(
        inputs,
        [
            recorded(11, 7, A, uid(1)),
            recorded(12, 3, B, uid(1)),
            recorded(13, 3, A),
            recorded(14, 3, A, uid(9)),
            recorded(1, 3, A, uid(1)),
            recorded(15, 3, A, uid(1)),
            recorded(15, 3, A, uid(1)),
        ],
    )
    assert {issue.lot_id for issue in issues} == {uid(n) for n in (11, 12, 13, 14, 1, 15)}
    assert {issue.kind for issue in issues} == {ReconciliationKind.INVALID_SESSION}


def test_multiplication_rate_is_per_genotype() -> None:
    inputs = [SessionInput(uid(1), A, 2, 10), SessionInput(uid(2), B, 2, 4)]
    outputs = close_session(inputs, [draft(11, units=20), draft(12, units=15), draft(13, B)])
    assert multiplication_rates(inputs, outputs) == {A: Fraction(7, 2), B: Fraction(5, 2)}
    assert multiplication_rates([], outputs) == {}


# Lineage


EDGES = st.lists(st.tuples(st.integers(0, 12), st.integers(0, 12)), max_size=40)


@given(EDGES)
def test_graph_never_becomes_cyclic(pairs: list[tuple[int, int]]) -> None:
    graph = LineageGraph()
    for parent, child in pairs:
        try:
            graph.add_edge(LotEdge(uid(parent), uid(child), uid(99)))
        except LineageCycleError:
            assert parent == child or uid(parent) in graph.descendants([uid(child)])
    for number in range(13):
        assert uid(number) not in graph.descendants([uid(number)])


@given(EDGES, st.sets(st.integers(0, 12)))
def test_quarantine_is_closed_under_descent(
    pairs: list[tuple[int, int]], implicated: set[int]
) -> None:
    graph = LineageGraph()
    for number in range(13):
        graph.add_lot(LineageNode(uid(number), 0, media_batch_id=uid(500 + (number in implicated))))
    for parent, child in pairs:
        if parent < child:  # always acyclic
            graph.add_edge(LotEdge(uid(parent), uid(child), uid(99)))
    selected = graph.quarantine_set(lambda node: node.media_batch_id == uid(501))
    assert selected >= {uid(number) for number in implicated}
    assert graph.descendants(selected) <= selected
    for lot_id in selected - {uid(number) for number in implicated}:
        assert graph.ancestors([lot_id]) & {uid(number) for number in implicated}


# Media and observations


def test_media_batch_warnings() -> None:
    def cycle(result: IndicatorResult, hours: int) -> SterilizationCycle:
        return SterilizationCycle(uid(1), T0 + timedelta(hours=hours), result)

    w = MediaBatchWarning
    batch = MediaBatch(uid(2), T0, measured_ph=Decimal("5.7"))
    good, bad = cycle(IndicatorResult.PASS, 1), cycle(IndicatorResult.FAIL, 2)
    ph = Decimal("5.8")
    assert media_batch_warnings(batch, [good], target_ph=ph) == []
    assert media_batch_warnings(batch, [], target_ph=ph) == [w.NOT_STERILIZED]
    assert media_batch_warnings(batch, [bad, good], target_ph=ph) == [w.INDICATOR_FAILED]
    assert media_batch_warnings(batch, [good], target_ph=Decimal("5.2")) == [w.PH_OFF_TARGET]
    early = cycle(IndicatorResult.PASS, -1)
    assert media_batch_warnings(batch, [early], target_ph=None) == [
        w.STERILIZED_BEFORE_PREPARED,
        w.UNKNOWN_RECIPE_VERSION,
    ]


# Setup


def test_location_tree_rules() -> None:
    t = LocationType
    assert can_contain(None, t.ROOM)
    assert can_contain(t.RACK, t.SHELF)
    assert can_contain(t.ROOM, t.HOOD)
    assert not can_contain(None, t.POSITION)
    assert not can_contain(t.SHELF, t.RACK)
    for kind in t:
        assert not can_contain(kind, kind)


def test_protocol_stage_rules() -> None:
    check_stages([Stage.INITIATION, Stage.MULTIPLICATION, Stage.ROOTING])
    with pytest.raises(ValueError, match="at least one"):
        check_stages([])
    with pytest.raises(ValueError, match="once"):
        check_stages([Stage.ROOTING, Stage.ROOTING])
    assert [s for s in Stage if not preserves_generation_by_default(s)] == [Stage.MULTIPLICATION]


def test_detection_delay_uses_the_first_contamination() -> None:
    def seen(days: int, **findings: int) -> Observation:
        return Observation(
            uid(1),
            T0 + timedelta(days=days),
            40,
            {ObservationResult(name): units for name, units in findings.items()},
        )

    observations = [
        seen(9, bacterial_contamination=2),
        seen(3, browning=4),
        seen(5, fungal_contamination=1),
    ]
    assert detection_delay_days(T0, observations) == 5
    assert detection_delay_days(T0, [seen(3, browning=4)]) is None
    with pytest.raises(ValueError, match="exceed"):
        seen(1, browning=41)
