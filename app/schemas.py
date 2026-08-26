from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .core.clock import TimezoneError, validate_timezone

EventType = Literal[
    "PLAN_DEFINED",
    "STUDENT_ENROLLED",
    "ACTIVITY_DEFINED",
    "CHECKIN",
    "MENTOR_CONFIRM",
    "CORRECTION",
]

ActivityKind = Literal["INTERNSHIP", "REGULAR"]
CorrectionKind = Literal["LEAVE", "VOID"]


class EventIn(BaseModel):
    event_id: str = Field(min_length=1)
    event_type: EventType
    plan_version: str = Field(min_length=1)
    occurred_at: datetime

    student_id: str | None = None
    student_name: str | None = None
    activity_id: str | None = None
    activity_kind: ActivityKind | None = None
    title: str | None = None

    timezone: str | None = None
    major: str | None = None
    required_lesson_units: int | None = Field(default=None, ge=0)

    start: datetime | None = None
    end: datetime | None = None

    target_event_id: str | None = None
    mentor_id: str | None = None
    correction_kind: CorrectionKind | None = None
    reason: str | None = None

    @field_validator("occurred_at", "start", "end")
    @classmethod
    def _must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware RFC 3339")
        return value

    @model_validator(mode="after")
    def _validate_fields(self) -> "EventIn":
        t = self.event_type
        if t == "PLAN_DEFINED":
            if not self.timezone:
                raise ValueError("PLAN_DEFINED requires timezone")
            try:
                validate_timezone(self.timezone)
            except TimezoneError as exc:
                raise ValueError(str(exc)) from exc
            if self.required_lesson_units is None:
                raise ValueError("PLAN_DEFINED requires required_lesson_units")
        elif t == "STUDENT_ENROLLED":
            if not self.student_id:
                raise ValueError("STUDENT_ENROLLED requires student_id")
        elif t == "ACTIVITY_DEFINED":
            if not self.activity_id:
                raise ValueError("ACTIVITY_DEFINED requires activity_id")
        elif t == "CHECKIN":
            if not self.student_id or not self.activity_id:
                raise ValueError("CHECKIN requires student_id and activity_id")
            if self.start is None or self.end is None:
                raise ValueError("CHECKIN requires start and end")
            if self.end <= self.start:
                raise ValueError("CHECKIN end must be after start")
        elif t == "MENTOR_CONFIRM":
            if not self.target_event_id:
                raise ValueError("MENTOR_CONFIRM requires target_event_id")
        elif t == "CORRECTION":
            if not self.target_event_id:
                raise ValueError("CORRECTION requires target_event_id")
            if self.start is not None and self.end is not None and self.end <= self.start:
                raise ValueError("CORRECTION end must be after start")
        return self


class FreezeRequest(BaseModel):
    freeze_id: str = Field(min_length=1)


class ImportResult(BaseModel):
    imported: int
    event_ids: list[str]
