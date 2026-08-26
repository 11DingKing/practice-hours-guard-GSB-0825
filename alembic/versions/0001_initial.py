"""initial events and freezes tables

Revision ID: 0001_initial
Revises:
Create Date: 2026-08-26

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("plan_version", sa.String(length=128), nullable=False),
        sa.Column("student_id", sa.String(length=128), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_events_event_id", "events", ["event_id"], unique=True)
    op.create_index("ix_events_event_type", "events", ["event_type"], unique=False)
    op.create_index("ix_events_plan_version", "events", ["plan_version"], unique=False)
    op.create_index("ix_events_student_id", "events", ["student_id"], unique=False)

    op.create_table(
        "freezes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("plan_version", sa.String(length=128), nullable=False),
        sa.Column("freeze_id", sa.String(length=128), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("cutoff_seq", sa.Integer(), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_version", "freeze_id", name="uq_freezes_plan_freeze"),
        sa.UniqueConstraint("plan_version", "revision", name="uq_freezes_plan_revision"),
    )
    op.create_index("ix_freezes_plan_version", "freezes", ["plan_version"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_freezes_plan_version", table_name="freezes")
    op.drop_table("freezes")
    op.drop_index("ix_events_student_id", table_name="events")
    op.drop_index("ix_events_plan_version", table_name="events")
    op.drop_index("ix_events_event_type", table_name="events")
    op.drop_index("ix_events_event_id", table_name="events")
    op.drop_table("events")
