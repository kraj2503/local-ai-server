"""Persist public job-source 401/403 host denials.

Revision ID: f6c2a9d81b40
Revises: e7a1c9b4d602
"""
from alembic import op
import sqlalchemy as sa

revision = "f6c2a9d81b40"
down_revision = "e7a1c9b4d602"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_source_blocklist",
        sa.Column("domain", sa.String(length=253), primary_key=True, nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("last_url", sa.String(length=2000), nullable=True),
        sa.Column("occurrence_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("job_source_blocklist")
