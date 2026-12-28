from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class JobDiscoveryRequest(BaseModel):
    max_candidates: int = Field(default=100, ge=1, le=100)
    # Backward compatibility with the original PWA/API request contract.
    max_jobs: int | None = Field(default=None, ge=1, le=30)


class JobMatchSummary(BaseModel):
    score: int | None = None
    category: str | None = None
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    profile_revision: int | None = None


class JobTailoredResumeSummary(BaseModel):
    id: UUID
    created_at: datetime
    has_docx: bool = False
    coverage_pct: float | None = None
    covered: list[str] = Field(default_factory=list)
    missing_backed: list[str] = Field(default_factory=list)
    missing_unbacked: list[str] = Field(default_factory=list)


class JobListingResponse(BaseModel):
    id: UUID
    title: str
    company: str | None
    location: str | None
    source_domain: str
    canonical_url: str | None = None
    source_name: str | None = None
    application_url: str
    salary_text: str | None
    experience_required: str | None
    employment_type: str | None
    work_arrangement: str | None
    posted_at: datetime | None
    discovered_at: datetime
    last_seen_at: datetime
    first_seen_at: datetime | None = None
    last_checked_at: datetime | None = None
    discovery_freshness: Literal["fresh", "aging", "stale"] | None = None
    discovery_status: Literal["new", "known", "rediscovered"] | None = None
    description: str
    extraction_confidence: float = 0.5
    verification_status: str = "verified"
    source_type: str = "career_site"
    required_skills: list[str] = Field(default_factory=list)
    match: JobMatchSummary = Field(default_factory=JobMatchSummary)
    tailored_resume: JobTailoredResumeSummary | None = None

    model_config = ConfigDict(from_attributes=True)


class JobListingListResponse(BaseModel):
    items: list[JobListingResponse]
    total: int
    limit: int
    offset: int


class JobRunReportSummary(BaseModel):
    status: str
    attached_resume_count: int = 0
    sent_at: datetime | None = None
    ready_after: datetime | None = None
    has_zip: bool = False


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
    candidate_count: int = 0
    fetch_failed_count: int = 0
    llm_processed_count: int = 0
    hr_researched_count: int = 0
    rediscovered_count: int = 0
    errors: list[str]
    started_at: datetime
    finished_at: datetime | None
    report: JobRunReportSummary | None = None

    model_config = ConfigDict(from_attributes=True)


class JobDiscoveryHistoryItem(BaseModel):
    run_id: UUID
    trigger: str
    run_status: str
    discovery_status: Literal["new", "known", "rediscovered"]
    run_started_at: datetime
    run_finished_at: datetime | None = None
    seen_at: datetime


class JobDiscoveryStatusResponse(BaseModel):
    enabled: bool
    cron_expression: str
    timezone: str
    next_run_at: datetime | None = None
    last_run: JobDiscoveryRunResponse | None = None


class JobDiscoveryError(BaseModel):
    message: str
    code: Literal["profile_incomplete", "search_unavailable", "internal_error"]


class RecruiterContactResponse(BaseModel):
    id: UUID
    company_name: str
    full_name: str | None = None
    job_title: str | None = None
    email: str | None = None
    profile_url: str | None = None
    source_url: str
    evidence_text: str
    confidence: int
    last_verified_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CompanySourceResponse(BaseModel):
    id: UUID
    company_name: str
    source_url: str
    source_type: str
    evidence: dict[str, Any]
    relevance_score: int
    last_verified_at: datetime

    model_config = ConfigDict(from_attributes=True)
