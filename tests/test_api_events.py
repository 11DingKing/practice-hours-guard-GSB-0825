from __future__ import annotations

from conftest import activity_event, checkin_event, plan_event, post_events, student_event


def test_batch_import_events(client):
    events = [
        plan_event("P1", "Asia/Shanghai"),
        student_event("P1", "S1"),
        activity_event("P1", "A1"),
        checkin_event("P1", "S1", "A1", "E-1",
                      "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"),
    ]
    resp = post_events(client, events)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["imported"] == 4
    assert len(body["event_ids"]) == 4


def test_duplicate_event_id_is_rejected_409(client):
    event = plan_event("P1", "Asia/Shanghai", event_id="E-DUP")
    assert post_events(client, event).status_code == 201
    resp = post_events(client, event)
    assert resp.status_code == 409
    assert "duplicate" in resp.json()["detail"].lower()


def test_duplicate_event_id_within_batch_rolls_back(client):
    events = [
        plan_event("P1", "Asia/Shanghai", event_id="E-1"),
        plan_event("P1", "Asia/Shanghai", event_id="E-1"),
    ]
    resp = post_events(client, events)
    assert resp.status_code == 409
    snapshot = client.get("/api/plans/P1/snapshot").json()
    assert snapshot["event_count"] == 0


def test_naive_timestamp_is_rejected(client):
    event = {
        "event_id": "E-NAIVE",
        "event_type": "CHECKIN",
        "plan_version": "P1",
        "occurred_at": "2025-03-03T08:00:00",
        "student_id": "S1",
        "activity_id": "A1",
        "start": "2025-03-03T08:00:00",
        "end": "2025-03-03T10:00:00",
    }
    resp = post_events(client, event)
    assert resp.status_code == 422


def test_unknown_timezone_is_rejected(client):
    event = plan_event("P1", "Mars/Olympus", event_id="E-BADTZ")
    resp = post_events(client, event)
    assert resp.status_code == 422


def test_checkin_end_before_start_is_rejected(client):
    event = checkin_event("P1", "S1", "A1", "E-BAD",
                          "2025-03-03T10:00:00+08:00", "2025-03-03T08:00:00+08:00")
    resp = post_events(client, event)
    assert resp.status_code == 422
