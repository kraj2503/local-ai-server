import uuid

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ScheduledJobCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None

    task_type: str = Field(min_length=1, max_length=100)
    payload: dict = Field(default_factory=dict)

    schedule_type: Literal["once", "cron"]
    scheduled_at: datetime | None = None
    cron_expression: str | None = Field(default=None, max_length=100)

    timezone: str = "UTC"

    max_retries: int = Field(default=3, ge=0, le=20)
    retry_delay_seconds: int = Field(default=60, ge=1, le=86400)

    @model_validator(mode="after")
    def validate_schedule(self):
        if self.schedule_type == "once":
            if self.scheduled_at is None:
                raise ValueError("scheduled_at is required for one-time jobs.")

            if self.scheduled_at.tzinfo is None:
                raise ValueError("scheduled_at must include a timezone.")

            if self.cron_expression is not None:
                raise ValueError("cron_expression is not allowed for one-time jobs.")

        if self.schedule_type == "cron":
            if not self.cron_expression:
                raise ValueError("cron_expression is required for recurring jobs.")

            if self.scheduled_at is not None:
                raise ValueError("scheduled_at is not allowed for cron jobs.")

        return self


class ScheduledJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    task_type: str
    payload: dict
    schedule_type: str
    scheduled_at: datetime | None
    cron_expression: str | None
    timezone: str
    is_active: bool
    next_run_at: datetime | None
    max_retries: int
    retry_delay_seconds: int
    created_at: datetime
    updated_at: datetime


class JobExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_id: uuid.UUID
    status: str
    attempt_number: int
    scheduled_for: datetime
    started_at: datetime
    finished_at: datetime | None
    result: str | None
    error: str | None
