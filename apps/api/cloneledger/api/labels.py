"""Printing labels for locations, hoods, worker badges and media batches."""

from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Response
from pydantic import AfterValidator, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from cloneledger.api.common import Body, find_row
from cloneledger.api.deps import SettingsDep, TenantSessionDep, requires
from cloneledger.api.setup import check_timezone
from cloneledger.auth.policy import Permission
from cloneledger.db.models import Location, MediaBatchRow, Recipe, RecipeVersion, Worker
from cloneledger.labels.model import Label
from cloneledger.labels.pdf import render_pdf
from cloneledger.labels.zpl import render_zpl

router = APIRouter(prefix="/labels", tags=["labels"])

MAX_LABELS = 1_000


class LabelKind(StrEnum):
    LOCATION = "location"
    WORKER = "worker"
    MEDIA_BATCH = "media_batch"


class LabelFormat(StrEnum):
    PDF = "pdf"
    ZPL = "zpl"


class LabelItem(Body):
    kind: LabelKind
    id: UUID
    copies: Annotated[int, Field(ge=1, le=50)] = 1


class LabelRequest(Body):
    format: LabelFormat
    items: Annotated[list[LabelItem], Field(min_length=1, max_length=200)]
    timezone: Annotated[str, AfterValidator(check_timezone)] = "Asia/Kolkata"
    """For the preparation date on media batch labels."""

    @model_validator(mode="after")
    def _limit(self) -> Self:
        if sum(item.copies for item in self.items) > MAX_LABELS:
            raise ValueError(f"at most {MAX_LABELS} labels at once")
        return self


@router.post(
    "",
    dependencies=[Depends(requires(Permission.RECORD_PRODUCTION))],
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}, "application/zpl": {}}}},
)
def render_labels(body: LabelRequest, session: TenantSessionDep, settings: SettingsDep) -> Response:
    labels = []
    for item in body.items:
        labels += [_label(session, item, ZoneInfo(body.timezone))] * item.copies
    if body.format is LabelFormat.ZPL:
        return Response(render_zpl(labels, settings.trace_base_url), media_type="application/zpl")
    return Response(render_pdf(labels, settings.trace_base_url), media_type="application/pdf")


def _label(session: Session, item: LabelItem, zone: ZoneInfo) -> Label:
    if item.kind is LabelKind.WORKER:
        worker = find_row(session, Worker, item.id)
        return Label(worker.badge_code, (worker.name,))
    if item.kind is LabelKind.LOCATION:
        location = find_row(session, Location, item.id)
        parents = []
        parent_id = location.parent_id
        while parent_id is not None:
            parent = find_row(session, Location, parent_id)
            parents.append(parent.name)
            parent_id = parent.parent_id
        return Label(location.code, (location.name, " / ".join(reversed(parents))))
    batch = find_row(session, MediaBatchRow, item.id)
    recipe = session.execute(
        select(Recipe.name, RecipeVersion.version)
        .join(RecipeVersion, RecipeVersion.recipe_id == Recipe.id)
        .where(RecipeVersion.id == batch.recipe_version_id)
    ).one_or_none()
    prepared_on = batch.prepared_at.astimezone(zone).date().isoformat()
    name = f"{recipe.name} v{recipe.version}" if recipe else ""
    return Label(batch.code, (name, prepared_on))
