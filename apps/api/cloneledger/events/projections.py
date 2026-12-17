"""Handlers that turn events into the current-state tables.

Rules for a handler:
- It uses only the event and the projection tables, never the clock or random values.
  Otherwise a rebuild would not reproduce the live tables.
- It never raises because of what a fact says. A fact that does not fit opens a
  reconciliation task (R9).
- It accepts events in any order, because phones sync late.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from cloneledger.db.lineage import descendants
from cloneledger.db.models import (
    PROJECTION_TABLES,
    DiscardRow,
    LotCountsRow,
    LotEdgeRow,
    LotMoveRow,
    LotRow,
    MediaBatchRow,
    ObservationFindingRow,
    ObservationRow,
    QuarantineLotRow,
    QuarantineRow,
    ReconciliationTaskRow,
    SessionInputRow,
    SessionMultiplicationRow,
    SterilizationCycleRow,
    SterilizationLoadRow,
    TransferSessionRow,
)
from cloneledger.domain.enums import (
    DiscardReason,
    LotOrigin,
    LotStatus,
    ReconciliationKind,
    ReconciliationStatus,
)
from cloneledger.domain.lots import LotCounts, derive_status, needs_generation_override
from cloneledger.domain.sessions import (
    SessionInput,
    SessionOutput,
    check_session,
    multiplication_rates,
)
from cloneledger.events import schemas as ev
from cloneledger.ids import derived_id


@dataclass(frozen=True, slots=True)
class AppliedEvent:
    org_id: UUID
    event_id: UUID
    payload: ev.Payload
    occurred_at: datetime
    recorded_at: datetime


type Handler[P: ev.Payload] = Callable[["Projector", P], None]

HANDLERS: dict[type[ev.Payload], Handler[Any]] = {}


def handles[P: ev.Payload](payload_type: type[P]) -> Callable[[Handler[P]], Handler[P]]:
    def register(handler: Handler[P]) -> Handler[P]:
        if payload_type in HANDLERS:
            raise RuntimeError(f"duplicate handler for {payload_type.__name__}")
        HANDLERS[payload_type] = handler
        return handler

    return register


def apply_event(session: Session, event: AppliedEvent) -> None:
    HANDLERS[type(event.payload)](Projector(session, event), event.payload)


def clear_projections(session: Session, org_id: UUID) -> None:
    for table in PROJECTION_TABLES:
        session.execute(delete(table).where(table.org_id == org_id))


def snapshot_projections(session: Session, org_id: UUID) -> dict[str, list[tuple[Any, ...]]]:
    """Every projection row of an organization, for comparing live tables with a rebuild."""
    return {
        table.__tablename__: [
            tuple(row)
            for row in session.execute(
                select(table.__table__)
                .where(table.org_id == org_id)
                .order_by(*table.__mapper__.primary_key)
            )
        ]
        for table in PROJECTION_TABLES
    }


class Projector:
    """Shared steps for the handlers, bound to one event."""

    def __init__(self, session: Session, event: AppliedEvent) -> None:
        self.session = session
        self.event = event
        self.org_id = event.org_id

    def insert(self, table: type[Any], **values: Any) -> bool:
        """Insert a row. Returns False if its key is already taken."""
        result = self.session.execute(
            insert(table)
            .values(org_id=self.org_id, **values)
            .on_conflict_do_nothing()
            .returning(table.org_id)
        )
        return result.first() is not None

    def insert_record(self, table: type[Any], **values: Any) -> bool:
        """Insert a recorded item by `id`, and flag a second one with the same ID."""
        inserted = self.insert(table, **values)
        if not inserted:
            self.open_task(
                ReconciliationKind.DUPLICATE_RECORD,
                f"{table.__tablename__} {values['id']} was already recorded",
            )
        return inserted

    # Reconciliation tasks

    def open_task(
        self,
        kind: ReconciliationKind,
        message: str,
        *,
        lot_id: UUID | None = None,
        conflicting_event_id: UUID | None = None,
    ) -> None:
        self.insert(
            ReconciliationTaskRow,
            id=derived_id(self.event.event_id, kind, lot_id, message),
            kind=kind.value,
            status=ReconciliationStatus.OPEN.value,
            lot_id=lot_id,
            event_id=self.event.event_id,
            conflicting_event_id=conflicting_event_id,
            message=message,
            opened_at=self.event.recorded_at,
        )

    def clear_tasks(self, kind: ReconciliationKind, lot_id: UUID) -> None:
        self.session.execute(
            update(ReconciliationTaskRow)
            .where(
                ReconciliationTaskRow.org_id == self.org_id,
                ReconciliationTaskRow.lot_id == lot_id,
                ReconciliationTaskRow.kind == kind.value,
                ReconciliationTaskRow.status == ReconciliationStatus.OPEN.value,
            )
            .values(status=ReconciliationStatus.CLEARED.value, closed_at=self.event.recorded_at)
        )

    # Lots

    def find_lot(self, lot_id: UUID) -> Any | None:
        return self.session.execute(
            select(LotRow.__table__).where(LotRow.org_id == self.org_id, LotRow.id == lot_id)
        ).one_or_none()

    def require_lot(self, lot_id: UUID) -> Any | None:
        """Look up a lot that a fact mentions, and flag it if it has not arrived."""
        lot = self.find_lot(lot_id)
        if lot is None:
            self.open_task(
                ReconciliationKind.UNKNOWN_LOT, "the lot is not recorded yet", lot_id=lot_id
            )
        return lot

    def create_lot(
        self,
        line: ev.LotRegistered | ev.SessionOutputLine,
        *,
        origin: LotOrigin,
        mother_stock_id: UUID | None = None,
        session_id: UUID | None = None,
        location_id: UUID | None = None,
    ) -> bool:
        existing = self.find_lot(line.lot_id)
        if existing is not None:
            self.open_task(
                ReconciliationKind.DUPLICATE_RECORD,
                "a lot with this ID was already recorded",
                lot_id=line.lot_id,
                conflicting_event_id=existing.created_event_id,
            )
            return False
        self._check_code(line)
        self.insert(
            LotRow,
            id=line.lot_id,
            code=line.code,
            origin=origin.value,
            genotype_id=line.genotype_id,
            mother_stock_id=mother_stock_id,
            stage=line.stage.value,
            generation=line.generation,
            media_batch_id=line.media_batch_id,
            vessel_count=line.vessel_count,
            created_session_id=session_id,
            created_event_id=self.event.event_id,
            created_at=self.event.occurred_at,
            location_id=location_id,
            is_quarantined=False,
            status=LotStatus.ACTIVE.value,
        )
        # Facts about this lot may have arrived before it did.
        self.clear_tasks(ReconciliationKind.UNKNOWN_LOT, line.lot_id)
        self._check_early_children(line)
        self.refresh_location(line.lot_id)
        self.change_counts(line.lot_id, lambda counts: counts.create(line.units))
        self.refresh_quarantine(line.lot_id)
        return True

    def _check_code(self, line: ev.LotRegistered | ev.SessionOutputLine) -> None:
        other = self.session.execute(
            select(LotRow.created_event_id)
            .where(LotRow.org_id == self.org_id, LotRow.code == line.code)
            .order_by(LotRow.created_at, LotRow.id)
            .limit(1)
        ).scalar_one_or_none()
        if other is not None:
            self.open_task(
                ReconciliationKind.DUPLICATE_CODE,
                f"label code {line.code} is on another lot too",
                lot_id=line.lot_id,
                conflicting_event_id=other,
            )

    def _check_early_children(self, line: ev.LotRegistered | ev.SessionOutputLine) -> None:
        children = self.session.execute(
            select(LotRow.genotype_id, LotRow.generation)
            .join(
                LotEdgeRow,
                (LotEdgeRow.org_id == LotRow.org_id) & (LotEdgeRow.child_lot_id == LotRow.id),
            )
            .where(LotRow.org_id == self.org_id, LotEdgeRow.parent_lot_id == line.lot_id)
        ).all()
        if any(
            child.genotype_id != line.genotype_id or child.generation < line.generation
            for child in children
        ):
            self.open_task(
                ReconciliationKind.LINEAGE_MISMATCH,
                "genotype or generation does not fit a lot already cut from this one",
                lot_id=line.lot_id,
            )

    def change_counts(
        self, lot_id: UUID, change: Callable[[LotCounts], LotCounts], *, is_use: bool = False
    ) -> None:
        """Update the totals of a lot, and open or clear a shortfall task."""
        self.insert(
            LotCountsRow,
            lot_id=lot_id,
            units_created=0,
            units_consumed=0,
            units_discarded=0,
            units_dispatched=0,
            units_current=0,
            units_shortfall=0,
        )
        where = (LotCountsRow.org_id == self.org_id, LotCountsRow.lot_id == lot_id)
        row = self.session.execute(select(LotCountsRow.__table__).where(*where)).one()
        before = _totals(row)
        after = change(before)
        self.session.execute(
            update(LotCountsRow)
            .where(*where)
            .values(
                units_created=after.units_created,
                units_consumed=after.units_consumed,
                units_discarded=after.units_discarded,
                units_dispatched=after.units_dispatched,
                units_current=after.units_current,
                units_shortfall=after.units_shortfall,
                last_use_event_id=self.event.event_id if is_use else row.last_use_event_id,
            )
        )
        lot = self.find_lot(lot_id)
        if lot is None:
            return  # an unknown_lot task is open; the shortfall is judged when the lot arrives
        if after.units_shortfall == 0:
            self.clear_tasks(ReconciliationKind.COUNT_SHORTFALL, lot_id)
        else:
            self.open_task(
                ReconciliationKind.COUNT_SHORTFALL,
                f"{after.units_shortfall} more units were used than the lot held",
                lot_id=lot_id,
                conflicting_event_id=row.last_use_event_id,
            )
        self._update_lot(lot_id, status=derive_status(after, quarantined=lot.is_quarantined).value)

    def discard(
        self,
        discard_id: UUID,
        lot_id: UUID,
        units: int,
        reason: DiscardReason,
        session_id: UUID | None = None,
    ) -> None:
        self.require_lot(lot_id)
        self.insert(
            DiscardRow,
            id=discard_id,
            lot_id=lot_id,
            session_id=session_id,
            units=units,
            reason=reason.value,
            occurred_at=self.event.occurred_at,
        )
        self.change_counts(lot_id, lambda counts: counts.discard(units), is_use=True)

    def refresh_location(self, lot_id: UUID) -> None:
        """The latest move by lab time wins, whatever order the moves arrived in."""
        latest = self.session.execute(
            select(LotMoveRow.to_location_id)
            .where(LotMoveRow.org_id == self.org_id, LotMoveRow.lot_id == lot_id)
            .order_by(LotMoveRow.occurred_at.desc(), LotMoveRow.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest is not None:
            self._update_lot(lot_id, location_id=latest)

    def refresh_quarantine(self, lot_id: UUID) -> None:
        if self.find_lot(lot_id) is None:
            return
        active = self.session.execute(
            select(QuarantineRow.id)
            .join(
                QuarantineLotRow,
                (QuarantineLotRow.org_id == QuarantineRow.org_id)
                & (QuarantineLotRow.quarantine_id == QuarantineRow.id),
            )
            .where(
                QuarantineRow.org_id == self.org_id,
                QuarantineLotRow.lot_id == lot_id,
                QuarantineRow.released_at.is_(None),
            )
            .limit(1)
        ).first()
        quarantined = active is not None
        counts = self.session.execute(
            select(LotCountsRow.__table__).where(
                LotCountsRow.org_id == self.org_id, LotCountsRow.lot_id == lot_id
            )
        ).one()
        self._update_lot(
            lot_id,
            is_quarantined=quarantined,
            status=derive_status(_totals(counts), quarantined=quarantined).value,
        )

    def add_edge(self, parent_lot_id: UUID, child_lot_id: UUID, session_id: UUID) -> None:
        # Children are new lots, so the search below is nearly always empty.
        if parent_lot_id == child_lot_id or parent_lot_id in descendants(
            self.session, self.org_id, [child_lot_id]
        ):
            self.open_task(
                ReconciliationKind.LINEAGE_CYCLE,
                f"lot {parent_lot_id} is recorded as both ancestor and descendant",
                lot_id=child_lot_id,
            )
            return
        self.insert(
            LotEdgeRow,
            parent_lot_id=parent_lot_id,
            child_lot_id=child_lot_id,
            session_id=session_id,
        )

    def _update_lot(self, lot_id: UUID, **values: Any) -> None:
        self.session.execute(
            update(LotRow).where(LotRow.org_id == self.org_id, LotRow.id == lot_id).values(**values)
        )


def _totals(row: Any) -> LotCounts:
    return LotCounts(
        units_created=row.units_created,
        units_consumed=row.units_consumed,
        units_discarded=row.units_discarded,
        units_dispatched=row.units_dispatched,
    )


@handles(ev.SterilizationCycleRecorded)
def _cycle_recorded(project: Projector, data: ev.SterilizationCycleRecorded) -> None:
    inserted = project.insert_record(
        SterilizationCycleRow,
        id=data.cycle_id,
        event_id=project.event.event_id,
        autoclave_location_id=data.autoclave_location_id,
        started_at=data.started_at,
        temperature_c=data.temperature_c,
        duration_min=data.duration_min,
        indicator_result=data.indicator_result.value,
        document_ids=list(data.document_ids),
    )
    if inserted:
        for batch_id in data.media_batch_ids:
            project.insert(SterilizationLoadRow, cycle_id=data.cycle_id, media_batch_id=batch_id)


@handles(ev.MediaBatchPrepared)
def _media_batch_prepared(project: Projector, data: ev.MediaBatchPrepared) -> None:
    project.insert_record(
        MediaBatchRow,
        id=data.media_batch_id,
        event_id=project.event.event_id,
        code=data.code,
        recipe_version_id=data.recipe_version_id,
        prepared_by_worker_id=data.prepared_by_worker_id,
        prepared_at=project.event.occurred_at,
        volume_l=data.volume_l,
        measured_ph=data.measured_ph,
        measured_ec=data.measured_ec,
        vessel_count=data.vessel_count,
    )


@handles(ev.LotRegistered)
def _lot_registered(project: Projector, data: ev.LotRegistered) -> None:
    project.create_lot(
        data,
        origin=data.origin,
        mother_stock_id=data.mother_stock_id,
        location_id=data.location_id,
    )


@handles(ev.TransferSessionStarted)
def _session_started(project: Projector, data: ev.TransferSessionStarted) -> None:
    inserted = project.insert(
        TransferSessionRow,
        id=data.session_id,
        worker_id=data.worker_id,
        hood_id=data.hood_id,
        started_at=project.event.occurred_at,
        started_event_id=project.event.event_id,
        scanned_lot_ids=list(data.input_lot_ids),
        scanned_media_batch_ids=list(data.media_batch_ids),
    )
    if inserted:
        return
    # The close may have arrived first. It already holds worker, hood and times.
    completed = project.session.execute(
        update(TransferSessionRow)
        .where(
            TransferSessionRow.org_id == project.org_id,
            TransferSessionRow.id == data.session_id,
            TransferSessionRow.started_event_id.is_(None),
        )
        .values(
            started_event_id=project.event.event_id,
            scanned_lot_ids=list(data.input_lot_ids),
            scanned_media_batch_ids=list(data.media_batch_ids),
        )
        .returning(TransferSessionRow.id)
    ).first()
    if completed is None:
        project.open_task(
            ReconciliationKind.DUPLICATE_RECORD,
            f"transfer session {data.session_id} was already started",
        )


@handles(ev.TransferSessionClosed)
def _session_closed(project: Projector, data: ev.TransferSessionClosed) -> None:
    already_closed_by = _closing_event(project, data.session_id)
    if already_closed_by is not None:
        # Counting both would double the output. The supervisor voids or corrects one.
        project.open_task(
            ReconciliationKind.SESSION_CLOSED_TWICE,
            f"transfer session {data.session_id} was closed twice; this close is not counted",
            conflicting_event_id=already_closed_by,
        )
        return

    session_values = {
        "worker_id": data.worker_id,
        "hood_id": data.hood_id,
        "started_at": data.started_at,
        "ended_at": project.event.occurred_at,
        "closed_event_id": project.event.event_id,
    }
    project.session.execute(
        insert(TransferSessionRow)
        .values(org_id=project.org_id, id=data.session_id, **session_values)
        .on_conflict_do_update(index_elements=["org_id", "id"], set_=session_values)
    )

    inputs = [SessionInput(**line.model_dump()) for line in data.inputs]
    outputs = [
        SessionOutput(**line.model_dump(exclude={"max_generation", "generation_override_reason"}))
        for line in data.outputs
    ]
    for issue in check_session(inputs, outputs):
        project.open_task(issue.kind, issue.message, lot_id=issue.lot_id)

    for line in inputs:
        _consume_input(project, data.session_id, line)
    for index, item in enumerate(data.discards):
        project.discard(
            derived_id(project.event.event_id, "discard", index),
            item.lot_id,
            item.units,
            item.reason,
            session_id=data.session_id,
        )
    for output in data.outputs:
        if project.create_lot(output, origin=LotOrigin.TRANSFER, session_id=data.session_id):
            for parent_lot_id in output.parent_lot_ids:
                project.add_edge(parent_lot_id, output.lot_id, data.session_id)
        if (
            needs_generation_override(output.generation, output.max_generation)
            and output.generation_override_reason is None
        ):
            project.open_task(
                ReconciliationKind.GENERATION_CAP_EXCEEDED,
                f"generation {output.generation} is above the cap of {output.max_generation}",
                lot_id=output.lot_id,
            )
    for genotype_id, rate in multiplication_rates(inputs, outputs).items():
        project.insert(
            SessionMultiplicationRow,
            session_id=data.session_id,
            genotype_id=genotype_id,
            rate=(Decimal(rate.numerator) / rate.denominator).quantize(Decimal("0.0001")),
        )


def _closing_event(project: Projector, session_id: UUID) -> UUID | None:
    return project.session.execute(
        select(TransferSessionRow.closed_event_id).where(
            TransferSessionRow.org_id == project.org_id, TransferSessionRow.id == session_id
        )
    ).scalar_one_or_none()


def _consume_input(project: Projector, session_id: UUID, line: SessionInput) -> None:
    lot = project.require_lot(line.lot_id)
    if lot is not None and (lot.genotype_id, lot.generation) != (
        line.genotype_id,
        line.generation,
    ):
        project.open_task(
            ReconciliationKind.LINEAGE_MISMATCH,
            "the session recorded another genotype or generation than the lot has",
            lot_id=line.lot_id,
            conflicting_event_id=lot.created_event_id,
        )
    # One lot can be scanned twice in a session; the units add up.
    statement = insert(SessionInputRow).values(
        org_id=project.org_id,
        session_id=session_id,
        lot_id=line.lot_id,
        units_consumed=line.units_consumed,
    )
    project.session.execute(
        statement.on_conflict_do_update(
            index_elements=["org_id", "session_id", "lot_id"],
            set_={
                "units_consumed": SessionInputRow.units_consumed + statement.excluded.units_consumed
            },
        )
    )
    project.change_counts(
        line.lot_id, lambda counts: counts.consume(line.units_consumed), is_use=True
    )


@handles(ev.ObservationRecorded)
def _observation_recorded(project: Projector, data: ev.ObservationRecorded) -> None:
    project.require_lot(data.lot_id)
    inserted = project.insert_record(
        ObservationRow,
        id=data.observation_id,
        lot_id=data.lot_id,
        occurred_at=project.event.occurred_at,
        units_inspected=data.units_inspected,
        document_ids=list(data.document_ids),
    )
    if inserted:
        for line in data.findings:
            project.insert(
                ObservationFindingRow,
                observation_id=data.observation_id,
                result=line.result.value,
                units=line.units,
            )


@handles(ev.LotDiscarded)
def _lot_discarded(project: Projector, data: ev.LotDiscarded) -> None:
    project.discard(project.event.event_id, data.lot_id, data.units, data.reason)


@handles(ev.LotMoved)
def _lot_moved(project: Projector, data: ev.LotMoved) -> None:
    project.require_lot(data.lot_id)
    project.insert(
        LotMoveRow,
        id=project.event.event_id,
        lot_id=data.lot_id,
        to_location_id=data.to_location_id,
        occurred_at=project.event.occurred_at,
    )
    project.refresh_location(data.lot_id)


@handles(ev.LotsQuarantined)
def _lots_quarantined(project: Projector, data: ev.LotsQuarantined) -> None:
    started = {"reason": data.reason, "started_at": project.event.occurred_at}
    written = project.session.execute(
        insert(QuarantineRow)
        .values(org_id=project.org_id, id=data.quarantine_id, **started)
        .on_conflict_do_update(
            index_elements=["org_id", "id"],
            set_=started,
            where=QuarantineRow.started_at.is_(None),  # only the release had arrived
        )
        .returning(QuarantineRow.id)
    ).first()
    if written is None:
        project.open_task(
            ReconciliationKind.DUPLICATE_RECORD,
            f"quarantine {data.quarantine_id} was already recorded",
        )
        return
    for lot_id in dict.fromkeys(data.lot_ids):
        project.require_lot(lot_id)
        project.insert(QuarantineLotRow, quarantine_id=data.quarantine_id, lot_id=lot_id)
        project.refresh_quarantine(lot_id)


@handles(ev.QuarantineReleased)
def _quarantine_released(project: Projector, data: ev.QuarantineReleased) -> None:
    released = {"released_at": project.event.occurred_at}
    project.session.execute(
        insert(QuarantineRow)
        .values(org_id=project.org_id, id=data.quarantine_id, **released)
        .on_conflict_do_update(index_elements=["org_id", "id"], set_=released)
    )
    lot_ids = project.session.execute(
        select(QuarantineLotRow.lot_id).where(
            QuarantineLotRow.org_id == project.org_id,
            QuarantineLotRow.quarantine_id == data.quarantine_id,
        )
    ).scalars()
    for lot_id in lot_ids.all():
        project.refresh_quarantine(lot_id)


@handles(ev.ReconciliationResolved)
def _reconciliation_resolved(project: Projector, data: ev.ReconciliationResolved) -> None:
    project.session.execute(
        update(ReconciliationTaskRow)
        .where(
            ReconciliationTaskRow.org_id == project.org_id,
            ReconciliationTaskRow.id == data.task_id,
            ReconciliationTaskRow.status == ReconciliationStatus.OPEN.value,
        )
        .values(
            status=ReconciliationStatus.RESOLVED.value,
            closed_at=project.event.recorded_at,
            resolution_note=data.note,
        )
    )


@handles(ev.EventVoided)
def _event_voided(project: Projector, data: ev.EventVoided) -> None:
    """Nothing to do: `effective_events` leaves out voided events and the voids."""
