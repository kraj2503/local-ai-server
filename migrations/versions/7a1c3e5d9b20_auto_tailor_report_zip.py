"""Auto-tailored resumes for discovery runs and the report ZIP."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "7a1c3e5d9b20"
down_revision = "6e2f9a1c4b70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("resume_batch_runs", sa.Column("trigger", sa.String(length=20), nullable=False, server_default="manual"))
    op.add_column("resume_batch_runs", sa.Column("discovery_run_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("resume_batch_runs", sa.Column("options", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.create_foreign_key(
        "fk_resume_batch_runs_discovery_run", "resume_batch_runs", "job_discovery_runs",
        ["discovery_run_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_resume_batch_runs_discovery_run_id", "resume_batch_runs", ["discovery_run_id"])

    op.add_column("tailored_resumes", sa.Column("docx_relative_path", sa.String(length=1000), nullable=True))
    op.add_column("tailored_resumes", sa.Column("keyword_coverage", postgresql.JSONB(), nullable=False, server_default="{}"))
    op.create_index("ix_tailored_resumes_reuse", "tailored_resumes", ["job_id", "profile_revision", "resume_version_id"])

    op.add_column("job_discovery_report_deliveries", sa.Column("resume_batch_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("job_discovery_report_deliveries", sa.Column("attached_resume_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("job_discovery_report_deliveries", sa.Column("zip_sha256", sa.String(length=64), nullable=True))
    op.add_column("job_discovery_report_deliveries", sa.Column("ready_after", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for column in ("ready_after", "zip_sha256", "attached_resume_count", "resume_batch_id"):
        op.drop_column("job_discovery_report_deliveries", column)
    op.drop_index("ix_tailored_resumes_reuse", table_name="tailored_resumes")
    op.drop_column("tailored_resumes", "keyword_coverage")
    op.drop_column("tailored_resumes", "docx_relative_path")
    op.drop_index("ix_resume_batch_runs_discovery_run_id", table_name="resume_batch_runs")
    op.drop_constraint("fk_resume_batch_runs_discovery_run", "resume_batch_runs", type_="foreignkey")
    op.drop_column("resume_batch_runs", "options")
    op.drop_column("resume_batch_runs", "discovery_run_id")
    op.drop_column("resume_batch_runs", "trigger")
