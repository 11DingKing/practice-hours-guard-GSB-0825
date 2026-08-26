from __future__ import annotations

from datetime import datetime

from app.core.clock import epoch_seconds, split_by_school_day
from app.core.replay import Event, replay
from app.core.snapshot import build_snapshot


def dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def make_event(seq: int, event_id: str, event_type: str, plan_version: str, payload: dict, occurred: str = "2025-01-01T00:00:00+00:00") -> Event:
    return Event(
        seq=seq,
        event_id=event_id,
        event_type=event_type,
        plan_version=plan_version,
        occurred_at=epoch_seconds(dt(occurred)),
        payload=payload,
    )


def plan_events(plan_version: str, tzname: str, required: int = 4, seq_start: int = 1) -> list[Event]:
    return [
        make_event(seq_start, f"{plan_version}-PLAN", "PLAN_DEFINED", plan_version,
                   {"timezone": tzname, "major": "CS", "required_lesson_units": required}),
        make_event(seq_start + 1, f"{plan_version}-STU", "STUDENT_ENROLLED", plan_version,
                   {"student_id": "S1", "student_name": "S1"}),
        make_event(seq_start + 2, f"{plan_version}-ACT", "ACTIVITY_DEFINED", plan_version,
                   {"activity_id": "A1", "activity_kind": "REGULAR", "title": "lab"}),
    ]


def checkin(seq: int, plan_version: str, event_id: str, start: str, end: str, student: str = "S1", activity: str = "A1") -> Event:
    return make_event(
        seq, event_id, "CHECKIN", plan_version,
        {
            "student_id": student,
            "activity_id": activity,
            "start_epoch": epoch_seconds(dt(start)),
            "end_epoch": epoch_seconds(dt(end)),
        },
        occurred=start,
    )


def test_shanghai_overlapping_checkins_union_to_10800_seconds_4_lessons():
    events = plan_events("P-SH", "Asia/Shanghai", required=4)
    events.append(checkin(4, "P-SH", "E-1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))
    events.append(checkin(5, "P-SH", "E-2", "2025-03-03T09:30:00+08:00", "2025-03-03T11:00:00+08:00"))

    snap = build_snapshot(events, "P-SH")
    student = snap["students"][0]

    assert student["valid_seconds"] == 10800
    assert student["lesson_units"] == 4
    assert student["requirement_met"] is True
    assert len(student["days"]) == 1
    day = student["days"][0]
    assert day["date"] == "2025-03-03"
    assert len(day["valid_segments"]) == 1
    assert day["valid_segments"][0]["seconds"] == 10800
    assert day["valid_segments"][0]["source_event_ids"] == ["E-1", "E-2"]


def test_new_york_fall_back_dst_uses_real_elapsed_absolute_time():
    events = plan_events("P-NY", "America/New_York", required=2)
    events.append(
        checkin(
            4, "P-NY", "E-DST",
            "2025-11-02T01:30:00-04:00",
            "2025-11-02T02:30:00-05:00",
        )
    )

    snap = build_snapshot(events, "P-NY")
    student = snap["students"][0]

    assert student["valid_seconds"] == 7200
    assert student["lesson_units"] == 2
    assert len(student["days"]) == 1
    assert student["days"][0]["date"] == "2025-11-02"
    assert student["days"][0]["valid_segments"][0]["seconds"] == 7200


def test_new_york_spring_forward_gap_uses_real_elapsed_absolute_time():
    pieces = split_by_school_day(
        epoch_seconds(dt("2025-03-09T01:30:00-05:00")),
        epoch_seconds(dt("2025-03-09T03:30:00-04:00")),
        "America/New_York",
    )
    assert len(pieces) == 1
    assert pieces[0]["seconds"] == 3600
    assert pieces[0]["date"] == "2025-03-09"


def test_cross_local_midnight_split_into_two_school_days():
    pieces = split_by_school_day(
        epoch_seconds(dt("2025-03-03T23:30:00+08:00")),
        epoch_seconds(dt("2025-03-04T00:30:00+08:00")),
        "Asia/Shanghai",
    )
    assert [p["date"] for p in pieces] == ["2025-03-03", "2025-03-04"]
    assert [p["seconds"] for p in pieces] == [1800, 1800]
    assert sum(p["seconds"] for p in pieces) == 3600


def test_leap_day_school_day_split():
    pieces = split_by_school_day(
        epoch_seconds(dt("2024-02-28T23:30:00+08:00")),
        epoch_seconds(dt("2024-02-29T00:30:00+08:00")),
        "Asia/Shanghai",
    )
    assert [p["date"] for p in pieces] == ["2024-02-28", "2024-02-29"]
    assert sum(p["seconds"] for p in pieces) == 3600


def test_cross_midnight_checkin_counts_on_both_days_in_replay():
    events = plan_events("P-X", "Asia/Shanghai", required=1)
    events.append(
        checkin(
            4, "P-X", "E-X",
            "2025-03-03T23:30:00+08:00",
            "2025-03-04T00:30:00+08:00",
        )
    )
    state = replay(events)
    student = next(s for s in build_snapshot(events, "P-X")["students"] if s["student_id"] == "S1")
    assert [d["date"] for d in student["days"]] == ["2025-03-03", "2025-03-04"]
    assert student["valid_seconds"] == 3600
    assert state["errors"] == []


def test_lesson_units_floor_never_uses_floats():
    events = plan_events("P-F", "Asia/Shanghai", required=1)
    events.append(checkin(4, "P-F", "E-F1", "2025-03-03T08:00:00+08:00", "2025-03-03T08:45:00+08:00"))
    events.append(checkin(5, "P-F", "E-F2", "2025-03-03T09:00:00+08:00", "2025-03-03T09:44:00+08:00"))

    student = build_snapshot(events, "P-F")["students"][0]
    assert student["valid_seconds"] == 2700 + 2640
    assert student["lesson_units"] == 1
    assert all(isinstance(v, int) for d in student["days"] for v in (d["valid_seconds"], d["lesson_units"]))
