"""Pieces shared by the routers: input types, row helpers and error answers.

Errors are codes, not sentences. The apps translate them.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from cloneledger.db.models import Base
from cloneledger.events.schemas import NO_NUL
from cloneledger.events.store import EventConflictError
from cloneledger.ids import uuid7

Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=NO_NUL),
]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class View(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID


class SetupView(View):
    name: str
    is_active: bool


class SetupEdit(Body):
    """Setup data is switched off instead of deleted, because events refer to it."""

    name: Name | None = None
    is_active: bool | None = None


def list_rows[R: Base](
    session: Session, model: type[R], *, order_by: str = "name", **filters: Any
) -> list[R]:
    """Rows of the organization. Filters that are None are ignored."""
    columns: Any = model
    query = select(model).order_by(getattr(columns, order_by), columns.id)
    for name, value in filters.items():
        if value is not None:
            query = query.where(getattr(columns, name) == value)
    return list(session.execute(query).scalars())


def find_row[R: Base](session: Session, model: type[R], row_id: UUID) -> R:
    row = session.get(model, (session.info["org_id"], row_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return row


def add_row[R: Base](session: Session, model: type[R], **values: Any) -> R:
    row = model(org_id=session.info["org_id"], id=uuid7(), **values)
    session.add(row)
    session.flush()
    session.refresh(row)
    return row


def edit_row[R: Base](session: Session, model: type[R], row_id: UUID, body: SetupEdit) -> R:
    row = find_row(session, model, row_id)
    for name, value in body.model_dump(exclude_none=True).items():
        setattr(row, name, value)
    session.flush()
    return row


def unprocessable(code: str, *, lot_id: UUID | None = None) -> HTTPException:
    """The entry cannot be recorded as it is. `lot_id` points at the line to fix."""
    detail = code if lot_id is None else {"code": code, "lot_id": str(lot_id)}
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(IntegrityError)
    def integrity_error(_: Request, error: IntegrityError) -> JSONResponse:
        answers = {
            "23505": (status.HTTP_409_CONFLICT, "already_exists"),
            "23503": (status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown_reference"),
        }
        code = getattr(error.orig, "sqlstate", None)
        if code not in answers:
            raise error
        status_code, detail = answers[code]
        return JSONResponse({"detail": detail}, status_code=status_code)

    @app.exception_handler(EventConflictError)
    def event_conflict(_: Request, error: EventConflictError) -> JSONResponse:
        return JSONResponse(
            {"detail": "event_conflict", "reason": str(error)},
            status_code=status.HTTP_409_CONFLICT,
        )
