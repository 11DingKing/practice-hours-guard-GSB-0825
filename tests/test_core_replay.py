from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

from app.core.clock import epoch_seconds
from app.core.replay import Event
from app.core.snapshot import build_snapshot, diff_snapshots, explain_checkin


def dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def ev(seq: int, eid: str, etype: str, pv: str, payload: dict, occurred: str = "2025-01-01T00:00:00+00:00") -> Event:
    return Event(seq, eid, etype, pv, epoch_seconds(dt(occurred)), payload)


def base_events(pv: str = "P1", tzname: str = "Asia/Shanghai", required: int = 4, activity_kind: str = "REGULAR") -> list[Event]:
    return [
        ev(1, f"{pv}-PLAN", "PLAN_DEFINED", pv,
           {"timezone": tzname, "major": "CS", "required_lesson_units": required}),
        ev(2, f"{pv}-STU", "STUDENT_ENROLLED", pv, {"student_id": "S1", "student_name": "S1"}),
        ev(3, f"{pv}-ACT", "ACTIVITY_DEFINED", pv,
           {"activity_id": "A1", "activity_kind": activity_kind, "title": "internship" if activity_kind == "INTERNSHIP" else "lab"}),
    ]


def checkin(seq: int, eid: str, start: str, end: str, *, pv: str = "P1", student: str = "S1", activity: str = "A1") -> Event:
    return ev(seq, eid, "CHECKIN", pv,
              {"student_id": student, "activity_id": activity,
               "start_epoch": epoch_seconds(dt(start)), "end_epoch": epoch_seconds(dt(end))},
              occurred=start)


def test_internship_checkin_without_mentor_confirmation_is_pending():
    events = base_events(activity_kind="INTERNSHIP")
    events.append(checkin(4, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))

    student = build_snapshot(events, "P1")["students"][0]
    assert student["valid_seconds"] == 0
    assert student["pending_seconds"] == 7200
    assert student["lesson_units"] == 0
    assert student["requirement_met"] is False
    assert student["days"][0]["pending_segments"][0]["source_event_ids"] == ["E-C1"]


def test_internship_counts_after_mentor_confirmation():
    events = base_events(activity_kind="INTERNSHIP")
    events.append(checkin(4, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))
    events.append(ev(5, "E-M1", "MENTOR_CONFIRM", "P1",
                     {"target_event_id": "E-C1", "mentor_id": "M-7"}, occurred="2025-03-04T09:00:00+08:00"))

    student = build_snapshot(events, "P1")["students"][0]
    assert student["valid_seconds"] == 7200
    assert student["pending_seconds"] == 0
    assert student["requirement_met"] is False


def test_partial_correction_removes_only_overlapping_time():
    events = base_events()
    events.append(checkin(4, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))
    events.append(ev(5, "E-LEAVE", "CORRECTION", "P1",
                     {"target_event_id": "E-C1", "correction_kind": "LEAVE", "reason": "sick leave",
                      "start_epoch": epoch_seconds(dt("2025-03-03T09:00:00+08:00")),
                      "end_epoch": epoch_seconds(dt("2025-03-03T09:30:00+08:00"))},
                     occurred="2025-03-05T00:00:00+08:00"))

    student = build_snapshot(events, "P1")["students"][0]
    assert student["valid_seconds"] == 7200 - 1800
    day = student["days"][0]
    assert [seg["seconds"] for seg in day["valid_segments"]] == [3600, 1800]

    explanation = explain_checkin(events, "P1", "S1", "E-C1")
    assert explanation["removed_seconds"] == 1800
    assert explanation["contributed_seconds"] == 5400
    assert explanation["corrections"][0]["event_id"] == "E-LEAVE"
    assert explanation["corrections"][0]["kind"] == "LEAVE"


def test_full_void_correction_zeroes_checkin():
    events = base_events()
    events.append(checkin(4, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T09:00:00+08:00"))
    events.append(ev(5, "E-VOID", "CORRECTION", "P1",
                     {"target_event_id": "E-C1", "correction_kind": "VOID", "reason": "duplicate sign-in"},
                     occurred="2025-03-05T00:00:00+08:00"))

    student = build_snapshot(events, "P1")["students"][0]
    assert student["valid_seconds"] == 0
    explanation = explain_checkin(events, "P1", "S1", "E-C1")
    assert explanation["removed_seconds"] == 3600
    assert explanation["contributed_seconds"] == 0


def test_out_of_order_correction_and_confirmation_still_replay_correctly():
    events = base_events(activity_kind="INTERNSHIP")
    events.append(ev(4, "E-LEAVE", "CORRECTION", "P1",
                     {"target_event_id": "E-C1", "correction_kind": "LEAVE",
                      "start_epoch": epoch_seconds(dt("2025-03-03T09:00:00+08:00")),
                      "end_epoch": epoch_seconds(dt("2025-03-03T09:30:00+08:00"))}))
    events.append(ev(5, "E-M1", "MENTOR_CONFIRM", "P1", {"target_event_id": "E-C1"}))
    events.append(checkin(6, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))

    student = build_snapshot(events, "P1")["students"][0]
    assert student["valid_seconds"] == 5400
    assert student["pending_seconds"] == 0


def test_replay_is_order_independent_and_deterministic():
    events = base_events()
    events.append(checkin(4, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))
    events.append(checkin(5, "E-C2", "2025-03-03T09:30:00+08:00", "2025-03-03T11:00:00+08:00"))

    canonical = json.dumps(build_snapshot(events, "P1"), sort_keys=True)
    shuffled = list(events)
    random.Random(42).shuffle(shuffled)
    assert json.dumps(build_snapshot(shuffled, "P1"), sort_keys=True) == canonical
    assert json.dumps(build_snapshot(list(reversed(events)), "P1"), sort_keys=True) == canonical


def test_10000_events_replay_is_deterministic():
    pv = "P-BULK"
    tz = timezone(timedelta(hours=8))
    events = [
        ev(1, f"{pv}-PLAN", "PLAN_DEFINED", pv,
           {"timezone": "Asia/Shanghai", "major": "CS", "required_lesson_units": 200}),
    ]
    seq = 2
    students = [f"S{i:03d}" for i in range(50)]
    for sid in students:
        events.append(ev(seq, f"{pv}-STU-{sid}", "STUDENT_ENROLLED", pv,
                         {"student_id": sid, "student_name": sid}))
        seq += 1
    events.append(ev(seq, f"{pv}-ACT", "ACTIVITY_DEFINED", pv,
                     {"activity_id": "A1", "activity_kind": "REGULAR", "title": "lab"}))
    seq += 1
    start_day = datetime(2025, 3, 3, tzinfo=tz)
    for sid in students:
        for day in range(100):
            base = start_day + timedelta(days=day)
            events.append(ev(seq, f"{sid}-D{day}-A", "CHECKIN", pv,
                             {"student_id": sid, "activity_id": "A1",
                              "start_epoch": int(base.replace(hour=8).timestamp()),
                              "end_epoch": int(base.replace(hour=9).timestamp())}))
            seq += 1
            events.append(ev(seq, f"{sid}-D{day}-B", "CHECKIN", pv,
                             {"student_id": sid, "activity_id": "A1",
                              "start_epoch": int(base.replace(hour=8, minute=30).timestamp()),
                              "end_epoch": int(base.replace(hour=9, minute=30).timestamp())}))
            seq += 1

    assert len([e for e in events if e.event_type == "CHECKIN"]) == 10000

    first = build_snapshot(events, pv)
    shuffled = list(events)
    random.Random(7).shuffle(shuffled)
    second = build_snapshot(shuffled, pv)

    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert first["totals"]["student_count"] == 50
    sample = next(s for s in first["students"] if s["student_id"] == "S000")
    assert sample["valid_seconds"] == 100 * 5400
    assert sample["lesson_units"] == 200
    assert sample["requirement_met"] is True
    assert all(len(d["valid_segments"]) == 1 for d in sample["days"])


def test_diff_snapshots_points_at_causing_events():
    events = base_events()
    events.append(checkin(4, "E-C1", "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"))
    frozen = build_snapshot(events, "P1", freeze_id="F-01", revision=1, cutoff_seq=4, frozen=True)

    events.append(ev(5, "E-C2", "CHECKIN", "P1",
                     {"student_id": "S1", "activity_id": "A1",
                      "start_epoch": epoch_seconds(dt("2025-03-04T08:00:00+08:00")),
                      "end_epoch": epoch_seconds(dt("2025-03-04T09:00:00+08:00"))}))
    head = build_snapshot(events, "P1", cutoff_seq=5)

    new_events = [{"seq": 5, "event_id": "E-C2", "event_type": "CHECKIN", "student_id": "S1"}]
    diff = diff_snapshots(frozen, head, new_events)
    change = next(c for c in diff["student_changes"] if c["student_id"] == "S1")
    assert change["deltas"]["valid_seconds"] == 3600
    # lesson_units is floor(total_seconds / 2700) on cumulative seconds:
    # base 7200s -> 2 units, head 10800s -> 4 units (no per-day floor, no floats).
    assert change["before"]["lesson_units"] == 2
    assert change["after"]["lesson_units"] == 4
    assert change["deltas"]["lesson_units"] == 2
    assert change["causing_event_ids"] == ["E-C2"]
    assert [e["event_id"] for e in diff["new_events"]] == ["E-C2"]
