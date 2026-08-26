from __future__ import annotations

import threading

from conftest import activity_event, checkin_event, plan_event, post_events, student_event


def _setup_plan(client, plan_version, tzname, required=4, activity_kind="REGULAR", student="S1"):
    post_events(client, [
        plan_event(plan_version, tzname, required_lesson_units=required),
        student_event(plan_version, student),
        activity_event(plan_version, "A1", kind=activity_kind),
    ])


def _correction(event_id, plan_version, target_event_id, *, kind="VOID", reason="corrected",
                start=None, end=None, occurred="2025-03-10T09:00:00+08:00"):
    event = {
        "event_id": event_id,
        "event_type": "CORRECTION",
        "plan_version": plan_version,
        "occurred_at": occurred,
        "target_event_id": target_event_id,
        "correction_kind": kind,
        "reason": reason,
    }
    if start is not None:
        event["start"] = start
    if end is not None:
        event["end"] = end
    return event


def _freeze(client, plan_version, freeze_id):
    return client.post(f"/api/plans/{plan_version}/freezes", json={"freeze_id": freeze_id})


def _get_freeze(client, plan_version, freeze_id):
    return client.get(f"/api/plans/{plan_version}/freezes/{freeze_id}")


def _diff(client, plan_version, freeze_id, **params):
    return client.get(f"/api/plans/{plan_version}/freezes/{freeze_id}/diff", params=params)


def test_frozen_snapshot_is_immutable_when_late_correction_e09_arrives(client):
    _setup_plan(client, "P1", "Asia/Shanghai", required=4)
    post_events(client, checkin_event(
        "P1", "S1", "A1", "E-C1",
        "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00",
    ))

    resp = _freeze(client, "P1", "F-01")
    assert resp.status_code == 201, resp.text
    frozen = resp.json()
    assert frozen["kind"] == "frozen"
    assert frozen["freeze_id"] == "F-01"
    assert frozen["revision"] == 1
    assert frozen["cutoff_seq"] == 4
    assert frozen["event_count"] == 4
    assert frozen["totals"]["valid_seconds"] == 7200
    assert frozen["students"][0]["valid_seconds"] == 7200
    assert frozen["students"][0]["lesson_units"] == 2

    # A late correction E-09 arrives AFTER the freeze (full void of E-C1).
    post_events(client, _correction("E-09", "P1", "E-C1", kind="VOID",
                                    reason="sign-in voided after audit"))

    # The frozen snapshot F-01 must not change.
    frozen_after = _get_freeze(client, "P1", "F-01").json()
    assert frozen_after["totals"]["valid_seconds"] == 7200
    assert frozen_after["students"][0]["valid_seconds"] == 7200
    assert frozen_after["event_count"] == 4
    assert frozen_after["cutoff_seq"] == 4
    assert frozen_after["revision"] == 1

    # But the current (head) result reflects the correction.
    head = client.get("/api/plans/P1/snapshot").json()
    assert head["kind"] == "head"
    assert head["event_count"] == 5
    assert head["totals"]["valid_seconds"] == 0
    assert head["students"][0]["valid_seconds"] == 0

    progress = client.get("/api/students/S1/progress", params={"plan_version": "P1"}).json()
    assert progress["valid_seconds"] == 0

    # The diff against head explains exactly what E-09 changed.
    diff = _diff(client, "P1", "F-01").json()
    assert [e["event_id"] for e in diff["new_events"]] == ["E-09"]
    change = next(c for c in diff["student_changes"] if c["student_id"] == "S1")
    assert change["deltas"]["valid_seconds"] == -7200
    assert change["causing_event_ids"] == ["E-09"]


def test_late_events_enter_next_revision_and_freeze_to_freeze_diff(client):
    _setup_plan(client, "P2", "Asia/Shanghai", required=4)
    post_events(client, checkin_event(
        "P2", "S1", "A1", "E-C1",
        "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00",
    ))
    _freeze(client, "P2", "F-01")

    # Late correction after F-01.
    post_events(client, _correction(
        "E-09", "P2", "E-C1", kind="LEAVE",
        start="2025-03-03T09:00:00+08:00", end="2025-03-03T09:30:00+08:00",
    ))

    second = _freeze(client, "P2", "F-02")
    assert second.status_code == 201, second.text
    snap2 = second.json()
    assert snap2["revision"] == 2
    assert snap2["cutoff_seq"] == 5
    # 7200 - 1800 leave = 5400 valid seconds.
    assert snap2["totals"]["valid_seconds"] == 5400

    # Freeze listing is ordered by revision.
    listing = client.get("/api/plans/P2/freezes").json()["freezes"]
    assert [(f["freeze_id"], f["revision"]) for f in listing] == [("F-01", 1), ("F-02", 2)]

    # F-01 stays at the pre-correction value.
    assert _get_freeze(client, "P2", "F-01").json()["totals"]["valid_seconds"] == 7200

    # Diff between the two frozen revisions points at E-09.
    diff = _diff(client, "P2", "F-01", other_freeze_id="F-02").json()
    assert [e["event_id"] for e in diff["new_events"]] == ["E-09"]
    change = next(c for c in diff["student_changes"] if c["student_id"] == "S1")
    assert change["deltas"]["valid_seconds"] == -1800
    assert change["causing_event_ids"] == ["E-09"]

    # Diff of the newest freeze against head has no new events.
    head_diff = _diff(client, "P2", "F-02").json()
    assert head_diff["new_events"] == []
    assert head_diff["student_changes"] == []


def test_duplicate_freeze_id_is_conflict_409(client):
    _setup_plan(client, "P3", "Asia/Shanghai")
    assert _freeze(client, "P3", "F-01").status_code == 201
    resp = _freeze(client, "P3", "F-01")
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"].lower()


def test_concurrent_freeze_of_same_key_has_single_winner(client):
    from app import services
    from app.db import SessionLocal

    _setup_plan(client, "P4", "Asia/Shanghai")
    post_events(client, checkin_event(
        "P4", "S1", "A1", "E-C1",
        "2025-03-03T08:00:00+08:00", "2025-03-03T09:00:00+08:00",
    ))

    outcomes: list[tuple] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        db = SessionLocal()
        try:
            barrier.wait(timeout=15)
            snap = services.freeze_semester(db, "P4", "F-RACE")
            outcomes.append(("ok", snap["revision"]))
        except services.ConflictError as exc:
            outcomes.append(("conflict", str(exc)))
        except Exception as exc:  # pragma: no cover - reported for diagnosis
            outcomes.append(("error", type(exc).__name__, str(exc)))
        finally:
            db.close()

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    oks = [o for o in outcomes if o[0] == "ok"]
    conflicts = [o for o in outcomes if o[0] == "conflict"]
    assert len(oks) == 1, outcomes
    assert len(conflicts) == 1, outcomes

    # Exactly one frozen revision exists for the key.
    listing = client.get("/api/plans/P4/freezes").json()["freezes"]
    race = [f for f in listing if f["freeze_id"] == "F-RACE"]
    assert len(race) == 1
    assert race[0]["revision"] == 1


def test_cross_version_diff_explains_plan_config_changes(client):
    post_events(client, [
        plan_event("PA", "Asia/Shanghai", required_lesson_units=4, event_id="E-PA-PLAN"),
        student_event("PA", "S1", event_id="E-PA-STU"),
        activity_event("PA", "A1", event_id="E-PA-ACT"),
    ])
    post_events(client, checkin_event(
        "PA", "S1", "A1", "E-A1",
        "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00",
    ))
    post_events(client, [
        plan_event("PB", "America/New_York", required_lesson_units=6, event_id="E-PB-PLAN"),
        student_event("PB", "S2", event_id="E-PB-STU"),
        activity_event("PB", "A1", event_id="E-PB-ACT"),
    ])
    post_events(client, checkin_event(
        "PB", "S2", "A1", "E-B1",
        "2025-11-02T01:30:00-04:00", "2025-11-02T02:30:00-05:00",
    ))
    _freeze(client, "PA", "F-01")
    _freeze(client, "PB", "F-01")

    diff = _diff(client, "PA", "F-01", other_plan_version="PB", other_freeze_id="F-01").json()

    fields = {c["field"]: (c["base"], c["head"]) for c in diff["plan_config_changes"]}
    assert fields["timezone"] == ("Asia/Shanghai", "America/New_York")
    assert fields["required_lesson_units"] == (4, 6)
    # Cross-version comparison does not attribute within-plan "new events".
    assert diff["new_events"] == []
    assert diff["students_added"] == ["S2"]
    assert diff["students_removed"] == ["S1"]
