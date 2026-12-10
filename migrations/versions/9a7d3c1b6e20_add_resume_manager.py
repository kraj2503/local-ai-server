"""Add immutable resume versions, durable tailoring batches and audited SMTP sends."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "9a7d3c1b6e20"
down_revision = "6414fadf375b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "resume_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_relative_path", sa.String(length=1000), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("extracted_text", sa.Text(), nullable=False),
        sa.Column("uploaded_profile_revision", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("version_number", name="uq_resume_versions_version_number"),
    )
    op.create_index("ix_resume_versions_created_at", "resume_versions", ["created_at"])
    op.create_index("ix_resume_versions_is_active", "resume_versions", ["is_active"])
    op.create_index("ix_resume_versions_content_sha256", "resume_versions", ["content_sha256"])

    op.create_table(
        "resume_batch_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("resume_version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("resume_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("profile_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="queued", nullable=False),
        sa.Column("total_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("ready_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("current_job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("job_listings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("current_stage", sa.String(length=60), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("worker_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_resume_batch_runs_status_created", "resume_batch_runs", ["status", "created_at"])
    op.create_index("ix_resume_batch_runs_resume_version_id", "resume_batch_runs", ["resume_version_id"])

    op.create_table(
        "resume_batch_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("resume_batch_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("job_listings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="queued", nullable=False),
        sa.Column("stage", sa.String(length=60), server_default="queued", nullable=False),
        sa.Column("progress_message", sa.String(length=500), server_default="Waiting in queue", nullable=False),
        sa.Column("match_score", sa.Integer(), nullable=True),
        sa.Column("match_category", sa.String(length=30), nullable=True),
        sa.Column("research_data", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("suggested_recipient", sa.String(length=320), nullable=True),
        sa.Column("email_subject", sa.String(length=300), nullable=True),
        sa.Column("email_body", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("run_id", "job_id", name="uq_resume_batch_items_run_job"),
    )
    op.create_index("ix_resume_batch_items_run_id", "resume_batch_items", ["run_id"])
    op.create_index("ix_resume_batch_items_job_id", "resume_batch_items", ["job_id"])
    op.create_index("ix_resume_batch_items_run_status", "resume_batch_items", ["run_id", "status"])

    op.create_table(
        "resume_company_research",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("company_key", sa.String(length=300), nullable=False),
        sa.Column("role_key", sa.String(length=300), nullable=False),
        sa.Column("company_name", sa.String(length=300), nullable=False),
        sa.Column("job_title", sa.String(length=500), nullable=False),
        sa.Column("research", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("researched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_key", "role_key", name="uq_resume_company_research_company_role"),
    )
    op.create_index("ix_resume_company_research_expires_at", "resume_company_research", ["expires_at"])

    op.create_table(
        "tailored_resumes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("resume_batch_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("job_listings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("resume_version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("resume_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("profile_revision", sa.Integer(), nullable=False),
        sa.Column("latex_relative_path", sa.String(length=1000), nullable=False),
        sa.Column("pdf_relative_path", sa.String(length=1000), nullable=False),
        sa.Column("pdf_sha256", sa.String(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("ats_validation", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("item_id", name="uq_tailored_resumes_item_id"),
    )
    op.create_index("ix_tailored_resumes_job_created", "tailored_resumes", ["job_id", "created_at"])
    op.create_index("ix_tailored_resumes_job_id", "tailored_resumes", ["job_id"])

    op.create_table(
        "resume_application_emails",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("resume_batch_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(length=20), server_default="gmail_smtp", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="sending", nullable=False),
        sa.Column("recipient", sa.String(length=320), nullable=False),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("message_id", sa.String(length=500), nullable=True),
        sa.Column("attachment_sha256", sa.String(length=64), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("item_id", name="uq_resume_application_emails_item_id"),
    )
    op.create_index("ix_resume_application_emails_status", "resume_application_emails", ["status"])


def downgrade() -> None:
    op.drop_index("ix_resume_application_emails_status", table_name="resume_application_emails")
    op.drop_table("resume_application_emails")
    op.drop_index("ix_tailored_resumes_job_id", table_name="tailored_resumes")
    op.drop_index("ix_tailored_resumes_job_created", table_name="tailored_resumes")
    op.drop_table("tailored_resumes")
    op.drop_index("ix_resume_company_research_expires_at", table_name="resume_company_research")
    op.drop_table("resume_company_research")
    op.drop_index("ix_resume_batch_items_run_status", table_name="resume_batch_items")
    op.drop_index("ix_resume_batch_items_job_id", table_name="resume_batch_items")
    op.drop_index("ix_resume_batch_items_run_id", table_name="resume_batch_items")
    op.drop_table("resume_batch_items")
    op.drop_index("ix_resume_batch_runs_resume_version_id", table_name="resume_batch_runs")
    op.drop_index("ix_resume_batch_runs_status_created", table_name="resume_batch_runs")
    op.drop_table("resume_batch_runs")
    op.drop_index("ix_resume_versions_content_sha256", table_name="resume_versions")
    op.drop_index("ix_resume_versions_is_active", table_name="resume_versions")
    op.drop_index("ix_resume_versions_created_at", table_name="resume_versions")
    op.drop_table("resume_versions")
