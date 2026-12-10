# Add persistent public job-feed polling state.

from alembic import op
import sqlalchemy as sa


revision = "cf81d3a9b720"
down_revision = "a7e6d4c2b190"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_feed_sync_state",
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_allowed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=1000), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("provider", name="pk_job_feed_sync_state"),
    )
    op.create_index(
        "ix_job_feed_sync_state_next_allowed_at",
        "job_feed_sync_state",
        ["next_allowed_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_job_feed_sync_state_next_allowed_at", table_name="job_feed_sync_state")
    op.drop_table("job_feed_sync_state")
