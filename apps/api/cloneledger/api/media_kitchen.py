"""Media kitchen: recipes, media batches and sterilization cycles."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cloneledger.api.common import (
    Body,
    Name,
    SetupEdit,
    SetupView,
    View,
    add_row,
    edit_row,
    find_row,
    list_rows,
)
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.api.recording import RecordBody, Recorder, record_fact
from cloneledger.auth.policy import Permission
from cloneledger.auth.service import Principal
from cloneledger.db.models import (
    MediaBatchRow,
    Recipe,
    RecipeVersion,
    SterilizationCycleRow,
    SterilizationLoadRow,
)
from cloneledger.domain.enums import (
    ComponentKind,
    ConcentrationUnit,
    IndicatorResult,
    MediaBatchWarning,
)
from cloneledger.domain.media import MediaBatch, SterilizationCycle, media_batch_warnings
from cloneledger.events.schemas import (
    LabelCode,
    Measure,
    MediaBatchPrepared,
    SterilizationCycleRecorded,
    Text,
    Units,
)
from cloneledger.ids import LABEL_CODE_LENGTH, encode_label_code

router = APIRouter(prefix="/media", tags=["media kitchen"])

CAN_VIEW = [Depends(requires(Permission.VIEW_PRODUCTION))]
RecipeManager = Annotated[Principal, Depends(requires(Permission.MANAGE_RECIPES))]
Limit = Annotated[int, Query(ge=1, le=200)]
PH = Annotated[Decimal, Field(ge=0, le=14, max_digits=4, decimal_places=2)]


# Recipes


class Component(Body):
    name: Name
    kind: ComponentKind
    concentration: Measure
    unit: ConcentrationUnit


class RecipeVersionCreate(Body):
    components: Annotated[list[Component], Field(min_length=1, max_length=100)]
    sucrose_g_per_l: Measure
    gelling_agent: Name | None = None
    gelling_agent_g_per_l: Measure | None = None
    target_ph: PH
    note: Text | None = None

    @model_validator(mode="after")
    def _gelling(self) -> Self:
        if (self.gelling_agent is None) != (self.gelling_agent_g_per_l is None):
            raise ValueError("give the gelling agent and its amount together, or neither")
        return self


class RecipeVersionView(View):
    recipe_id: UUID
    version: int
    components: list[Component]
    sucrose_g_per_l: Decimal
    gelling_agent: str | None
    gelling_agent_g_per_l: Decimal | None
    target_ph: Decimal
    note: str | None
    created_at: datetime


class RecipeCreate(Body):
    name: Name


class RecipeView(SetupView):
    pass


@router.get("/recipes", dependencies=CAN_VIEW)
def list_recipes(session: TenantSessionDep) -> list[RecipeView]:
    return [RecipeView.model_validate(row) for row in list_rows(session, Recipe)]


@router.post("/recipes", status_code=201)
def create_recipe(body: RecipeCreate, session: TenantSessionDep, _: RecipeManager) -> RecipeView:
    return RecipeView.model_validate(add_row(session, Recipe, name=body.name))


@router.patch("/recipes/{recipe_id}")
def edit_recipe(
    recipe_id: UUID, body: SetupEdit, session: TenantSessionDep, _: RecipeManager
) -> RecipeView:
    return RecipeView.model_validate(edit_row(session, Recipe, recipe_id, body))


@router.get("/recipes/{recipe_id}/versions", dependencies=CAN_VIEW)
def list_recipe_versions(recipe_id: UUID, session: TenantSessionDep) -> list[RecipeVersionView]:
    find_row(session, Recipe, recipe_id)
    rows = list_rows(session, RecipeVersion, order_by="version", recipe_id=recipe_id)
    return [RecipeVersionView.model_validate(row) for row in rows]


@router.post("/recipes/{recipe_id}/versions", status_code=201)
def create_recipe_version(
    recipe_id: UUID, body: RecipeVersionCreate, session: TenantSessionDep, principal: RecipeManager
) -> RecipeVersionView:
    """A version never changes. To adjust a recipe, add the next version."""
    find_row(session, Recipe, recipe_id)
    # Lock the recipe, so that two people saving at once get two version numbers.
    session.execute(select(Recipe.id).where(Recipe.id == recipe_id).with_for_update())
    latest = session.execute(
        select(func.max(RecipeVersion.version)).where(RecipeVersion.recipe_id == recipe_id)
    ).scalar()
    row = add_row(
        session,
        RecipeVersion,
        recipe_id=recipe_id,
        version=(latest or 0) + 1,
        components=[item.model_dump(mode="json") for item in body.components],
        created_by=principal.user_id,
        **body.model_dump(exclude={"components"}),
    )
    return RecipeVersionView.model_validate(row)


# Media batches


class MediaBatchRecord(RecordBody):
    """Replaces a line of the media preparation register."""

    recipe_version_id: UUID
    prepared_by_worker_id: UUID
    volume_l: Measure
    measured_ph: PH | None = None
    measured_ec: Measure | None = None
    vessel_count: Units
    code: LabelCode | None = None
    """Only for a label that is already printed. Otherwise the code follows from `id`."""


class MediaBatchView(View):
    event_id: UUID
    code: str
    recipe_version_id: UUID
    prepared_by_worker_id: UUID
    prepared_at: datetime
    volume_l: Decimal
    measured_ph: Decimal | None
    measured_ec: Decimal | None
    vessel_count: int
    sterilization_cycle_ids: list[UUID] = Field(default_factory=list)
    warnings: list[MediaBatchWarning] = Field(default_factory=list)


def _batch_views(session: Session, rows: Sequence[MediaBatchRow]) -> list[MediaBatchView]:
    cycles: dict[UUID, list[SterilizationCycle]] = defaultdict(list)
    loads = session.execute(
        select(
            SterilizationLoadRow.media_batch_id,
            SterilizationCycleRow.id,
            SterilizationCycleRow.started_at,
            SterilizationCycleRow.indicator_result,
        )
        .join(SterilizationCycleRow, SterilizationCycleRow.id == SterilizationLoadRow.cycle_id)
        .where(SterilizationLoadRow.media_batch_id.in_([row.id for row in rows]))
        .order_by(SterilizationCycleRow.started_at)
    )
    for load in loads:
        cycles[load.media_batch_id].append(
            SterilizationCycle(load.id, load.started_at, IndicatorResult(load.indicator_result))
        )
    target_ph = {
        version_id: ph
        for version_id, ph in session.execute(
            select(RecipeVersion.id, RecipeVersion.target_ph).where(
                RecipeVersion.id.in_({row.recipe_version_id for row in rows})
            )
        )
    }
    views = []
    for row in rows:
        view = MediaBatchView.model_validate(row)
        view.sterilization_cycle_ids = [cycle.cycle_id for cycle in cycles[row.id]]
        view.warnings = media_batch_warnings(
            MediaBatch(row.id, row.prepared_at, row.measured_ph),
            cycles[row.id],
            target_ph=target_ph.get(row.recipe_version_id),
        )
        views.append(view)
    return views


@router.get("/batches", dependencies=CAN_VIEW)
def list_media_batches(
    session: TenantSessionDep,
    limit: Limit = 50,
    prepared_before: AwareDatetime | None = None,
) -> list[MediaBatchView]:
    """Newest first. For the next page, pass the oldest `prepared_at` you have."""
    query = select(MediaBatchRow).order_by(MediaBatchRow.prepared_at.desc(), MediaBatchRow.id)
    if prepared_before is not None:
        query = query.where(MediaBatchRow.prepared_at < prepared_before)
    return _batch_views(session, session.execute(query.limit(limit)).scalars().all())


@router.get("/batches/{batch_id}", dependencies=CAN_VIEW)
def get_media_batch(batch_id: UUID, session: TenantSessionDep) -> MediaBatchView:
    return _batch_views(session, [find_row(session, MediaBatchRow, batch_id)])[0]


@router.post("/batches", status_code=201)
def record_media_batch(
    body: MediaBatchRecord, session: TenantSessionDep, principal: Recorder
) -> MediaBatchView:
    """Record a prepared batch. Problems come back as warnings and never block it."""
    code = body.code or encode_label_code(body.id.int & (32**LABEL_CODE_LENGTH - 1))
    record_fact(
        session,
        principal,
        body,
        MediaBatchPrepared(
            media_batch_id=body.id,
            code=code,
            recipe_version_id=body.recipe_version_id,
            prepared_by_worker_id=body.prepared_by_worker_id,
            volume_l=body.volume_l,
            measured_ph=body.measured_ph,
            measured_ec=body.measured_ec,
            vessel_count=body.vessel_count,
        ),
        worker_id=body.prepared_by_worker_id,
    )
    return get_media_batch(body.id, session)


# Sterilization cycles


class SterilizationCycleRecord(RecordBody):
    """Replaces a line of the autoclave log. `occurred_at` is the start of the run."""

    autoclave_location_id: UUID
    media_batch_ids: Annotated[list[UUID], Field(max_length=200)]
    temperature_c: Measure
    duration_min: Annotated[int, Field(gt=0, le=1_440)]
    indicator_result: IndicatorResult = IndicatorResult.NOT_RECORDED


class SterilizationCycleView(View):
    event_id: UUID
    autoclave_location_id: UUID
    started_at: datetime
    temperature_c: Decimal
    duration_min: int
    indicator_result: IndicatorResult
    media_batch_ids: list[UUID] = Field(default_factory=list)


def _cycle_views(
    session: Session, rows: Sequence[SterilizationCycleRow]
) -> list[SterilizationCycleView]:
    views = {row.id: SterilizationCycleView.model_validate(row) for row in rows}
    loads = session.execute(
        select(SterilizationLoadRow.cycle_id, SterilizationLoadRow.media_batch_id)
        .where(SterilizationLoadRow.cycle_id.in_(views))
        .order_by(SterilizationLoadRow.media_batch_id)
    )
    for cycle_id, media_batch_id in loads:
        views[cycle_id].media_batch_ids.append(media_batch_id)
    return list(views.values())


@router.get("/sterilization-cycles", dependencies=CAN_VIEW)
def list_sterilization_cycles(
    session: TenantSessionDep,
    limit: Limit = 50,
    started_before: AwareDatetime | None = None,
) -> list[SterilizationCycleView]:
    """Newest first. For the next page, pass the oldest `started_at` you have."""
    query = select(SterilizationCycleRow).order_by(
        SterilizationCycleRow.started_at.desc(), SterilizationCycleRow.id
    )
    if started_before is not None:
        query = query.where(SterilizationCycleRow.started_at < started_before)
    return _cycle_views(session, session.execute(query.limit(limit)).scalars().all())


@router.get("/sterilization-cycles/{cycle_id}", dependencies=CAN_VIEW)
def get_sterilization_cycle(cycle_id: UUID, session: TenantSessionDep) -> SterilizationCycleView:
    return _cycle_views(session, [find_row(session, SterilizationCycleRow, cycle_id)])[0]


@router.post("/sterilization-cycles", status_code=201)
def record_sterilization_cycle(
    body: SterilizationCycleRecord, session: TenantSessionDep, principal: Recorder
) -> SterilizationCycleView:
    record_fact(
        session,
        principal,
        body,
        SterilizationCycleRecorded(
            cycle_id=body.id,
            autoclave_location_id=body.autoclave_location_id,
            started_at=body.occurred_at,
            temperature_c=body.temperature_c,
            duration_min=body.duration_min,
            indicator_result=body.indicator_result,
            media_batch_ids=tuple(body.media_batch_ids),
        ),
    )
    return get_sterilization_cycle(body.id, session)
