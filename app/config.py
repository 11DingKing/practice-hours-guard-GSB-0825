"""Application configuration sourced from environment variables."""

from __future__ import annotations

import os


def _database_url(test: bool = False) -> str:
    if test:
        return os.getenv(
            "TEST_DATABASE_URL",
            "postgresql+psycopg://huangding@localhost:5432/practice_hours_test",
        )
    return os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://huangding@localhost:5432/practice_hours",
    )


DATABASE_URL = _database_url()
TEST_DATABASE_URL = _database_url(test=True)
