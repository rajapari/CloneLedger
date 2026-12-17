"""Lineage queries over `lot_edge` (architecture section 3.5)."""

from collections.abc import Iterable
from dataclasses import dataclass, fields
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute, Session

from cloneledger.db.models import LotEdgeRow, LotRow, SterilizationLoadRow, TransferSessionRow


@dataclass(frozen=True, slots=True)
class LotSelector:
    """Which lots a suspected cause touched. Filters combine with AND.

    `since` is inclusive and `until` exclusive. Both refer to the start of the session
    that created the lot, so a worker-day or hood-day is a one-day window in the time zone
    of the lab.
    """

    media_batch_id: UUID | None = None
    sterilization_cycle_id: UUID | None = None
    session_id: UUID | None = None
    worker_id: UUID | None = None
    hood_id: UUID | None = None
    since: datetime | None = None
    until: datetime | None = None


def ancestors(session: Session, org_id: UUID, lot_ids: Iterable[UUID]) -> set[UUID]:
    return _walk(session, org_id, lot_ids, LotEdgeRow.child_lot_id, LotEdgeRow.parent_lot_id)


def descendants(session: Session, org_id: UUID, lot_ids: Iterable[UUID]) -> set[UUID]:
    return _walk(session, org_id, lot_ids, LotEdgeRow.parent_lot_id, LotEdgeRow.child_lot_id)


def quarantine_set(session: Session, org_id: UUID, selector: LotSelector) -> set[UUID]:
    """The matching lots plus everything grown from them."""
    if all(getattr(selector, item.name) is None for item in fields(selector)):
        raise ValueError("an empty selector would quarantine the whole lab")
    query = (
        select(LotRow.id)
        .outerjoin(
            TransferSessionRow,
            (TransferSessionRow.org_id == LotRow.org_id)
            & (TransferSessionRow.id == LotRow.created_session_id),
        )
        .where(LotRow.org_id == org_id)
    )
    if selector.media_batch_id is not None:
        query = query.where(LotRow.media_batch_id == selector.media_batch_id)
    if selector.sterilization_cycle_id is not None:
        query = query.where(
            LotRow.media_batch_id.in_(
                select(SterilizationLoadRow.media_batch_id).where(
                    SterilizationLoadRow.org_id == org_id,
                    SterilizationLoadRow.cycle_id == selector.sterilization_cycle_id,
                )
            )
        )
    if selector.session_id is not None:
        query = query.where(LotRow.created_session_id == selector.session_id)
    if selector.worker_id is not None:
        query = query.where(TransferSessionRow.worker_id == selector.worker_id)
    if selector.hood_id is not None:
        query = query.where(TransferSessionRow.hood_id == selector.hood_id)
    if selector.since is not None:
        query = query.where(TransferSessionRow.started_at >= selector.since)
    if selector.until is not None:
        query = query.where(TransferSessionRow.started_at < selector.until)
    roots = set(session.execute(query).scalars())
    return roots | descendants(session, org_id, roots)


def _walk(
    session: Session,
    org_id: UUID,
    lot_ids: Iterable[UUID],
    from_column: InstrumentedAttribute[UUID],
    to_column: InstrumentedAttribute[UUID],
) -> set[UUID]:
    start = list(lot_ids)
    if not start:
        return set()
    reached = (
        select(to_column.label("lot_id"))
        .where(LotEdgeRow.org_id == org_id, from_column.in_(start))
        .cte("reached", recursive=True)
    )
    # UNION, not UNION ALL: pooled lots are reachable along several paths.
    reached = reached.union(
        select(to_column)
        .join(reached, from_column == reached.c.lot_id)
        .where(LotEdgeRow.org_id == org_id)
    )
    return set(session.execute(select(reached.c.lot_id)).scalars())
