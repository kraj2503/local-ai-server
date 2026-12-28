from __future__ import annotations
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class StoryStudioRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: str = Field(default="assisted", pattern="^(assisted|automated)$")
    brief: str = Field(min_length=10, max_length=8000)
    target_duration_seconds: int = Field(default=60, ge=15, le=600)
    aspect_ratio: str = Field(default="9:16", pattern="^(9:16|16:9|1:1)$")
    visual_style: str = Field(default="stylized 3D animation", max_length=300)


class StoryStudioRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    episode_id: UUID
    mode: str
    status: str
    current_stage: str
    request: dict
    output: dict | None
    error: str | None
    attempt_count: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime
