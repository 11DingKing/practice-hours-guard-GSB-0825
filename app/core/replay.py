from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .clock import (
    intersect,
    lesson_units,
    merge_segments_with_sources,
    split_by_school_day,
    subtract_interval,
)

PLAN_DEFINED = "PLAN_DEFINED"
STUDENT_ENROLLED = "STUDENT_ENROLLED"
ACTIVITY_DEFINED = "ACTIVITY_DEFINED"
CHECKIN = "CHECKIN"
MENTOR_CONFIRM = "MENTOR_CONFIRM"
CORRECTION = "CORRECTION"

INTERNSHIP = "INTERNSHIP"
REGULAR = "REGULAR"

LEAVE = "LEAVE"
VOID = "VOID"

VALID = "valid"
PENDING = "pending"


@dataclass(frozen=True)
class Event:
    """A single append-only input event. All instants are integer epoch seconds (UTC)."""

    seq: int
    event_id: str
    event_type: str
    plan_version: str
    occurred_at: int
    payload: dict[str, Any]


def _new_state() -> dict:
    return {
        "plans": {},
        "students": {},
        "activities": {},
        "checkins": {},
        "days": {},
        "errors": [],
    }


def _error(state: dict, event_id: str, message: str) -> None:
    state["errors"].append({"event_id": event_id, "error": message})


def _apply_plan_defined(state: dict, ev: Event) -> None:
    p = ev.payload
    tzname = p.get("timezone")
    if not tzname:
        _error(state, ev.event_id, "PLAN_DEFINED missing timezone")
        return
    state["plans"][ev.plan_version] = {
        "timezone": tzname,
        "major": p.get("major"),
        "required_lesson_units": int(p.get("required_lesson_units", 0)),
        "student_ids": set(),
    }


def _apply_student_enrolled(state: dict, ev: Event) -> None:
    sid = ev.payload.get("student_id")
    if not sid:
        _error(state, ev.event_id, "STUDENT_ENROLLED missing student_id")
        return
    state["students"][(ev.plan_version, sid)] = {
        "name": ev.payload.get("student_name"),
        "plan_version": ev.plan_version,
    }
    plan = state["plans"].get(ev.plan_version)
    if plan is not None:
        plan["student_ids"].add(sid)


def _apply_activity_defined(state: dict, ev: Event) -> None:
    aid = ev.payload.get("activity_id")
    if not aid:
        _error(state, ev.event_id, "ACTIVITY_DEFINED missing activity_id")
        return
    state["activities"][(ev.plan_version, aid)] = {
        "kind": ev.payload.get("activity_kind", REGULAR),
        "title": ev.payload.get("title"),
    }


def _apply_checkin(state: dict, ev: Event) -> None:
    p = ev.payload
    sid = p.get("student_id")
    aid = p.get("activity_id")
    start = p.get("start_epoch")
    end = p.get("end_epoch")
    if not sid or not aid or start is None or end is None:
        _error(state, ev.event_id, "CHECKIN missing student_id/activity_id/start/end")
        return
    if end <= start:
        _error(state, ev.event_id, "CHECKIN end must be after start")
        return
    plan = state["plans"].get(ev.plan_version)
    tzname = plan["timezone"] if plan else None
    if tzname is None:
        _error(state, ev.event_id, f"plan {ev.plan_version!r} not defined; attributing school days by UTC")
        pieces = split_by_school_day(start, end, "UTC")
    else:
        pieces = split_by_school_day(start, end, tzname)
    state["checkins"][ev.event_id] = {
        "event_id": ev.event_id,
        "plan_version": ev.plan_version,
        "student_id": sid,
        "activity_id": aid,
        "start": start,
        "end": end,
        "occurred_at": ev.occurred_at,
        "pieces": pieces,
        "removals": [],
        "confirmed": False,
        "confirmed_by": None,
        "mentor_id": None,
    }


def _apply_mentor_confirm(state: dict, ev: Event) -> None:
    target_id = ev.payload.get("target_event_id")
    target = state["checkins"].get(target_id)
    if target is None:
        _error(state, ev.event_id, f"MENTOR_CONFIRM targets unknown checkin {target_id!r}")
        return
    if target["plan_version"] != ev.plan_version:
        _error(state, ev.event_id, f"MENTOR_CONFIRM crosses plan versions (target {target_id!r})")
        return
    target["confirmed"] = True
    target["confirmed_by"] = ev.event_id
    target["mentor_id"] = ev.payload.get("mentor_id")


def _apply_correction(state: dict, ev: Event) -> None:
    p = ev.payload
    target_id = p.get("target_event_id")
    target = state["checkins"].get(target_id)
    if target is None:
        _error(state, ev.event_id, f"CORRECTION targets unknown checkin {target_id!r}")
        return
    if target["plan_version"] != ev.plan_version:
        _error(state, ev.event_id, f"CORRECTION crosses plan versions (target {target_id!r})")
        return
    cs = p.get("start_epoch", target["start"])
    ce = p.get("end_epoch", target["end"])
    cs = max(cs, target["start"])
    ce = min(ce, target["end"])
    if ce <= cs:
        _error(state, ev.event_id, f"CORRECTION interval does not overlap checkin {target_id!r}")
        return
    for piece in target["pieces"]:
        overlap = intersect((piece["start"], piece["end"]), (cs, ce))
        if overlap is None:
            continue
        target["removals"].append(
            {
                "event_id": ev.event_id,
                "kind": p.get("correction_kind", VOID),
                "reason": p.get("reason"),
                "occurred_at": ev.occurred_at,
                "date": piece["date"],
                "start": overlap[0],
                "end": overlap[1],
                "seconds": overlap[1] - overlap[0],
            }
        )


def _effective_pieces(checkin: dict) -> list[dict]:
    """Original school-day pieces with correction removals subtracted (append-only replay)."""
    removals = sorted(
        checkin["removals"], key=lambda r: (r["date"], r["start"], r["event_id"])
    )
    out: list[dict] = []
    for piece in checkin["pieces"]:
        intervals = [(piece["start"], piece["end"])]
        for rem in removals:
            if rem["date"] != piece["date"]:
                continue
            intervals = [
                seg
                for iv in intervals
                for seg in subtract_interval(iv, (rem["start"], rem["end"]))
            ]
        for s, e in intervals:
            out.append({"date": piece["date"], "start": s, "end": e, "seconds": e - s})
    return out


def _compute(state: dict) -> None:
    buckets: dict[tuple, dict] = {}
    for cid in sorted(state["checkins"]):
        c = state["checkins"][cid]
        pv = c["plan_version"]
        sid = c["student_id"]
        activity = state["activities"].get((pv, c["activity_id"]))
        if activity is None:
            _error(state, cid, f"checkin references unknown activity {c['activity_id']!r}; treated as REGULAR")
        kind = activity["kind"] if activity else REGULAR
        needs_confirmation = kind == INTERNSHIP
        bucket = PENDING if needs_confirmation and not c["confirmed"] else VALID
        for piece in _effective_pieces(c):
            key = (pv, sid, piece["date"])
            slot = buckets.setdefault(key, {VALID: [], PENDING: []})
            slot[bucket].append((piece["start"], piece["end"], cid))
    days: dict[tuple, dict] = {}
    for (pv, sid, date), slot in sorted(buckets.items()):
        valid_segments = merge_segments_with_sources(slot[VALID])
        pending_segments = merge_segments_with_sources(slot[PENDING])
        days[(pv, sid, date)] = {
            "date": date,
            "valid_segments": valid_segments,
            "pending_segments": pending_segments,
            "valid_seconds": sum(seg["seconds"] for seg in valid_segments),
            "pending_seconds": sum(seg["seconds"] for seg in pending_segments),
        }
    state["days"] = days


def replay(events: Iterable[Event]) -> dict:
    """Replay append-only events into a computed state.

    Registration events (plan / student / activity) are folded first so that
    out-of-order ingestion never changes the result; checkins are registered
    next and confirmations/corrections are matched by target event id, which
    makes the replay independent of arrival order and fully deterministic.
    """
    ordered = sorted(events, key=lambda e: (e.seq, e.event_id))
    state = _new_state()
    for ev in ordered:
        if ev.event_type == PLAN_DEFINED:
            _apply_plan_defined(state, ev)
        elif ev.event_type == STUDENT_ENROLLED:
            _apply_student_enrolled(state, ev)
        elif ev.event_type == ACTIVITY_DEFINED:
            _apply_activity_defined(state, ev)
    for ev in ordered:
        if ev.event_type == CHECKIN:
            _apply_checkin(state, ev)
    for ev in ordered:
        if ev.event_type == MENTOR_CONFIRM:
            _apply_mentor_confirm(state, ev)
        elif ev.event_type == CORRECTION:
            _apply_correction(state, ev)
    _compute(state)
    return state


def plan_student_ids(state: dict, plan_version: str) -> list[str]:
    ids = set(state["plans"].get(plan_version, {}).get("student_ids", set()))
    ids.update(sid for (pv, sid) in state["students"] if pv == plan_version)
    ids.update(sid for (pv, sid, _d) in state["days"] if pv == plan_version)
    return sorted(ids)


def build_student_view(state: dict, plan_version: str, student_id: str) -> dict:
    plan = state["plans"].get(plan_version)
    student = state["students"].get((plan_version, student_id), {})
    day_entries = [
        state["days"][key]
        for key in sorted(state["days"])
        if key[0] == plan_version and key[1] == student_id
    ]
    valid_seconds = sum(d["valid_seconds"] for d in day_entries)
    pending_seconds = sum(d["pending_seconds"] for d in day_entries)
    units = lesson_units(valid_seconds)
    required = plan["required_lesson_units"] if plan else None
    days = []
    for d in day_entries:
        days.append(
            {
                "date": d["date"],
                "valid_seconds": d["valid_seconds"],
                "pending_seconds": d["pending_seconds"],
                "lesson_units": lesson_units(d["valid_seconds"]),
                "valid_segments": d["valid_segments"],
                "pending_segments": d["pending_segments"],
            }
        )
    return {
        "plan_version": plan_version,
        "student_id": student_id,
        "student_name": student.get("name"),
        "major": plan["major"] if plan else None,
        "timezone": plan["timezone"] if plan else None,
        "required_lesson_units": required,
        "valid_seconds": valid_seconds,
        "pending_seconds": pending_seconds,
        "lesson_units": units,
        "requirement_met": required is not None and units >= required,
        "days": days,
    }
