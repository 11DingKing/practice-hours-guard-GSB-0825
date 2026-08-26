from __future__ import annotations

from conftest import activity_event, checkin_event, plan_event, post_events, student_event


def _setup_plan(client, plan_version: str, tzname: str, required: int = 4, activity_kind: str = "REGULAR"):
    post_events(client, [
        plan_event(plan_version, tzname, required_lesson_units=required),
        student_event(plan_version, "S1"),
        activity_event(plan_version, "A1", kind=activity_kind),
    ])


def test_shanghai_s1_progress_union_10800_seconds_4_lessons(client):
    _setup_plan(client, "P1", "Asia/Shanghai", required=4)
    post_events(client, [
        checkin_event("P1", "S1", "A1", "E-1",
                      "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"),
        checkin_event("P1", "S1", "A1", "E-2",
                      "2025-03-03T09:30:00+08:00", "2025-03-03T11:00:00+08:00"),
    ])
    resp = client.get("/api/students/S1/progress", params={"plan_version": "P1"})
    assert resp.status_code == 200, resp.text
    progress = resp.json()
    assert progress["valid_seconds"] == 10800
    assert progress["lesson_units"] == 4
    assert progress["requirement_met"] is True
    segment = progress["days"][0]["valid_segments"][0]
    assert segment["seconds"] == 10800
    assert segment["source_event_ids"] == ["E-1", "E-2"]
    assert segment["start_local"].startswith("2025-03-03T08:00")
    assert segment["end_local"].startswith("2025-03-03T11:00")
    assert segment["start_utc"].endswith("+00:00")


def test_new_york_s2_fall_back_progress_uses_absolute_elapsed_time(client):
    _setup_plan(client, "P2", "America/New_York", required=2)
    post_events(client, checkin_event("P2", "S1", "A1", "E-DST",
                                      "2025-11-02T01:30:00-04:00",
                                      "2025-11-02T02:30:00-05:00"))
    progress = client.get("/api/students/S1/progress", params={"plan_version": "P2"}).json()
    assert progress["valid_seconds"] == 7200
    assert progress["lesson_units"] == 2
    assert len(progress["days"]) == 1
    assert progress["days"][0]["date"] == "2025-11-02"


def test_cross_midnight_checkin_split_across_school_days(client):
    _setup_plan(client, "P3", "Asia/Shanghai", required=1)
    post_events(client, checkin_event("P3", "S1", "A1", "E-X",
                                      "2025-03-03T23:30:00+08:00",
                                      "2025-03-04T00:30:00+08:00"))
    progress = client.get("/api/students/S1/progress", params={"plan_version": "P3"}).json()
    assert [d["date"] for d in progress["days"]] == ["2025-03-03", "2025-03-04"]
    assert [d["valid_seconds"] for d in progress["days"]] == [1800, 1800]
    assert progress["valid_seconds"] == 3600


def test_internship_pending_then_confirmed_flow(client):
    _setup_plan(client, "P4", "Asia/Shanghai", required=2, activity_kind="INTERNSHIP")
    post_events(client, checkin_event("P4", "S1", "A1", "E-C1",
                                      "2025-03-03T08:00:00+08:00",
                                      "2025-03-03T10:00:00+08:00"))
    pending = client.get("/api/students/S1/progress", params={"plan_version": "P4"}).json()
    assert pending["valid_seconds"] == 0
    assert pending["pending_seconds"] == 7200
    assert pending["requirement_met"] is False

    confirm = {
        "event_id": "E-M1",
        "event_type": "MENTOR_CONFIRM",
        "plan_version": "P4",
        "occurred_at": "2025-03-04T09:00:00+08:00",
        "student_id": "S1",
        "target_event_id": "E-C1",
        "mentor_id": "MENTOR-9",
    }
    assert post_events(client, confirm).status_code == 201
    confirmed = client.get("/api/students/S1/progress", params={"plan_version": "P4"}).json()
    assert confirmed["valid_seconds"] == 7200
    assert confirmed["pending_seconds"] == 0

    explanation = client.get(
        "/api/students/S1/explain",
        params={"plan_version": "P4", "event_id": "E-C1"},
    ).json()
    assert explanation["confirmation"]["status"] == "CONFIRMED"
    assert explanation["confirmation"]["confirmed_by_event"] == "E-M1"
    assert explanation["contributed_seconds"] == 7200
    assert explanation["bucket"] == "valid"


def test_explain_endpoint_reports_correction_and_merging(client):
    _setup_plan(client, "P5", "Asia/Shanghai", required=4)
    post_events(client, [
        checkin_event("P5", "S1", "A1", "E-1",
                      "2025-03-03T08:00:00+08:00", "2025-03-03T10:00:00+08:00"),
        checkin_event("P5", "S1", "A1", "E-2",
                      "2025-03-03T09:30:00+08:00", "2025-03-03T11:00:00+08:00"),
    ])
    explanation = client.get(
        "/api/students/S1/explain",
        params={"plan_version": "P5", "event_id": "E-1"},
    ).json()
    assert explanation["raw_seconds"] == 7200
    assert explanation["contributed_seconds"] == 7200
    merged = explanation["school_days"][0]["merged_into"]
    assert len(merged) == 1
    assert merged[0]["seconds"] == 10800
    assert merged[0]["source_event_ids"] == ["E-1", "E-2"]


def test_progress_unknown_student_404(client):
    _setup_plan(client, "P6", "Asia/Shanghai")
    resp = client.get("/api/students/NOBODY/progress", params={"plan_version": "P6"})
    assert resp.status_code == 404
