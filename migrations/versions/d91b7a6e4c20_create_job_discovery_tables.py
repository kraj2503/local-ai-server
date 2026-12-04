"""create job discovery, deduplication and matching tables

Revision ID: d91b7a6e4c20
Revises: c4e1f5a72b90
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d91b7a6e4c20"
down_revision: Union[str, Sequence[str], None] = "c4e1f5a72b90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "job_listings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("canonical_url", sa.String(length=2000), nullable=False),
        sa.Column("application_url", sa.String(length=2000), nullable=False),
        sa.Column("identity_key", sa.String(length=64), nullable=False),
        sa.Column("source_domain", sa.String(length=255), nullable=False),
        sa.Column("source_name", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("company", sa.String(length=300), nullable=True),
        sa.Column("location", sa.String(length=300), nullable=True),
        sa.Column("employment_type", sa.String(length=100), nullable=True),
        sa.Column("work_arrangement", sa.String(length=100), nullable=True),
        sa.Column("salary_text", sa.String(length=300), nullable=True),
        sa.Column("experience_required", sa.String(length=300), nullable=True),
        sa.Column("requisition_id", sa.String(length=150), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("required_skills", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("extraction_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("canonical_url", name="uq_job_listings_canonical_url"),
        sa.UniqueConstraint("identity_key", name="uq_job_listings_identity_key"),
    )
    op.create_index("ix_job_listings_discovered_at", "job_listings", ["discovered_at"])
    op.create_index("ix_job_listings_company_title", "job_listings", ["company", "title"])
    op.create_index("ix_job_listings_active", "job_listings", ["is_active"])

    op.create_table(
        "job_matches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_revision", sa.Integer(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("matched_skills", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("missing_skills", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scoring_evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("scored_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_listings.id"], ondelete="CASCADE"),
        sa.CheckConstraint("score >= 0 AND score <= 100", name="ck_job_matches_score_range"),
        sa.UniqueConstraint("job_id", "profile_revision", name="uq_job_matches_job_profile_revision"),
    )
    op.create_index("ix_job_matches_job_id", "job_matches", ["job_id"])
    op.create_index("ix_job_matches_score", "job_matches", ["score"])
    op.create_index("ix_job_matches_category", "job_matches", ["category"])

    op.create_table(
        "job_discovery_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("trigger", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("queries", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("searched_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("fetched_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("inserted_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duplicate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rejected_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_job_discovery_runs_started_at", "job_discovery_runs", ["started_at"])
    op.create_index("ix_job_discovery_runs_status", "job_discovery_runs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_job_discovery_runs_status", table_name="job_discovery_runs")
    op.drop_index("ix_job_discovery_runs_started_at", table_name="job_discovery_runs")
    op.drop_table("job_discovery_runs")
    op.drop_index("ix_job_matches_category", table_name="job_matches")
    op.drop_index("ix_job_matches_score", table_name="job_matches")
    op.drop_index("ix_job_matches_job_id", table_name="job_matches")
    op.drop_table("job_matches")
    op.drop_index("ix_job_listings_active", table_name="job_listings")
    op.drop_index("ix_job_listings_company_title", table_name="job_listings")
    op.drop_index("ix_job_listings_discovered_at", table_name="job_listings")
    op.drop_table("job_listings")
