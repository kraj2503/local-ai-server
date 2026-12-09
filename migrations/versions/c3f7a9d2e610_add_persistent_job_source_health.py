"""Add persistent job source health and cooldown tracking.

Revision ID: c3f7a9d2e610
Revises: b4e8c2d91a70
"""

from alembic import op
import sqlalchemy as sa


revision = "c3f7a9d2e610"
down_revision = "b4e8c2d91a70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_source_health",
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("failure_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("consecutive_failure_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_failure_category", sa.String(length=80), nullable=True),
        sa.Column("last_failure_detail", sa.String(length=1000), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("domain", name="pk_job_source_health"),
    )
    op.create_index("ix_job_source_health_cooldown_until", "job_source_health", ["cooldown_until"])


def downgrade() -> None:
    op.drop_index("ix_job_source_health_cooldown_until", table_name="job_source_health")
    op.drop_table("job_source_health")
