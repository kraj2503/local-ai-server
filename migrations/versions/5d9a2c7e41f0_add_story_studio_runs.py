"""Add durable Story Studio generation runs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "5d9a2c7e41f0"
down_revision = "4c8e2f7a91bd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "story_studio_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("story_studio_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("episode_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("story_studio_episodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), server_default="queued", nullable=False),
        sa.Column("current_stage", sa.String(48), server_default="queued", nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_story_studio_runs_episode_created", "story_studio_runs", ["episode_id", "created_at"])
    op.create_index("ix_story_studio_runs_status", "story_studio_runs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_story_studio_runs_status", table_name="story_studio_runs")
    op.drop_index("ix_story_studio_runs_episode_created", table_name="story_studio_runs")
    op.drop_table("story_studio_runs")
