"""Lots: registration, lookup and lineage."""

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from cloneledger.api.common import View, find_row, unprocessable
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.api.recording import RecordBody, Recorder, record_fact
from cloneledger.auth.policy import Permission
from cloneledger.db.lineage import ancestors, descendants
from cloneledger.db.models import Genotype, LotCountsRow, LotEdgeRow, LotRow, MotherStock
from cloneledger.domain.enums import LotOrigin, LotStatus, Stage
from cloneledger.events.schemas import Generation, LabelCode, LotRegistered, Units
from cloneledger.ids import label_code_for

router = APIRouter(prefix="/lots", tags=["lots"])

CAN_VIEW = [Depends(requires(Permission.VIEW_PRODUCTION))]


class LotCountsView(BaseModel):
    units_created: int
    units_consumed: int
    units_discarded: int
    units_dispatched: int
    units_current: int
    units_shortfall: int


class LotView(View):
    code: str
    origin: LotOrigin
    genotype_id: UUID
    mother_stock_id: UUID | None
    stage: Stage
    generation: int
    media_batch_id: UUID | None
    vessel_count: int
    created_session_id: UUID | None
    created_event_id: UUID
    created_at: datetime
    location_id: UUID | None
    is_quarantined: bool
    status: LotStatus
    counts: LotCountsView | None = None


def lot_views(session: Session, lots: Sequence[LotRow]) -> list[LotView]:
    views = {lot.id: LotView.model_validate(lot) for lot in lots}
    counts = session.execute(select(LotCountsRow).where(LotCountsRow.lot_id.in_(views))).scalars()
    for row in counts:
        views[row.lot_id].counts = LotCountsView.model_validate(row, from_attributes=True)
    return list(views.values())


class LotRecord(RecordBody):
    """Replaces a line of the initiation register.

    `opening_stock` is for lots that existed before the lab started with CloneLedger.
    """

    origin: Literal[LotOrigin.INITIATION, LotOrigin.OPENING_STOCK]
    mother_stock_id: UUID | None = None
    genotype_id: UUID | None = None
    """Follows from the mother stock. Needed only for opening stock of unknown origin."""
    stage: Stage = Stage.INITIATION
    generation: Generation = 0
    units: Units
    vessel_count: Units
    media_batch_id: UUID | None = None
    location_id: UUID | None = None
    worker_id: UUID | None = None
    code: LabelCode | None = None


def _genotype(session: Session, body: LotRecord) -> UUID:
    org_id = session.info["org_id"]
    if body.mother_stock_id is not None:
        stock = session.get(MotherStock, (org_id, body.mother_stock_id))
        if stock is None:
            raise unprocessable("unknown_mother_stock")
        if body.genotype_id not in (None, stock.genotype_id):
            raise unprocessable("genotype_mismatch")
        return stock.genotype_id
    if body.origin is LotOrigin.INITIATION:
        raise unprocessable("mother_stock_required")
    if body.genotype_id is None:
        raise unprocessable("genotype_required")
    if session.get(Genotype, (org_id, body.genotype_id)) is None:
        raise unprocessable("unknown_genotype")
    return body.genotype_id


@router.post("", status_code=201)
def register_lot(body: LotRecord, session: TenantSessionDep, principal: Recorder) -> LotView:
    genotype_id = _genotype(session, body)
    if body.origin is LotOrigin.INITIATION and body.generation != 0:
        raise unprocessable("initiation_starts_at_generation_0")
    record_fact(
        session,
        principal,
        body,
        LotRegistered(
            lot_id=body.id,
            code=body.code or label_code_for(body.id),
            origin=body.origin,
            genotype_id=genotype_id,
            mother_stock_id=body.mother_stock_id,
            stage=body.stage,
            generation=body.generation,
            units=body.units,
            vessel_count=body.vessel_count,
            media_batch_id=body.media_batch_id,
            location_id=body.location_id,
        ),
        worker_id=body.worker_id,
    )
    return get_lot(body.id, session)


@router.get("", dependencies=CAN_VIEW)
def list_lots(
    session: TenantSessionDep,
    code: LabelCode | None = None,
    status: LotStatus | None = None,
    stage: Stage | None = None,
    genotype_id: UUID | None = None,
    location_id: UUID | None = None,
    created_before: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[LotView]:
    """Newest first. For the next page, pass the oldest `created_at` you have."""
    query = select(LotRow).order_by(LotRow.created_at.desc(), LotRow.id).limit(limit)
    if code is not None:
        query = query.where(LotRow.code == code)
    if status is not None:
        query = query.where(LotRow.status == status.value)
    if stage is not None:
        query = query.where(LotRow.stage == stage.value)
    if genotype_id is not None:
        query = query.where(LotRow.genotype_id == genotype_id)
    if location_id is not None:
        query = query.where(LotRow.location_id == location_id)
    if created_before is not None:
        query = query.where(LotRow.created_at < created_before)
    return lot_views(session, session.execute(query).scalars().all())


@router.get("/{lot_id}", dependencies=CAN_VIEW)
def get_lot(lot_id: UUID, session: TenantSessionDep) -> LotView:
    return lot_views(session, [find_row(session, LotRow, lot_id)])[0]


class EdgeView(BaseModel):
    parent_lot_id: UUID
    child_lot_id: UUID
    session_id: UUID


class LineageView(BaseModel):
    """The lot with everything it came from and everything grown from it."""

    lot_id: UUID
    ancestor_ids: list[UUID]
    descendant_ids: list[UUID]
    lots: list[LotView]
    edges: list[EdgeView]


@router.get("/{lot_id}/lineage", dependencies=CAN_VIEW)
def get_lineage(lot_id: UUID, session: TenantSessionDep) -> LineageView:
    find_row(session, LotRow, lot_id)
    org_id = session.info["org_id"]
    before = ancestors(session, org_id, [lot_id])
    after = descendants(session, org_id, [lot_id])
    family = before | after | {lot_id}
    lots = session.execute(
        select(LotRow).where(LotRow.id.in_(family)).order_by(LotRow.created_at, LotRow.id)
    ).scalars()
    edges = session.execute(
        select(LotEdgeRow)
        .where(LotEdgeRow.parent_lot_id.in_(family), LotEdgeRow.child_lot_id.in_(family))
        .order_by(LotEdgeRow.parent_lot_id, LotEdgeRow.child_lot_id)
    ).scalars()
    return LineageView(
        lot_id=lot_id,
        ancestor_ids=sorted(before),
        descendant_ids=sorted(after),
        lots=lot_views(session, lots.all()),
        edges=[EdgeView.model_validate(edge, from_attributes=True) for edge in edges],
    )
