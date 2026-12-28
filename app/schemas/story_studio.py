from __future__ import annotations

from uuid import UUID
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class NarrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=20_000)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Narration text cannot be empty.")
        return value


class NarrationResponse(BaseModel):
    id: str
    duration_seconds: float
    sample_rate_hz: int
    channels: int
    pitch_semitones: float
    speed: float
    audio_url: str
    raw_audio_url: str


class EpisodeNarrationResponse(NarrationResponse):
    episode_id: UUID


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    status: str | None = Field(default=None, pattern="^(draft|active|completed|archived)$")

    @model_validator(mode="after")
    def validate_patch(self):
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("Project title cannot be null.")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("Project status cannot be null.")
        return self


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    description: str | None
    status: str
    created_at: datetime
    updated_at: datetime


class EpisodeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    synopsis: str | None = Field(default=None, max_length=10_000)
    story_text: str | None = Field(default=None, max_length=100_000)
    narration_text: str | None = Field(default=None, max_length=20_000)


class EpisodeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    synopsis: str | None = Field(default=None, max_length=10_000)
    story_text: str | None = Field(default=None, max_length=100_000)
    narration_text: str | None = Field(default=None, max_length=20_000)
    status: str | None = Field(default=None, pattern="^(draft|scripted|producing|completed|archived)$")

    @model_validator(mode="after")
    def validate_patch(self):
        if "title" in self.model_fields_set and self.title is None:
            raise ValueError("Episode title cannot be null.")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("Episode status cannot be null.")
        return self


class EpisodeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    title: str
    synopsis: str | None
    story_text: str | None
    narration_text: str | None
    status: str
    narration_id: str | None
    narration_duration_seconds: float | None
    narration_sample_rate_hz: int | None
    narration_channels: int | None
    narration_pitch_semitones: float | None
    narration_speed: float | None
    created_at: datetime
    updated_at: datetime
    animatic_job_id: str | None
