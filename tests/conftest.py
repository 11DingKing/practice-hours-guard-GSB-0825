"""Shared pytest fixtures.

Tests run against a real PostgreSQL 16 instance (never SQLite) so that
JSONB, ``ON CONFLICT`` and timezone behaviour match production.  The test
schema is created once per session and wiped between tests for isolation.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

os.environ.setdefault(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://huangding@localhost:5432/practice_hours_test",
)

from app.config import TEST_DATABASE_URL  # noqa: E402
from app.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402

test_engine = create_engine(TEST_DATABASE_URL, future=True, pool_pre_ping=True)
TestSessionLocal = sessionmaker(
    bind=test_engine, autoflush=False, autocommit=False, future=True
)


@pytest.fixture(scope="session", autouse=True)
def _create_schema() -> Iterator[None]:
    Base.metadata.drop_all(test_engine)
    Base.metadata.create_all(test_engine)
    yield
    Base.metadata.drop_all(test_engine)


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    with test_engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE events, freezes, plans RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def db() -> Iterator[Session]:
    session = TestSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    def _override_get_db() -> Iterator[Session]:
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


SHANGHAI_PLAN = {
    "plan_version": "P-SH-2024",
    "iana_timezone": "Asia/Shanghai",
    "required_seconds": 10800,
}

NY_PLAN = {
    "plan_version": "P-NY-2024",
    "iana_timezone": "America/New_York",
    "required_seconds": 3600,
}
