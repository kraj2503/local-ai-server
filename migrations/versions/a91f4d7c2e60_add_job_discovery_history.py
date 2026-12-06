"""Track which discovery runs observed each job and expose freshness metrics.

Revision ID: a91f4d7c2e60
Revises: f6c2a9d81b40
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a91f4d7c2e60"
down_revision = "f6c2a9d81b40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "job_discovery_runs",
        sa.Column("rediscovered_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "job_discovery_run_jobs",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("discovery_status", sa.String(length=20), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["job_discovery_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["job_listings.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "job_id"),
        sa.CheckConstraint(
            "discovery_status IN ('new', 'known', 'rediscovered')",
            name="ck_job_discovery_run_jobs_status",
        ),
    )
    op.create_index(
        "ix_job_discovery_run_jobs_job_seen_at",
        "job_discovery_run_jobs",
        ["job_id", "seen_at"],
    )
    op.create_index(
        "ix_job_discovery_run_jobs_run_status",
        "job_discovery_run_jobs",
        ["run_id", "discovery_status"],
    )


def downgrade() -> None:
    op.drop_index("ix_job_discovery_run_jobs_run_status", table_name="job_discovery_run_jobs")
    op.drop_index("ix_job_discovery_run_jobs_job_seen_at", table_name="job_discovery_run_jobs")
    op.drop_table("job_discovery_run_jobs")
    op.drop_column("job_discovery_runs", "rediscovered_count")
