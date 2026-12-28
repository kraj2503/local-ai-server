from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ResumeVersion(Base):
    """Immutable private source-file version; activation is a separate mutable flag."""

    __tablename__ = "resume_versions"
    __table_args__ = (
        UniqueConstraint("version_number", name="uq_resume_versions_version_number"),
        Index("ix_resume_versions_created_at", "created_at"),
        Index("ix_resume_versions_is_active", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_relative_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    extracted_text: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_profile_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResumeBatchRun(Base):
    """Durable sequential run for re-scoring and tailoring every active opening."""

    __tablename__ = "resume_batch_runs"
    __table_args__ = (
        Index("ix_resume_batch_runs_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    resume_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resume_versions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    profile_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", server_default="queued")
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    ready_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    current_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_listings.id", ondelete="SET NULL"), nullable=True
    )
    current_stage: Mapped[str | None] = mapped_column(String(60), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    trigger: Mapped[str] = mapped_column(String(20), nullable=False, default="manual", server_default="manual")
    discovery_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("job_discovery_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    worker_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResumeBatchItem(Base):
    """Per-opening progress, evidence and errors (email draft columns are legacy and unused)."""

    __tablename__ = "resume_batch_items"
    __table_args__ = (
        UniqueConstraint("run_id", "job_id", name="uq_resume_batch_items_run_job"),
        Index("ix_resume_batch_items_run_status", "run_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resume_batch_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", server_default="queued")
    stage: Mapped[str] = mapped_column(String(60), nullable=False, default="queued", server_default="queued")
    progress_message: Mapped[str] = mapped_column(String(500), nullable=False, default="Waiting in queue", server_default="Waiting in queue")
    match_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    match_category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    research_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    suggested_recipient: Mapped[str | None] = mapped_column(String(320), nullable=True)
    email_subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    email_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ResumeCompanyResearch(Base):
    """Role/company research cache; raw URLs and evidence snippets remain visible to the user."""

    __tablename__ = "resume_company_research"
    __table_args__ = (
        UniqueConstraint("company_key", "role_key", name="uq_resume_company_research_company_role"),
        Index("ix_resume_company_research_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_key: Mapped[str] = mapped_column(String(300), nullable=False)
    role_key: Mapped[str] = mapped_column(String(300), nullable=False)
    company_name: Mapped[str] = mapped_column(String(300), nullable=False)
    job_title: Mapped[str] = mapped_column(String(500), nullable=False)
    research: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    researched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TailoredResume(Base):
    """Immutable, job-specific LaTeX source and one-page PDF artifact."""

    __tablename__ = "tailored_resumes"
    __table_args__ = (
        UniqueConstraint("item_id", name="uq_tailored_resumes_item_id"),
        Index("ix_tailored_resumes_job_created", "job_id", "created_at"),
        Index("ix_tailored_resumes_reuse", "job_id", "profile_revision", "resume_version_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resume_batch_items.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_listings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    resume_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resume_versions.id", ondelete="RESTRICT"), nullable=False
    )
    profile_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    latex_relative_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    pdf_relative_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    pdf_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    ats_validation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    docx_relative_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    keyword_coverage: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ResumeApplicationEmail(Base):
    """Auditable Gmail SMTP delivery record; uncertain sends are never auto-retried."""

    __tablename__ = "resume_application_emails"
    __table_args__ = (
        UniqueConstraint("item_id", name="uq_resume_application_emails_item_id"),
        Index("ix_resume_application_emails_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resume_batch_items.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="gmail_smtp", server_default="gmail_smtp")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="sending", server_default="sending")
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    message_id: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attachment_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
