from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import repository as repo
from .core.clock import epoch_seconds, iso_local, iso_utc
from .core.replay import CHECKIN, CORRECTION, MENTOR_CONFIRM, STUDENT_ENROLLED, Event
from .core.snapshot import build_snapshot, diff_snapshots, explain_checkin
from .models import EventRow, FreezeRow
from .schemas import EventIn


class ConflictError(Exception):
    pass


class NotFoundError(Exception):
    pass


def _build_payload(ev: EventIn) -> tuple[dict, str | None]:
    t = ev.event_type
    if t == "PLAN_DEFINED":
        return (
            {
                "timezone": ev.timezone,
                "major": ev.major,
                "required_lesson_units": ev.required_lesson_units,
            },
            None,
        )
    if t == "STUDENT_ENROLLED":
        return {"student_id": ev.student_id, "student_name": ev.student_name}, ev.student_id
    if t == "ACTIVITY_DEFINED":
        return (
            {
                "activity_id": ev.activity_id,
                "activity_kind": ev.activity_kind or "REGULAR",
                "title": ev.title,
            },
            None,
        )
    if t == "CHECKIN":
        return (
            {
                "student_id": ev.student_id,
                "activity_id": ev.activity_id,
                "start_epoch": epoch_seconds(ev.start),
                "end_epoch": epoch_seconds(ev.end),
            },
            ev.student_id,
        )
    if t == "MENTOR_CONFIRM":
        payload: dict = {"target_event_id": ev.target_event_id}
        if ev.mentor_id:
            payload["mentor_id"] = ev.mentor_id
        return payload, ev.student_id
    payload = {
        "target_event_id": ev.target_event_id,
        "correction_kind": ev.correction_kind or "VOID",
        "reason": ev.reason,
    }
    if ev.start is not None:
        payload["start_epoch"] = epoch_seconds(ev.start)
    if ev.end is not None:
        payload["end_epoch"] = epoch_seconds(ev.end)
    return payload, ev.student_id


def import_events(session: Session, events_in: list[EventIn]) -> list[str]:
    rows: list[EventRow] = []
    for ev in events_in:
        payload, student_id = _build_payload(ev)
        rows.append(
            EventRow(
                event_id=ev.event_id,
                event_type=ev.event_type,
                plan_version=ev.plan_version,
                student_id=student_id,
                occurred_at=ev.occurred_at.astimezone(timezone.utc),
                payload=payload,
            )
        )
    try:
        repo.insert_events(session, rows)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError("duplicate event_id or constraint violation") from exc
    return [row.event_id for row in rows]


def _decorate_segment(seg: dict, tzname: str | None) -> dict:
    out = dict(seg)
    out["start_utc"] = iso_utc(seg["start"])
    out["end_utc"] = iso_utc(seg["end"])
    if tzname:
        out["start_local"] = iso_local(seg["start"], tzname)
        out["end_local"] = iso_local(seg["end"], tzname)
    return out


def _decorate_student(student: dict, tzname: str | None) -> dict:
    days = []
    for day in student["days"]:
        days.append(
            {
                **day,
                "valid_segments": [_decorate_segment(s, tzname) for s in day["valid_segments"]],
                "pending_segments": [
                    _decorate_segment(s, tzname) for s in day["pending_segments"]
                ],
            }
        )
    return {**student, "days": days}


def _decorate_snapshot(snap: dict) -> dict:
    tzname = snap.get("timezone")
    out = dict(snap)
    out["frozen_at_utc"] = iso_utc(snap["frozen_at"]) if snap.get("frozen_at") else None
    out["students"] = [_decorate_student(s, tzname) for s in snap["students"]]
    return out


def _head_snapshot(session: Session, plan_version: str) -> dict:
    events = repo.list_events(session, plan_version)
    cutoff = events[-1].seq if events else 0
    return build_snapshot(events, plan_version, cutoff_seq=cutoff, frozen=False)


def get_progress(session: Session, plan_version: str, student_id: str) -> dict:
    snap = _head_snapshot(session, plan_version)
    for student in snap["students"]:
        if student["student_id"] == student_id:
            return _decorate_student(student, snap.get("timezone"))
    raise NotFoundError(f"student {student_id!r} not found in plan {plan_version!r}")


def get_head_snapshot(session: Session, plan_version: str) -> dict:
    return _decorate_snapshot(_head_snapshot(session, plan_version))


def freeze_semester(session: Session, plan_version: str, freeze_id: str) -> dict:
    if repo.get_freeze(session, plan_version, freeze_id) is not None:
        raise ConflictError(f"freeze {freeze_id!r} already exists for plan {plan_version!r}")
    events = repo.list_events(session, plan_version)
    cutoff = events[-1].seq if events else 0
    revision = repo.count_freeze_revision(session, plan_version) + 1
    frozen_at = epoch_seconds(datetime.now(timezone.utc))
    snap = build_snapshot(
        events,
        plan_version,
        freeze_id=freeze_id,
        revision=revision,
        frozen_at=frozen_at,
        cutoff_seq=cutoff,
        frozen=True,
    )
    row = FreezeRow(
        plan_version=plan_version,
        freeze_id=freeze_id,
        revision=revision,
        cutoff_seq=cutoff,
        frozen_at=datetime.fromtimestamp(frozen_at, tz=timezone.utc),
        snapshot=snap,
    )
    try:
        repo.insert_freeze(session, row)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ConflictError(
            f"freeze {freeze_id!r} (or revision {revision}) already exists; "
            "a concurrent freeze may have committed first"
        ) from exc
    return _decorate_snapshot(snap)


def get_frozen_snapshot(session: Session, plan_version: str, freeze_id: str) -> dict:
    row = repo.get_freeze(session, plan_version, freeze_id)
    if row is None:
        raise NotFoundError(f"freeze {freeze_id!r} not found for plan {plan_version!r}")
    return _decorate_snapshot(row.snapshot)


def list_freezes(session: Session, plan_version: str) -> list[dict]:
    return [
        {
            "freeze_id": row.freeze_id,
            "plan_version": row.plan_version,
            "revision": row.revision,
            "cutoff_seq": row.cutoff_seq,
            "frozen_at_utc": epoch_seconds(row.frozen_at.astimezone(timezone.utc)),
        }
        for row in repo.list_freeze_rows(session, plan_version)
    ]


def _event_student_id(ev: Event, by_id: dict[str, Event]) -> str | None:
    if ev.event_type in (CHECKIN, STUDENT_ENROLLED):
        return ev.payload.get("student_id")
    if ev.event_type in (MENTOR_CONFIRM, CORRECTION):
        target = by_id.get(ev.payload.get("target_event_id"))
        if target is not None:
            return target.payload.get("student_id")
        return ev.payload.get("student_id")
    return None


def _new_event_dicts(events: list[Event], after_seq: int) -> list[dict]:
    by_id = {ev.event_id: ev for ev in events}
    out = []
    for ev in events:
        if ev.seq <= after_seq:
            continue
        out.append(
            {
                "seq": ev.seq,
                "event_id": ev.event_id,
                "event_type": ev.event_type,
                "occurred_at": ev.occurred_at,
                "occurred_at_utc": iso_utc(ev.occurred_at),
                "student_id": _event_student_id(ev, by_id),
            }
        )
    return out


def diff_freeze(
    session: Session,
    plan_version: str,
    freeze_id: str,
    other_plan_version: str | None = None,
    other_freeze_id: str | None = None,
) -> dict:
    base_row = repo.get_freeze(session, plan_version, freeze_id)
    if base_row is None:
        raise NotFoundError(f"freeze {freeze_id!r} not found for plan {plan_version!r}")
    base_snap = base_row.snapshot
    target_plan = other_plan_version or plan_version

    if other_freeze_id is not None:
        target_row = repo.get_freeze(session, target_plan, other_freeze_id)
        if target_row is None:
            raise NotFoundError(
                f"freeze {other_freeze_id!r} not found for plan {target_plan!r}"
            )
        head_snap = target_row.snapshot
        if target_plan == plan_version:
            events = repo.list_events(session, plan_version)
            new_events = [
                ev
                for ev in _new_event_dicts(events, base_row.cutoff_seq)
                if ev["seq"] <= target_row.cutoff_seq
            ]
        else:
            new_events = []
    else:
        events = repo.list_events(session, target_plan)
        cutoff = events[-1].seq if events else 0
        head_snap = build_snapshot(events, target_plan, cutoff_seq=cutoff, frozen=False)
        if target_plan == plan_version:
            new_events = _new_event_dicts(events, base_row.cutoff_seq)
        else:
            new_events = []

    return diff_snapshots(base_snap, head_snap, new_events)


def explain(session: Session, plan_version: str, student_id: str, event_id: str) -> dict:
    events = repo.list_events(session, plan_version)
    try:
        result = explain_checkin(events, plan_version, student_id, event_id)
    except KeyError as exc:
        raise NotFoundError(str(exc).strip("'")) from exc
    tzname = None
    for ev in events:
        if ev.event_type == "PLAN_DEFINED":
            tzname = ev.payload.get("timezone")
    result["start_utc"] = iso_utc(result["start"])
    result["end_utc"] = iso_utc(result["end"])
    if tzname:
        result["start_local"] = iso_local(result["start"], tzname)
        result["end_local"] = iso_local(result["end"], tzname)
    for day in result["school_days"]:
        day["start_utc"] = iso_utc(day["start"])
        day["end_utc"] = iso_utc(day["end"])
        if tzname:
            day["start_local"] = iso_local(day["start"], tzname)
            day["end_local"] = iso_local(day["end"], tzname)
        day["merged_into"] = [_decorate_segment(seg, tzname) for seg in day["merged_into"]]
    for correction in result["corrections"]:
        correction["start_utc"] = iso_utc(correction["start"])
        correction["end_utc"] = iso_utc(correction["end"])
        if tzname:
            correction["start_local"] = iso_local(correction["start"], tzname)
            correction["end_local"] = iso_local(correction["end"], tzname)
    return result
