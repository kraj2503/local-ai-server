from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Float,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class JobListing(Base):
    """A public job vacancy discovered from a source URL."""

    __tablename__ = "job_listings"
    __table_args__ = (
        UniqueConstraint("canonical_url", name="uq_job_listings_canonical_url"),
        UniqueConstraint("identity_key", name="uq_job_listings_identity_key"),
        Index("ix_job_listings_discovered_at", "discovered_at"),
        Index("ix_job_listings_company_title", "company", "title"),
        Index("ix_job_listings_active", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    canonical_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    application_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    identity_key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    source_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    company: Mapped[str | None] = mapped_column(String(300), nullable=True)
    location: Mapped[str | None] = mapped_column(String(300), nullable=True)
    employment_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    work_arrangement: Mapped[str | None] = mapped_column(String(100), nullable=True)
    salary_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    experience_required: Mapped[str | None] = mapped_column(String(300), nullable=True)
    requisition_id: Mapped[str | None] = mapped_column(String(150), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    description: Mapped[str] = mapped_column(Text, nullable=False)
    required_skills: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    extraction_evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5, server_default="0.5")
    verification_status: Mapped[str] = mapped_column(String(30), nullable=False, default="verified", server_default="verified")
    source_type: Mapped[str] = mapped_column(String(40), nullable=False, default="career_site", server_default="career_site")

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class JobMatch(Base):
    """A reproducible match result for one job/profile revision pair."""

    __tablename__ = "job_matches"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 100", name="ck_job_matches_score_range"),
        UniqueConstraint(
            "job_id", "profile_revision", name="uq_job_matches_job_profile_revision"
        ),
        Index("ix_job_matches_score", "score"),
        Index("ix_job_matches_category", "category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_listings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    profile_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    matched_skills: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    missing_skills: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    scoring_evidence: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    scored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class JobDiscoveryRun(Base):
    """Audit record for a manual or scheduled discovery execution."""

    __tablename__ = "job_discovery_runs"
    __table_args__ = (
        Index("ix_job_discovery_runs_started_at", "started_at"),
        Index("ix_job_discovery_runs_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    trigger: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    queries: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    searched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fetched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    fetch_failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    llm_processed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    hr_researched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rediscovered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    errors: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobDiscoveryRunJob(Base):
    """A durable link recording that a discovery run observed a job listing."""

    __tablename__ = "job_discovery_run_jobs"
    __table_args__ = (
        Index("ix_job_discovery_run_jobs_job_seen_at", "job_id", "seen_at"),
        Index("ix_job_discovery_run_jobs_run_status", "run_id", "discovery_status"),
        CheckConstraint(
            "discovery_status IN ('new', 'known', 'rediscovered')",
            name="ck_job_discovery_run_jobs_status",
        ),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_discovery_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("job_listings.id", ondelete="CASCADE"),
        primary_key=True,
    )
    discovery_status: Mapped[str] = mapped_column(String(20), nullable=False)
    seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
