"""Transfer room: sessions, recorded before and after the work at the hood (R2)."""

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from cloneledger.api.common import Body, View, find_row, unprocessable
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.api.lots import LotView, lot_views
from cloneledger.api.media_kitchen import batch_views
from cloneledger.api.recording import FactBody, RecordBody, Recorder, record_fact
from cloneledger.auth.policy import Permission, is_allowed
from cloneledger.db.models import (
    LotCountsRow,
    LotRow,
    MediaBatchRow,
    Protocol,
    ProtocolStage,
    ReconciliationTaskRow,
    SessionInputRow,
    SessionMultiplicationRow,
    TransferSessionRow,
)
from cloneledger.domain.enums import (
    DiscardReason,
    ReconciliationKind,
    ReconciliationStatus,
    SessionWarning,
    Stage,
)
from cloneledger.domain.lots import needs_generation_override
from cloneledger.domain.sessions import OutputDraft, SessionError, SessionInput, close_session
from cloneledger.domain.setup import preserves_generation_by_default
from cloneledger.events.schemas import (
    Generation,
    LabelCode,
    SessionDiscardLine,
    SessionInputLine,
    SessionOutputLine,
    Text,
    TransferSessionClosed,
    TransferSessionStarted,
    Units,
)
from cloneledger.ids import label_code_for

router = APIRouter(prefix="/transfer-sessions", tags=["transfer room"])

CAN_VIEW = [Depends(requires(Permission.VIEW_PRODUCTION))]


# What clients send


class SessionStart(RecordBody):
    """Replaces the opening line of the transfer register: badge, hood, lots and media."""

    worker_id: UUID
    hood_id: UUID
    input_lot_ids: Annotated[list[UUID], Field(max_length=200)] = Field(default_factory=list)
    media_batch_ids: Annotated[list[UUID], Field(max_length=50)] = Field(default_factory=list)


class InputEntry(Body):
    """`genotype_id` and `generation` are needed only for a lot the server does not know yet."""

    lot_id: UUID
    units_consumed: Units
    genotype_id: UUID | None = None
    generation: Generation | None = None


class OutputEntry(Body):
    """An output lot. Genotype, parents and generation follow from the inputs."""

    id: UUID
    stage: Stage
    media_batch_id: UUID
    units: Units
    vessel_count: Units
    parent_lot_ids: Annotated[list[UUID], Field(max_length=200)] = Field(default_factory=list)
    """Left out: every input lot of the same genotype."""
    genotype_id: UUID | None = None
    """Needed only if the inputs have several genotypes and no parents are given."""
    generation_preserving: bool | None = None
    """Left out: as the protocol says."""
    generation_override_reason: Text | None = None
    code: LabelCode | None = None


class DiscardEntry(Body):
    lot_id: UUID
    units: Units
    reason: DiscardReason


class SessionClose(FactBody):
    """Replaces the closing line of the transfer register.

    Worker, hood and start time come from the start. Give them if it was never recorded, for
    example when entering a paper register.
    """

    worker_id: UUID | None = None
    hood_id: UUID | None = None
    started_at: AwareDatetime | None = None
    inputs: Annotated[list[InputEntry], Field(max_length=200)]
    outputs: Annotated[list[OutputEntry], Field(max_length=200)] = Field(default_factory=list)
    discards: Annotated[list[DiscardEntry], Field(max_length=200)] = Field(default_factory=list)


# What they get back


class SessionWarningView(Body):
    code: SessionWarning
    id: UUID
    """The lot or media batch it is about."""


class SessionInputView(Body):
    lot_id: UUID
    units_consumed: int


class MultiplicationView(Body):
    genotype_id: UUID
    rate: Decimal


class TransferSessionView(View):
    worker_id: UUID
    hood_id: UUID
    started_at: datetime
    ended_at: datetime | None
    started_event_id: UUID | None
    closed_event_id: UUID | None
    scanned_lot_ids: list[UUID]
    scanned_media_batch_ids: list[UUID]
    warnings: list[SessionWarningView] = Field(default_factory=list)
    """Only while the session is open."""
    inputs: list[SessionInputView] = Field(default_factory=list)
    outputs: list[LotView] = Field(default_factory=list)
    multiplication: list[MultiplicationView] = Field(default_factory=list)
    needs_review: list[ReconciliationKind] = Field(default_factory=list)
    """What a supervisor has to look at. The session is recorded all the same."""


def _view(
    session: Session, row: TransferSessionRow, event_ids: Iterable[UUID] = ()
) -> TransferSessionView:
    view = TransferSessionView.model_validate(row)
    if row.closed_event_id is None:
        view.warnings = _start_warnings(session, row.scanned_lot_ids, row.scanned_media_batch_ids)
    else:
        inputs = session.execute(
            select(SessionInputRow)
            .where(SessionInputRow.session_id == row.id)
            .order_by(SessionInputRow.lot_id)
        ).scalars()
        view.inputs = [
            SessionInputView(lot_id=item.lot_id, units_consumed=item.units_consumed)
            for item in inputs
        ]
        outputs = session.execute(
            select(LotRow).where(LotRow.created_session_id == row.id).order_by(LotRow.id)
        ).scalars()
        view.outputs = lot_views(session, outputs.all())
        rates = session.execute(
            select(SessionMultiplicationRow)
            .where(SessionMultiplicationRow.session_id == row.id)
            .order_by(SessionMultiplicationRow.genotype_id)
        ).scalars()
        view.multiplication = [
            MultiplicationView(genotype_id=item.genotype_id, rate=item.rate) for item in rates
        ]
    events = {row.started_event_id, row.closed_event_id, *event_ids} - {None}
    kinds = session.execute(
        select(ReconciliationTaskRow.kind)
        .where(
            ReconciliationTaskRow.event_id.in_(events),
            ReconciliationTaskRow.status == ReconciliationStatus.OPEN.value,
        )
        .distinct()
        .order_by(ReconciliationTaskRow.kind)
    ).scalars()
    view.needs_review = [ReconciliationKind(kind) for kind in kinds]
    return view


def _start_warnings(
    session: Session, lot_ids: list[UUID], media_batch_ids: list[UUID]
) -> list[SessionWarningView]:
    lots = {
        row.id: row
        for row in session.execute(
            select(LotRow.id, LotRow.is_quarantined, LotCountsRow.units_current)
            .join(LotCountsRow, LotCountsRow.lot_id == LotRow.id)
            .where(LotRow.id.in_(lot_ids))
        )
    }
    batches = session.execute(
        select(MediaBatchRow).where(MediaBatchRow.id.in_(media_batch_ids))
    ).scalars()
    batch_warnings = {view.id: view.warnings for view in batch_views(session, batches.all())}

    found: list[tuple[SessionWarning, UUID]] = []
    for lot_id in dict.fromkeys(lot_ids):
        lot = lots.get(lot_id)
        if lot is None:
            found.append((SessionWarning.UNKNOWN_LOT, lot_id))
            continue
        if lot.is_quarantined:
            found.append((SessionWarning.LOT_QUARANTINED, lot_id))
        if lot.units_current == 0:
            found.append((SessionWarning.LOT_EMPTY, lot_id))
    for batch_id in dict.fromkeys(media_batch_ids):
        if batch_id not in batch_warnings:
            found.append((SessionWarning.UNKNOWN_MEDIA_BATCH, batch_id))
        elif batch_warnings[batch_id]:
            found.append((SessionWarning.MEDIA_BATCH_PROBLEM, batch_id))
    return [SessionWarningView(code=code, id=item_id) for code, item_id in found]


# Routes


@router.get("", dependencies=CAN_VIEW)
def list_transfer_sessions(
    session: TenantSessionDep,
    is_open: bool | None = None,
    started_before: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[TransferSessionView]:
    """Newest first. There is no filter by worker: per-worker figures are for supervisors (R7)."""
    query = (
        select(TransferSessionRow)
        .order_by(TransferSessionRow.started_at.desc(), TransferSessionRow.id)
        .limit(limit)
    )
    if is_open is not None:
        closed = TransferSessionRow.closed_event_id
        query = query.where(closed.is_(None) if is_open else closed.is_not(None))
    if started_before is not None:
        query = query.where(TransferSessionRow.started_at < started_before)
    return [_view(session, row) for row in session.execute(query).scalars().all()]


@router.get("/{session_id}", dependencies=CAN_VIEW)
def get_transfer_session(session_id: UUID, session: TenantSessionDep) -> TransferSessionView:
    return _view(session, find_row(session, TransferSessionRow, session_id))


@router.post("", status_code=201)
def start_transfer_session(
    body: SessionStart, session: TenantSessionDep, principal: Recorder
) -> TransferSessionView:
    record_fact(
        session,
        principal,
        body,
        TransferSessionStarted(
            session_id=body.id,
            worker_id=body.worker_id,
            hood_id=body.hood_id,
            input_lot_ids=tuple(body.input_lot_ids),
            media_batch_ids=tuple(body.media_batch_ids),
        ),
        worker_id=body.worker_id,
    )
    return _view(session, find_row(session, TransferSessionRow, body.id), [body.event_id])


@router.post("/{session_id}/close")
def close_transfer_session(
    session_id: UUID, body: SessionClose, session: TenantSessionDep, principal: Recorder
) -> TransferSessionView:
    """Record what came out. The output lots, with their label codes, are in the answer."""
    started = session.get(TransferSessionRow, (principal.org_id, session_id))
    worker_id = body.worker_id or (started.worker_id if started else None)
    hood_id = body.hood_id or (started.hood_id if started else None)
    started_at = body.started_at or (started.started_at if started else None)
    if worker_id is None or hood_id is None or started_at is None:
        raise unprocessable("session_start_required")

    overridden = any(item.generation_override_reason for item in body.outputs)
    if overridden and not is_allowed(principal.role, Permission.OVERRIDE_GENERATION_CAP):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="override_needs_supervisor")

    inputs = _resolve_inputs(session, body.inputs)
    outputs = _resolve_outputs(session, inputs, body.outputs)
    record_fact(
        session,
        principal,
        body,
        TransferSessionClosed(
            session_id=session_id,
            worker_id=worker_id,
            hood_id=hood_id,
            started_at=started_at,
            inputs=tuple(
                SessionInputLine(
                    lot_id=item.lot_id,
                    genotype_id=item.genotype_id,
                    generation=item.generation,
                    units_consumed=item.units_consumed,
                )
                for item in inputs
            ),
            outputs=tuple(outputs),
            discards=tuple(
                SessionDiscardLine(lot_id=item.lot_id, units=item.units, reason=item.reason)
                for item in body.discards
            ),
        ),
        worker_id=worker_id,
    )
    session.expire_all()  # the event handlers write past the rows loaded above
    row = find_row(session, TransferSessionRow, session_id)
    return _view(session, row, [body.event_id])


def _resolve_inputs(session: Session, entries: list[InputEntry]) -> list[SessionInput]:
    lots = {
        row.id: row
        for row in session.execute(
            select(LotRow.id, LotRow.genotype_id, LotRow.generation).where(
                LotRow.id.in_([entry.lot_id for entry in entries])
            )
        )
    }
    inputs = []
    for entry in entries:
        lot = lots.get(entry.lot_id)
        genotype_id, generation = entry.genotype_id, entry.generation
        if lot is not None:
            genotype_id = genotype_id or lot.genotype_id
            generation = lot.generation if generation is None else generation
        if genotype_id is None or generation is None:
            raise unprocessable("unknown_lot", lot_id=entry.lot_id)
        inputs.append(SessionInput(entry.lot_id, genotype_id, generation, entry.units_consumed))
    return inputs


def _resolve_outputs(
    session: Session, inputs: list[SessionInput], entries: list[OutputEntry]
) -> list[SessionOutputLine]:
    genotype_of = {item.lot_id: item.genotype_id for item in inputs}
    rules = _ProtocolRules(session, set(genotype_of.values()))
    drafts = []
    for entry in entries:
        genotype_id = entry.genotype_id or _genotype_from_parents(entry, genotype_of)
        preserving = entry.generation_preserving
        if preserving is None:
            preserving = rules.preserves_generation(genotype_id, entry.stage)
        drafts.append(
            OutputDraft(
                lot_id=entry.id,
                code=entry.code or label_code_for(entry.id),
                genotype_id=genotype_id,
                stage=entry.stage,
                media_batch_id=entry.media_batch_id,
                units=entry.units,
                vessel_count=entry.vessel_count,
                generation_preserving=preserving,
                parent_lot_ids=tuple(entry.parent_lot_ids),
            )
        )
    try:
        outputs = close_session(inputs, drafts)
    except SessionError as error:
        raise unprocessable(error.code, lot_id=error.lot_id) from None

    lines = []
    for output, entry in zip(outputs, entries, strict=True):
        cap = rules.max_generation(output.genotype_id)
        over_cap = needs_generation_override(output.generation, cap)
        lines.append(
            SessionOutputLine(
                lot_id=output.lot_id,
                code=output.code,
                genotype_id=output.genotype_id,
                stage=output.stage,
                generation=output.generation,
                generation_preserving=output.generation_preserving,
                max_generation=cap,
                generation_override_reason=entry.generation_override_reason if over_cap else None,
                media_batch_id=output.media_batch_id,
                units=output.units,
                vessel_count=output.vessel_count,
                parent_lot_ids=output.parent_lot_ids,
            )
        )
    return lines


def _genotype_from_parents(entry: OutputEntry, genotype_of: dict[UUID, UUID]) -> UUID:
    if any(parent not in genotype_of for parent in entry.parent_lot_ids):
        raise unprocessable("parent_not_an_input", lot_id=entry.id)
    candidates = {genotype_of[parent] for parent in entry.parent_lot_ids or genotype_of}
    if not candidates:
        raise unprocessable("no_matching_input", lot_id=entry.id)
    if len(candidates) > 1:
        raise unprocessable("genotype_required", lot_id=entry.id)
    return candidates.pop()


class _ProtocolRules:
    """The rules of the active protocols of some genotypes.

    Lots do not name a protocol. If a genotype has several active ones, the lowest cap counts,
    and a stage keeps the generation only if all of them agree.
    """

    def __init__(self, session: Session, genotype_ids: set[UUID]) -> None:
        self._caps: dict[UUID, int] = {}
        self._preserving: dict[tuple[UUID, Stage], bool] = {}
        active = (Protocol.genotype_id.in_(genotype_ids), Protocol.is_active)
        for protocol in session.execute(select(Protocol).where(*active)).scalars():
            if protocol.max_generation is not None:
                current = self._caps.get(protocol.genotype_id, protocol.max_generation)
                self._caps[protocol.genotype_id] = min(current, protocol.max_generation)
        stages = session.execute(
            select(Protocol.genotype_id, ProtocolStage.stage, ProtocolStage.generation_preserving)
            .join(ProtocolStage, ProtocolStage.protocol_id == Protocol.id)
            .where(*active)
        )
        for genotype_id, stage, preserving in stages:
            key = (genotype_id, Stage(stage))
            self._preserving[key] = self._preserving.get(key, True) and preserving

    def max_generation(self, genotype_id: UUID) -> int | None:
        return self._caps.get(genotype_id)

    def preserves_generation(self, genotype_id: UUID, stage: Stage) -> bool:
        default = preserves_generation_by_default(stage)
        return self._preserving.get((genotype_id, stage), default)
