from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CompanySource(Base):
    """Public company/career/recruitment source with retained evidence."""

    __tablename__ = "job_company_sources"
    __table_args__ = (
        UniqueConstraint("source_url", name="uq_job_company_sources_source_url"),
        Index("ix_job_company_sources_company", "company_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_name: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    relevance_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RecruiterContact(Base):
    """Publicly disclosed professional recruiting contact; never guessed."""

    __tablename__ = "job_recruiter_contacts"
    __table_args__ = (
        UniqueConstraint("company_name", "email", name="uq_job_recruiter_contacts_company_email"),
        Index("ix_job_recruiter_contacts_company", "company_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_name: Mapped[str] = mapped_column(String(300), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    profile_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    source_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)



class JobSourceBlocklist(Base):
    """Exact hostnames that explicitly denied public unauthenticated access."""

    __tablename__ = "job_source_blocklist"

    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    last_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class JobSourceHealth(Base):
    """Persistent host-level fetch health and bounded cooldown state."""

    __tablename__ = "job_source_health"
    __table_args__ = (
        Index("ix_job_source_health_cooldown_until", "cooldown_until"),
    )

    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    consecutive_failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_failure_category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_failure_detail: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

class JobFeedSyncState(Base):
    # Persistent polling schedule for a public job-feed provider.
    __tablename__ = "job_feed_sync_state"
    __table_args__ = (
        Index("ix_job_feed_sync_state_next_allowed_at", "next_allowed_at"),
    )

    provider: Mapped[str] = mapped_column(String(40), primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
