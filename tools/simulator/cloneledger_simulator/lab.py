"""A synthetic tissue culture lab with known causes behind its contamination.

`simulate` is deterministic for a given config. It returns the events a real lab would have
recorded, plus the ground truth that analytics models must later recover.

Not simulated yet: hardening survival, temperature gradients per shelf and power cuts.
"""

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from random import Random
from uuid import UUID
from zoneinfo import ZoneInfo

from cloneledger.domain.enums import (
    DiscardReason,
    EventSource,
    IndicatorResult,
    LotOrigin,
    ObservationResult,
    Stage,
)
from cloneledger.domain.sessions import OutputDraft, SessionInput, close_session
from cloneledger.events.schemas import (
    FindingLine,
    LotDiscarded,
    LotMoved,
    LotRegistered,
    MediaBatchPrepared,
    ObservationRecorded,
    Payload,
    SessionInputLine,
    SessionOutputLine,
    SterilizationCycleRecorded,
    TransferSessionClosed,
    TransferSessionStarted,
)
from cloneledger.events.store import NewEvent
from cloneledger.ids import build_uuid7, encode_label_code


@dataclass(frozen=True, slots=True)
class LabConfig:
    seed: int = 1
    start: date = date(2026, 1, 5)
    days: int = 30
    timezone: str = "Asia/Kolkata"

    genotypes: int = 2
    mother_lines_per_genotype: int = 3
    opening_lots: int = 60
    vessels_per_lot: int = 10
    units_per_vessel: int = 4
    subculture_days: int = 28
    generation_cap: int = 8
    """Lots at the cap are moved to rooting and not multiplied again."""

    base_multiplication: float = 3.2
    multiplication_decline: float = 0.06
    """Fraction of the multiplication rate lost with each generation."""

    base_contamination: float = 0.03
    """Chance per vessel with an average worker, hood and media batch."""
    hood_risk: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    """Contamination multiplier of each hood. (1, 1, 2, 1) makes hood 3 twice as risky."""
    worker_risk: tuple[float, ...] = (0.8, 1.0, 1.0, 1.2, 1.0)
    explants_per_hour: float = 90.0

    media_batch_every_days: int = 3
    media_failure_chance: float = 0.05
    media_failure_risk: float = 6.0

    endophyte_lines: int = 1
    """Mother lines with a latent endophyte. It shows late, and only after some generations."""
    endophyte_from_generation: int = 4
    endophyte_chance: float = 0.15

    hyperhydricity_chance: float = 0.01

    devices: int = 2
    offline_chance: float = 0.2
    """Chance that a device has no network on a given day and syncs on a later one."""


@dataclass(frozen=True, slots=True)
class GroundTruth:
    """The injected causes, by ID."""

    hood_risk: dict[UUID, float]
    worker_risk: dict[UUID, float]
    failed_media_batches: frozenset[UUID]
    endophyte_mother_stocks: frozenset[UUID]


@dataclass(frozen=True, slots=True)
class SimulatedLab:
    config: LabConfig
    worker_ids: tuple[UUID, ...]
    events: list[NewEvent]
    """In the order in which things happened in the lab."""
    truth: GroundTruth

    def deliveries(self) -> list[tuple[datetime, NewEvent]]:
        """The events with their server receive time, in the order the server gets them.

        Each device sends its events in order, but an offline device falls behind the others.
        """
        zone = ZoneInfo(self.config.timezone)
        rng = Random(f"delivery-{self.config.seed}")
        offline: dict[tuple[UUID | None, date], bool] = {}
        result = []
        for event in self.events:
            if event.source is EventSource.PAPER_BACKFILL:
                result.append((datetime.combine(self.config.start, time(7), zone), event))
                continue
            day = event.occurred_at.astimezone(zone).date()
            received = event.occurred_at + timedelta(seconds=5)
            while offline.setdefault(
                (event.device_id, day), rng.random() < self.config.offline_chance
            ):
                day += timedelta(days=1)
                received = datetime.combine(day, time(7), zone)
            result.append((received, event))
        # The sort is stable, so events received together keep their device order.
        return sorted(result, key=lambda item: item[0])


@dataclass(slots=True)
class _Lot:
    lot_id: UUID
    genotype_id: UUID
    mother_stock_id: UUID
    stage: Stage
    generation: int
    created_on: date
    units: int
    hidden: list[tuple[date, ObservationResult, int]] = field(default_factory=list)
    """Contaminated vessels: the day they become visible, the kind, and their units."""

    def age(self, today: date) -> int:
        return (today - self.created_on).days


@dataclass(frozen=True, slots=True)
class _MediaBatch:
    batch_id: UUID
    failed: bool


_INSPECTION_AGES = (4, 10, 18, 25)
_DISCARD_REASONS = {
    ObservationResult.FUNGAL_CONTAMINATION: DiscardReason.FUNGAL_CONTAMINATION,
    ObservationResult.BACTERIAL_CONTAMINATION: DiscardReason.BACTERIAL_CONTAMINATION,
}


def simulate(config: LabConfig | None = None) -> SimulatedLab:
    return _Simulation(config or LabConfig()).run()


class _Simulation:
    def __init__(self, config: LabConfig) -> None:
        self.config = config
        self.rng = Random(config.seed)
        self.zone = ZoneInfo(config.timezone)
        self.now = datetime.combine(config.start, time(7), self.zone)
        self.events: list[NewEvent] = []
        self.lots: list[_Lot] = []
        self.failed_batches: set[UUID] = set()

        self.workers = self._ids(len(config.worker_risk))
        self.hoods = self._ids(len(config.hood_risk))
        self.hood_risk = dict(zip(self.hoods, config.hood_risk, strict=True))
        self.worker_risk = dict(zip(self.workers, config.worker_risk, strict=True))
        self.devices = self._ids(config.devices)
        self.shelves = self._ids(12)
        self.autoclave = self._id()
        self.recipes = {
            Stage.MULTIPLICATION: self._id(),
            Stage.ROOTING: self._id(),
        }
        self.genotypes = self._ids(config.genotypes)
        self.mother_stocks = [
            (genotype, self._id())
            for genotype in self.genotypes
            for _ in range(config.mother_lines_per_genotype)
        ]
        self.endophyte_lines = frozenset(
            stock for _, stock in self.rng.sample(self.mother_stocks, config.endophyte_lines)
        )

    def run(self) -> SimulatedLab:
        self._register_opening_stock()
        media: dict[Stage, _MediaBatch] = {}
        for offset in range(self.config.days):
            today = self.config.start + timedelta(days=offset)
            if offset % self.config.media_batch_every_days == 0:
                self.now = datetime.combine(today, time(7, 30), self.zone)
                media = {stage: self._prepare_media(stage) for stage in self.recipes}
            if today.weekday() == 6:
                continue  # closed on Sundays
            self.now = datetime.combine(today, time(9), self.zone)
            self._inspect(today)
            self._transfer(today, media)
        self.events.sort(key=lambda event: event.occurred_at)
        return SimulatedLab(
            config=self.config,
            worker_ids=tuple(self.workers),
            events=self.events,
            truth=GroundTruth(
                hood_risk=self.hood_risk,
                worker_risk=self.worker_risk,
                failed_media_batches=frozenset(self.failed_batches),
                endophyte_mother_stocks=self.endophyte_lines,
            ),
        )

    # Steps of a lab day

    def _register_opening_stock(self) -> None:
        units = self.config.vessels_per_lot * self.config.units_per_vessel
        for index in range(self.config.opening_lots):
            genotype_id, mother_stock_id = self.mother_stocks[index % len(self.mother_stocks)]
            # Spread the ages, so that some lots are due for subculture every day.
            age = index % self.config.subculture_days
            lot = _Lot(
                lot_id=self._id(),
                genotype_id=genotype_id,
                mother_stock_id=mother_stock_id,
                stage=Stage.MULTIPLICATION,
                generation=self.rng.randint(1, self.config.generation_cap - 1),
                created_on=self.config.start - timedelta(days=age),
                units=units,
            )
            self.lots.append(lot)
            self._record(
                LotRegistered(
                    lot_id=lot.lot_id,
                    code=self._code(),
                    origin=LotOrigin.OPENING_STOCK,
                    genotype_id=genotype_id,
                    mother_stock_id=mother_stock_id,
                    stage=lot.stage,
                    generation=lot.generation,
                    units=units,
                    vessel_count=self.config.vessels_per_lot,
                    location_id=self.rng.choice(self.shelves),
                ),
                device=0,
                backfilled_for=lot.created_on,
            )

    def _prepare_media(self, stage: Stage) -> _MediaBatch:
        batch = _MediaBatch(self._id(), self.rng.random() < self.config.media_failure_chance)
        if batch.failed:
            self.failed_batches.add(batch.batch_id)
        worker = self.rng.choice(self.workers)
        self._record(
            MediaBatchPrepared(
                media_batch_id=batch.batch_id,
                code=self._code(),
                recipe_version_id=self.recipes[stage],
                prepared_by_worker_id=worker,
                volume_l=Decimal(20),
                measured_ph=Decimal(round(self.rng.gauss(5.75, 0.05), 2)).quantize(Decimal("0.01")),
                vessel_count=500,
            ),
            device=0,
            worker=worker,
        )
        self._record(
            SterilizationCycleRecorded(
                cycle_id=self._id(),
                autoclave_location_id=self.autoclave,
                started_at=self.now,
                temperature_c=Decimal(121),
                duration_min=20,
                # The strip misses most failures. That is why lineage analysis is needed.
                indicator_result=IndicatorResult.FAIL
                if batch.failed and self.rng.random() < 0.2
                else IndicatorResult.PASS,
                media_batch_ids=(batch.batch_id,),
            ),
            device=0,
            worker=worker,
        )
        return batch

    def _inspect(self, today: date) -> None:
        for lot in self.lots:
            if lot.units == 0 or lot.age(today) not in _INSPECTION_AGES:
                continue
            found: dict[ObservationResult, int] = {}
            for visible_on, kind, units in lot.hidden:
                if visible_on <= today:
                    found[kind] = found.get(kind, 0) + units
            lot.hidden = [item for item in lot.hidden if item[0] > today]
            contaminated = dict(found)
            glassy = self._binomial(
                lot.units - sum(contaminated.values()), self.config.hyperhydricity_chance
            )
            if glassy:
                found[ObservationResult.HYPERHYDRICITY] = glassy
            worker = self.rng.choice(self.workers)
            self._record(
                ObservationRecorded(
                    observation_id=self._id(),
                    lot_id=lot.lot_id,
                    units_inspected=lot.units,
                    findings=tuple(
                        FindingLine(result=kind, units=units) for kind, units in found.items()
                    ),
                ),
                device=1,
                worker=worker,
            )
            for kind, units in contaminated.items():
                lot.units -= units
                self._record(
                    LotDiscarded(lot_id=lot.lot_id, units=units, reason=_DISCARD_REASONS[kind]),
                    device=1,
                    worker=worker,
                )

    def _transfer(self, today: date, media: dict[Stage, _MediaBatch]) -> None:
        due = [
            lot
            for lot in self.lots
            if lot.units > 0
            and lot.stage is Stage.MULTIPLICATION
            and lot.age(today) >= self.config.subculture_days
        ]
        # One session per genotype and pair of lots. Workers rotate over the hoods, so that
        # worker and hood effects can be told apart.
        by_kind: dict[tuple[UUID, UUID, bool], list[_Lot]] = {}
        for lot in due:
            key = (lot.genotype_id, lot.mother_stock_id, self._at_cap(lot))
            by_kind.setdefault(key, []).append(lot)
        groups = [lots[i : i + 2] for lots in by_kind.values() for i in range(0, len(lots), 2)]
        free_at = dict.fromkeys(self.hoods, datetime.combine(today, time(10), self.zone))
        for index, inputs in enumerate(groups):
            hood = min(free_at, key=lambda item: free_at[item])
            worker = self.rng.choice(self.workers)
            self.now = free_at[hood]
            self._run_session(today, inputs, worker, hood, media, device=index)
            free_at[hood] = self.now + timedelta(minutes=15)

    def _run_session(
        self,
        today: date,
        inputs: list[_Lot],
        worker: UUID,
        hood: UUID,
        media: dict[Stage, _MediaBatch],
        device: int,
    ) -> None:
        config = self.config
        to_rooting = self._at_cap(inputs[0])
        stage = Stage.ROOTING if to_rooting else Stage.MULTIPLICATION
        batch = media[stage]
        session_id = self._id()
        started_at = self.now
        self._record(
            TransferSessionStarted(
                session_id=session_id,
                worker_id=worker,
                hood_id=hood,
                input_lot_ids=tuple(lot.lot_id for lot in inputs),
                media_batch_ids=(batch.batch_id,),
            ),
            device=device,
            worker=worker,
        )

        consumed = sum(lot.units for lot in inputs)
        generation = max(lot.generation for lot in inputs)
        rate = 1.0
        if not to_rooting:
            rate = config.base_multiplication * (1 - config.multiplication_decline) ** generation
            rate *= self.rng.lognormvariate(0, 0.08)
        vessels = max(1, round(consumed * rate / config.units_per_vessel))
        session_inputs = [
            SessionInput(lot.lot_id, lot.genotype_id, lot.generation, lot.units) for lot in inputs
        ]
        drafts = []
        while vessels > 0:
            size = min(vessels, config.vessels_per_lot)
            vessels -= size
            drafts.append(
                OutputDraft(
                    lot_id=self._id(),
                    code=self._code(),
                    genotype_id=inputs[0].genotype_id,
                    stage=stage,
                    media_batch_id=batch.batch_id,
                    units=size * config.units_per_vessel,
                    vessel_count=size,
                    generation_preserving=to_rooting,
                )
            )
        outputs = close_session(session_inputs, drafts)

        self.now += timedelta(hours=consumed * rate / config.explants_per_hour)
        self._record(
            TransferSessionClosed(
                session_id=session_id,
                worker_id=worker,
                hood_id=hood,
                started_at=started_at,
                inputs=tuple(
                    SessionInputLine(
                        lot_id=item.lot_id,
                        genotype_id=item.genotype_id,
                        generation=item.generation,
                        units_consumed=item.units_consumed,
                    )
                    for item in session_inputs
                ),
                outputs=tuple(
                    SessionOutputLine(
                        lot_id=item.lot_id,
                        code=item.code,
                        genotype_id=item.genotype_id,
                        stage=item.stage,
                        generation=item.generation,
                        generation_preserving=item.generation_preserving,
                        max_generation=config.generation_cap,
                        media_batch_id=item.media_batch_id,
                        units=item.units,
                        vessel_count=item.vessel_count,
                        parent_lot_ids=item.parent_lot_ids,
                    )
                    for item in outputs
                ),
            ),
            device=device,
            worker=worker,
        )
        for lot in inputs:
            lot.units = 0
            lot.hidden.clear()

        risk = self.hood_risk[hood] * self.worker_risk[worker]
        if batch.failed:
            risk *= config.media_failure_risk
        for item in outputs:
            lot = _Lot(
                lot_id=item.lot_id,
                genotype_id=item.genotype_id,
                mother_stock_id=inputs[0].mother_stock_id,
                stage=item.stage,
                generation=item.generation,
                created_on=today,
                units=item.units,
            )
            self._contaminate(lot, item.vessel_count, risk)
            self.lots.append(lot)
            self.now += timedelta(seconds=20)
            self._record(
                LotMoved(lot_id=lot.lot_id, to_location_id=self.rng.choice(self.shelves)),
                device=device,
                worker=worker,
            )

    def _contaminate(self, lot: _Lot, vessels: int, risk: float) -> None:
        config = self.config
        has_endophyte = (
            lot.mother_stock_id in self.endophyte_lines
            and lot.generation >= config.endophyte_from_generation
        )
        for _ in range(vessels):
            if self.rng.random() < min(config.base_contamination * risk, 0.95):
                # Handling, hood and media problems show within days, mostly as fungus.
                delay = 2 + self.rng.randint(0, 6)
                kind = (
                    ObservationResult.FUNGAL_CONTAMINATION
                    if self.rng.random() < 0.7
                    else ObservationResult.BACTERIAL_CONTAMINATION
                )
            elif has_endophyte and self.rng.random() < config.endophyte_chance:
                delay = 12 + self.rng.randint(0, 12)
                kind = ObservationResult.BACTERIAL_CONTAMINATION
            else:
                continue
            visible_on = lot.created_on + timedelta(days=delay)
            lot.hidden.append((visible_on, kind, config.units_per_vessel))

    # Helpers

    def _at_cap(self, lot: _Lot) -> bool:
        return lot.generation >= self.config.generation_cap

    def _record(
        self,
        payload: Payload,
        *,
        device: int,
        worker: UUID | None = None,
        backfilled_for: date | None = None,
    ) -> None:
        occurred_at = self.now
        if backfilled_for is not None:
            occurred_at = datetime.combine(backfilled_for, time(6), self.zone)
        self.events.append(
            NewEvent(
                id=self._id(),
                payload=payload,
                occurred_at=occurred_at,
                source=EventSource.PAPER_BACKFILL if backfilled_for else EventSource.APP,
                acting_worker_id=worker,
                device_id=self.devices[device % len(self.devices)],
            )
        )
        self.now += timedelta(seconds=1)

    def _binomial(self, trials: int, chance: float) -> int:
        return sum(self.rng.random() < chance for _ in range(trials))

    def _id(self) -> UUID:
        return build_uuid7(math.floor(self.now.timestamp() * 1000), self.rng.getrandbits(74))

    def _ids(self, count: int) -> list[UUID]:
        return [self._id() for _ in range(count)]

    def _code(self) -> str:
        return encode_label_code(self.rng.getrandbits(40))
