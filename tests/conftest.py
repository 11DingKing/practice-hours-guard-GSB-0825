from __future__ import annotations

import os
from pathlib import Path

import pytest

TEST_DB_PATH = Path(__file__).resolve().parent.parent / ".pytest-practice-hours.db"
TEST_DB_PATH.unlink(missing_ok=True)
os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{TEST_DB_PATH}"

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client


def post_events(client: TestClient, events: list[dict] | dict):
    return client.post("/api/events", json=events)


def plan_event(
    plan_version: str,
    timezone: str,
    *,
    event_id: str = "E-PLAN",
    required_lesson_units: int = 4,
    major: str = "CS",
) -> dict:
    return {
        "event_id": event_id,
        "event_type": "PLAN_DEFINED",
        "plan_version": plan_version,
        "occurred_at": "2025-01-01T00:00:00+00:00",
        "timezone": timezone,
        "major": major,
        "required_lesson_units": required_lesson_units,
    }


def student_event(plan_version: str, student_id: str, *, event_id: str | None = None, name: str | None = None) -> dict:
    return {
        "event_id": event_id or f"E-STU-{student_id}",
        "event_type": "STUDENT_ENROLLED",
        "plan_version": plan_version,
        "occurred_at": "2025-01-01T00:00:00+00:00",
        "student_id": student_id,
        "student_name": name or student_id,
    }


def activity_event(
    plan_version: str,
    activity_id: str,
    *,
    event_id: str | None = None,
    kind: str = "REGULAR",
    title: str = "practice",
) -> dict:
    return {
        "event_id": event_id or f"E-ACT-{activity_id}",
        "event_type": "ACTIVITY_DEFINED",
        "plan_version": plan_version,
        "occurred_at": "2025-01-01T00:00:00+00:00",
        "activity_id": activity_id,
        "activity_kind": kind,
        "title": title,
    }


def checkin_event(
    plan_version: str,
    student_id: str,
    activity_id: str,
    event_id: str,
    start: str,
    end: str,
) -> dict:
    return {
        "event_id": event_id,
        "event_type": "CHECKIN",
        "plan_version": plan_version,
        "occurred_at": start,
        "student_id": student_id,
        "activity_id": activity_id,
        "start": start,
        "end": end,
    }
