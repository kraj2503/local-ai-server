"""Persist the animatic job associated with each Story Studio episode."""
from alembic import op
import sqlalchemy as sa


revision = "6e2f9a1c4b70"
down_revision = "5d9a2c7e41f0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "story_studio_episodes",
        sa.Column("animatic_job_id", sa.String(length=32), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("story_studio_episodes", "animatic_job_id")
