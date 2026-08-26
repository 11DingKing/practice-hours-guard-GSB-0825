from __future__ import annotations

from typing import Iterable

from .clock import lesson_units
from .replay import (
    PENDING,
    VALID,
    Event,
    _effective_pieces,
    build_student_view,
    plan_student_ids,
    replay,
)


def build_snapshot(
    events: Iterable[Event],
    plan_version: str,
    *,
    freeze_id: str | None = None,
    revision: int | None = None,
    frozen_at: int | None = None,
    cutoff_seq: int | None = None,
    frozen: bool = False,
) -> dict:
    plan_events = [e for e in events if e.plan_version == plan_version]
    state = replay(plan_events)
    plan = state["plans"].get(plan_version, {})
    students = [
        build_student_view(state, plan_version, sid)
        for sid in plan_student_ids(state, plan_version)
    ]
    valid_seconds = sum(s["valid_seconds"] for s in students)
    pending_seconds = sum(s["pending_seconds"] for s in students)
    return {
        "kind": "frozen" if frozen else "head",
        "freeze_id": freeze_id,
        "plan_version": plan_version,
        "revision": revision,
        "major": plan.get("major"),
        "timezone": plan.get("timezone"),
        "required_lesson_units": plan.get("required_lesson_units"),
        "frozen_at": frozen_at,
        "cutoff_seq": cutoff_seq,
        "event_count": len(plan_events),
        "students": students,
        "totals": {
            "student_count": len(students),
            "requirement_met_count": sum(1 for s in students if s["requirement_met"]),
            "valid_seconds": valid_seconds,
            "pending_seconds": pending_seconds,
            "lesson_units": sum(s["lesson_units"] for s in students),
        },
        "errors": list(state["errors"]),
    }


def _student_metric(snapshot: dict, student_id: str) -> dict | None:
    for s in snapshot.get("students", []):
        if s["student_id"] == student_id:
            return {
                "valid_seconds": s["valid_seconds"],
                "pending_seconds": s["pending_seconds"],
                "lesson_units": s["lesson_units"],
                "requirement_met": s["requirement_met"],
            }
    return None


def _config_of(snapshot: dict) -> dict:
    return {
        "plan_version": snapshot.get("plan_version"),
        "major": snapshot.get("major"),
        "timezone": snapshot.get("timezone"),
        "required_lesson_units": snapshot.get("required_lesson_units"),
    }


def diff_snapshots(base: dict, head: dict, new_events: list[dict]) -> dict:
    """Explain how two snapshots differ.

    ``new_events`` are the events that entered the head revision after the base
    cutoff, each decorated with ``student_id`` (resolved via checkin targets),
    so every per-student delta can point at the events that caused it.
    """
    config_changes = []
    base_cfg, head_cfg = _config_of(base), _config_of(head)
    for field in ("major", "timezone", "required_lesson_units"):
        if base_cfg.get(field) != head_cfg.get(field):
            config_changes.append(
                {"field": field, "base": base_cfg.get(field), "head": head_cfg.get(field)}
            )

    base_ids = {s["student_id"] for s in base.get("students", [])}
    head_ids = {s["student_id"] for s in head.get("students", [])}

    causes: dict[str, list[str]] = {}
    for ev in new_events:
        sid = ev.get("student_id")
        if sid:
            causes.setdefault(sid, []).append(ev["event_id"])

    student_changes = []
    for sid in sorted(base_ids | head_ids):
        before = _student_metric(base, sid)
        after = _student_metric(head, sid)
        if before == after:
            continue
        student_changes.append(
            {
                "student_id": sid,
                "before": before,
                "after": after,
                "deltas": {
                    "valid_seconds": (after or {}).get("valid_seconds", 0)
                    - (before or {}).get("valid_seconds", 0),
                    "pending_seconds": (after or {}).get("pending_seconds", 0)
                    - (before or {}).get("pending_seconds", 0),
                    "lesson_units": (after or {}).get("lesson_units", 0)
                    - (before or {}).get("lesson_units", 0),
                },
                "causing_event_ids": sorted(causes.get(sid, [])),
            }
        )

    return {
        "base": {
            "plan_version": base.get("plan_version"),
            "freeze_id": base.get("freeze_id"),
            "revision": base.get("revision"),
            "cutoff_seq": base.get("cutoff_seq"),
        },
        "target": {
            "plan_version": head.get("plan_version"),
            "freeze_id": head.get("freeze_id"),
            "revision": head.get("revision"),
            "cutoff_seq": head.get("cutoff_seq"),
        },
        "plan_config_changes": config_changes,
        "new_events": sorted(new_events, key=lambda e: (e.get("seq", 0), e["event_id"])),
        "students_added": sorted(head_ids - base_ids),
        "students_removed": sorted(base_ids - head_ids),
        "student_changes": student_changes,
    }


def explain_checkin(
    events: Iterable[Event], plan_version: str, student_id: str, event_id: str
) -> dict:
    plan_events = [e for e in events if e.plan_version == plan_version]
    state = replay(plan_events)
    checkin = state["checkins"].get(event_id)
    if checkin is None:
        raise KeyError(f"checkin event {event_id!r} not found")
    if checkin["student_id"] != student_id:
        raise KeyError(f"checkin event {event_id!r} does not belong to student {student_id!r}")

    activity = state["activities"].get((plan_version, checkin["activity_id"]), {})
    kind = activity.get("kind", "REGULAR")
    effective = _effective_pieces(checkin)
    needs_confirmation = kind == "INTERNSHIP"
    bucket = PENDING if needs_confirmation and not checkin["confirmed"] else VALID

    day_lookup = {
        key[2]: state["days"][key]
        for key in state["days"]
        if key[0] == plan_version and key[1] == student_id
    }

    school_days = []
    for piece in effective:
        day = day_lookup.get(piece["date"])
        merged_into = []
        if day is not None:
            segments = day["valid_segments"] if bucket == VALID else day["pending_segments"]
            for seg in segments:
                if event_id in seg["source_event_ids"] and seg["start"] <= piece["start"] and piece["end"] <= seg["end"]:
                    merged_into.append(seg)
        school_days.append(
            {
                "date": piece["date"],
                "start": piece["start"],
                "end": piece["end"],
                "seconds": piece["seconds"],
                "lesson_units": lesson_units(piece["seconds"]),
                "merged_into": merged_into,
            }
        )

    removed_seconds = sum(r["seconds"] for r in checkin["removals"])
    contributed_seconds = sum(p["seconds"] for p in effective)

    return {
        "event_id": event_id,
        "plan_version": plan_version,
        "student_id": student_id,
        "activity_id": checkin["activity_id"],
        "activity_kind": kind,
        "activity_title": activity.get("title"),
        "start": checkin["start"],
        "end": checkin["end"],
        "raw_seconds": checkin["end"] - checkin["start"],
        "confirmation": {
            "required": needs_confirmation,
            "status": "CONFIRMED" if checkin["confirmed"] else ("PENDING" if needs_confirmation else "NOT_REQUIRED"),
            "confirmed_by_event": checkin["confirmed_by"],
            "mentor_id": checkin["mentor_id"],
        },
        "corrections": [
            {
                "event_id": r["event_id"],
                "kind": r["kind"],
                "reason": r["reason"],
                "date": r["date"],
                "start": r["start"],
                "end": r["end"],
                "removed_seconds": r["seconds"],
            }
            for r in sorted(checkin["removals"], key=lambda r: (r["date"], r["start"], r["event_id"]))
        ],
        "removed_seconds": removed_seconds,
        "contributed_seconds": contributed_seconds,
        "bucket": bucket,
        "school_days": school_days,
    }
