"""Expand job discovery verification, audit metrics and public HR research.

Revision ID: e7a1c9b4d602
Revises: d91b7a6e4c20
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e7a1c9b4d602"
down_revision = "d91b7a6e4c20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job_listings", sa.Column("extraction_confidence", sa.Float(), nullable=False, server_default="0.5"))
    op.add_column("job_listings", sa.Column("verification_status", sa.String(length=30), nullable=False, server_default="verified"))
    op.add_column("job_listings", sa.Column("source_type", sa.String(length=40), nullable=False, server_default="career_site"))

    for column in ("candidate_count", "fetch_failed_count", "llm_processed_count", "hr_researched_count"):
        op.add_column("job_discovery_runs", sa.Column(column, sa.Integer(), nullable=False, server_default="0"))

    op.create_table(
        "job_company_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("company_name", sa.String(length=300), nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("relevance_score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("source_url", name="uq_job_company_sources_source_url"),
    )
    op.create_index("ix_job_company_sources_company", "job_company_sources", ["company_name"])

    op.create_table(
        "job_recruiter_contacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("company_name", sa.String(length=300), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=True),
        sa.Column("job_title", sa.String(length=200), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("profile_url", sa.String(length=2000), nullable=True),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("evidence_text", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("company_name", "email", name="uq_job_recruiter_contacts_company_email"),
    )
    op.create_index("ix_job_recruiter_contacts_company", "job_recruiter_contacts", ["company_name"])


def downgrade() -> None:
    op.drop_index("ix_job_recruiter_contacts_company", table_name="job_recruiter_contacts")
    op.drop_table("job_recruiter_contacts")
    op.drop_index("ix_job_company_sources_company", table_name="job_company_sources")
    op.drop_table("job_company_sources")
    for column in ("candidate_count", "fetch_failed_count", "llm_processed_count", "hr_researched_count"):
        op.drop_column("job_discovery_runs", column)
    op.drop_column("job_listings", "source_type")
    op.drop_column("job_listings", "verification_status")
    op.drop_column("job_listings", "extraction_confidence")
