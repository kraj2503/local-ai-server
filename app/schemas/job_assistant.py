from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class JobDiscoveryRequest(BaseModel):
    max_jobs: int = Field(default=12, ge=1, le=30)


class JobMatchSummary(BaseModel):
    score: int | None = None
    category: str | None = None
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    profile_revision: int | None = None


class JobListingResponse(BaseModel):
    id: UUID
    title: str
    company: str | None
    location: str | None
    source_domain: str
    application_url: str
    salary_text: str | None
    experience_required: str | None
    employment_type: str | None
    work_arrangement: str | None
    posted_at: datetime | None
    discovered_at: datetime
    last_seen_at: datetime
    description: str
    required_skills: list[str] = Field(default_factory=list)
    match: JobMatchSummary = Field(default_factory=JobMatchSummary)

    model_config = ConfigDict(from_attributes=True)


class JobListingListResponse(BaseModel):
    items: list[JobListingResponse]
    total: int
    limit: int
    offset: int


class JobDiscoveryRunResponse(BaseModel):
    id: UUID
    trigger: str
    status: str
    queries: list[str]
    searched_count: int
    fetched_count: int
    inserted_count: int
    updated_count: int
    duplicate_count: int
    rejected_count: int
    errors: list[str]
    started_at: datetime
    finished_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class JobDiscoveryStatusResponse(BaseModel):
    enabled: bool
    cron_expression: str
    timezone: str
    next_run_at: datetime | None = None
    last_run: JobDiscoveryRunResponse | None = None


class JobDiscoveryError(BaseModel):
    message: str
    code: Literal["profile_incomplete", "search_unavailable", "internal_error"]
