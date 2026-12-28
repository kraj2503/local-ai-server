from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ResumeVersionResponse(BaseModel):
    id: str
    version_number: int
    filename: str
    sha256: str
    uploaded_profile_revision: int
    is_active: bool
    created_at: str | None = None
    activated_at: str | None = None


class ResumeBatchCreateResponse(BaseModel):
    id: str
    status: str
    total_count: int
    profile_revision: int
    resume_version_id: str


class ResumeBatchItemSummary(BaseModel):
    id: str
    job_id: str
    title: str
    company: str | None = None
    job_url: str | None = None
    application_url: str | None = None
    status: str
    stage: str
    progress_message: str
    match_score: int | None = None
    match_category: str | None = None
    research: dict = Field(default_factory=dict)
    error: str | None = None
    tailored_resume_id: str | None = None
    page_count: int | None = None
    ats_validation: dict | None = None


class ResumeBatchResponse(BaseModel):
    id: str
    resume_version_id: str
    profile_revision: int
    status: str
    total_count: int
    ready_count: int
    failed_count: int
    current_job_id: str | None = None
    current_stage: str | None = None
    cancel_requested: bool = False
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    items: list[ResumeBatchItemSummary] = Field(default_factory=list)
