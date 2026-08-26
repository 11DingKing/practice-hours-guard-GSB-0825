from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from . import services
from .db import get_db
from .schemas import EventIn, FreezeRequest, ImportResult

router = APIRouter()


def _not_found(exc: services.NotFoundError) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


@router.post("/api/events", response_model=ImportResult, status_code=201)
def post_events(
    events: EventIn | list[EventIn], db: Session = Depends(get_db)
) -> ImportResult:
    batch = events if isinstance(events, list) else [events]
    try:
        event_ids = services.import_events(db, batch)
    except services.ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ImportResult(imported=len(event_ids), event_ids=event_ids)


@router.get("/api/students/{student_id}/progress")
def get_student_progress(
    student_id: str,
    plan_version: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return services.get_progress(db, plan_version, student_id)
    except services.NotFoundError as exc:
        raise _not_found(exc) from exc


@router.get("/api/students/{student_id}/explain")
def explain_checkin_item(
    student_id: str,
    plan_version: str = Query(..., min_length=1),
    event_id: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return services.explain(db, plan_version, student_id, event_id)
    except services.NotFoundError as exc:
        raise _not_found(exc) from exc


@router.get("/api/plans/{plan_version}/snapshot")
def get_plan_snapshot(plan_version: str, db: Session = Depends(get_db)) -> dict:
    return services.get_head_snapshot(db, plan_version)


@router.post("/api/plans/{plan_version}/freezes", status_code=201)
def post_freeze(
    plan_version: str, body: FreezeRequest, db: Session = Depends(get_db)
) -> dict:
    try:
        return services.freeze_semester(db, plan_version, body.freeze_id)
    except services.ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/api/plans/{plan_version}/freezes")
def list_plan_freezes(plan_version: str, db: Session = Depends(get_db)) -> dict:
    return {"plan_version": plan_version, "freezes": services.list_freezes(db, plan_version)}


@router.get("/api/plans/{plan_version}/freezes/{freeze_id}")
def get_freeze(
    plan_version: str, freeze_id: str, db: Session = Depends(get_db)
) -> dict:
    try:
        return services.get_frozen_snapshot(db, plan_version, freeze_id)
    except services.NotFoundError as exc:
        raise _not_found(exc) from exc


@router.get("/api/plans/{plan_version}/freezes/{freeze_id}/diff")
def get_freeze_diff(
    plan_version: str,
    freeze_id: str,
    other_plan_version: str | None = Query(default=None),
    other_freeze_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return services.diff_freeze(
            db,
            plan_version,
            freeze_id,
            other_plan_version=other_plan_version,
            other_freeze_id=other_freeze_id,
        )
    except services.NotFoundError as exc:
        raise _not_found(exc) from exc
