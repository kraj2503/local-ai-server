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


class ResumeApplicationEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    recipient: str = Field(min_length=5, max_length=320)
    subject: str = Field(min_length=3, max_length=300)
    body: str = Field(min_length=20, max_length=12_000)

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError("Email subject must be a single line.")
        return value

    @field_validator("recipient")
    @classmethod
    def validate_recipient(cls, value: str) -> str:
        if value.count("@") != 1 or any(ch.isspace() for ch in value):
            raise ValueError("Enter one valid email address.")
        local, _, domain = value.partition("@")
        if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
            raise ValueError("Enter one valid email address.")
        return value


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
    suggested_recipient: str | None = None
    email_subject: str | None = None
    email_body: str | None = None
    error: str | None = None
    tailored_resume_id: str | None = None
    page_count: int | None = None
    ats_validation: dict | None = None
    email_status: str | None = None
    email_error: str | None = None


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
