from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .core.clock import epoch_seconds
from .core.replay import Event
from .models import EventRow, FreezeRow


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def row_to_event(row: EventRow) -> Event:
    return Event(
        seq=row.id,
        event_id=row.event_id,
        event_type=row.event_type,
        plan_version=row.plan_version,
        occurred_at=epoch_seconds(_as_utc(row.occurred_at)),
        payload=dict(row.payload or {}),
    )


def insert_events(session: Session, rows: list[EventRow]) -> None:
    session.add_all(rows)
    session.flush()


def list_events(
    session: Session,
    plan_version: str | None = None,
    seq_cutoff: int | None = None,
) -> list[Event]:
    stmt = select(EventRow)
    if plan_version is not None:
        stmt = stmt.where(EventRow.plan_version == plan_version)
    if seq_cutoff is not None:
        stmt = stmt.where(EventRow.id <= seq_cutoff)
    stmt = stmt.order_by(EventRow.id)
    return [row_to_event(row) for row in session.scalars(stmt).all()]


def max_event_seq(session: Session, plan_version: str) -> int | None:
    stmt = select(func.max(EventRow.id)).where(EventRow.plan_version == plan_version)
    return session.scalar(stmt)


def count_freeze_revision(session: Session, plan_version: str) -> int:
    stmt = select(func.count(FreezeRow.id)).where(FreezeRow.plan_version == plan_version)
    return int(session.scalar(stmt) or 0)


def insert_freeze(session: Session, row: FreezeRow) -> None:
    session.add(row)
    session.flush()


def get_freeze(session: Session, plan_version: str, freeze_id: str) -> FreezeRow | None:
    stmt = select(FreezeRow).where(
        FreezeRow.plan_version == plan_version, FreezeRow.freeze_id == freeze_id
    )
    return session.scalars(stmt).first()


def list_freeze_rows(session: Session, plan_version: str) -> list[FreezeRow]:
    stmt = (
        select(FreezeRow)
        .where(FreezeRow.plan_version == plan_version)
        .order_by(FreezeRow.revision)
    )
    return list(session.scalars(stmt).all())
