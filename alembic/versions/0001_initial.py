"""initial schema

Revision ID: 0001
Revises:
Create Date: 2024-01-01 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "plans",
        sa.Column("plan_version", sa.String(length=128), nullable=False),
        sa.Column("iana_timezone", sa.String(length=64), nullable=False),
        sa.Column("required_seconds", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "required_seconds >= 0", name="ck_plans_required_nonneg"
        ),
        sa.PrimaryKeyConstraint("plan_version"),
    )

    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("plan_version", sa.String(length=128), nullable=False),
        sa.Column("student_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "event_id", "plan_version", name="uq_events_event_id_plan"
        ),
    )
    op.create_index(
        "ix_events_plan_version", "events", ["plan_version"]
    )
    op.create_index(
        "ix_events_student_id", "events", ["student_id"]
    )
    op.create_index(
        "ix_events_plan_student",
        "events",
        ["plan_version", "student_id"],
    )

    op.create_table(
        "freezes",
        sa.Column("plan_version", sa.String(length=128), nullable=False),
        sa.Column("freeze_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column(
            "event_cutoff_id", sa.String(length=128), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("plan_version", "freeze_id"),
    )


def downgrade() -> None:
    op.drop_table("freezes")
    op.drop_index("ix_events_plan_student", table_name="events")
    op.drop_index("ix_events_student_id", table_name="events")
    op.drop_index("ix_events_plan_version", table_name="events")
    op.drop_table("events")
    op.drop_table("plans")
