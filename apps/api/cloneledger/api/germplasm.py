"""Germplasm: the registry of mother stock."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from cloneledger.api.common import (
    Body,
    Name,
    SetupEdit,
    SetupView,
    add_row,
    edit_row,
    list_rows,
)
from cloneledger.api.deps import TenantSessionDep, requires
from cloneledger.auth.policy import Permission
from cloneledger.auth.service import Principal
from cloneledger.db.models import MotherStock
from cloneledger.events.schemas import Text
from cloneledger.ids import new_label_code

router = APIRouter(prefix="/mother-stocks", tags=["germplasm"])

GermplasmManager = Annotated[Principal, Depends(requires(Permission.MANAGE_GERMPLASM))]


class MotherStockCreate(Body):
    genotype_id: UUID
    name: Name
    source: Name | None = None
    """Where the plant came from, for example a nursery or a field block."""
    acquired_on: date | None = None
    note: Text | None = None


class MotherStockEdit(SetupEdit):
    source: Name | None = None
    acquired_on: date | None = None
    note: Text | None = None


class MotherStockView(SetupView):
    genotype_id: UUID
    code: str
    source: str | None
    acquired_on: date | None
    note: str | None


@router.get("", dependencies=[Depends(requires(Permission.VIEW_PRODUCTION))])
def list_mother_stocks(
    session: TenantSessionDep, genotype_id: UUID | None = None
) -> list[MotherStockView]:
    rows = list_rows(session, MotherStock, genotype_id=genotype_id)
    return [MotherStockView.model_validate(row) for row in rows]


@router.post("", status_code=201)
def create_mother_stock(
    body: MotherStockCreate, session: TenantSessionDep, _: GermplasmManager
) -> MotherStockView:
    row = add_row(session, MotherStock, code=new_label_code(), **body.model_dump())
    return MotherStockView.model_validate(row)


@router.patch("/{mother_stock_id}")
def edit_mother_stock(
    mother_stock_id: UUID, body: MotherStockEdit, session: TenantSessionDep, _: GermplasmManager
) -> MotherStockView:
    """The genotype is fixed, because lots already carry it."""
    return MotherStockView.model_validate(edit_row(session, MotherStock, mother_stock_id, body))
