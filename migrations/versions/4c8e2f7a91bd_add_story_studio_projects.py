"""Add Story Studio projects and episodes."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "4c8e2f7a91bd"
down_revision = "9a7d3c1b6e20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "story_studio_projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="draft", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_story_studio_projects_updated_at",
        "story_studio_projects",
        ["updated_at"],
    )

    op.create_table(
        "story_studio_episodes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("story_studio_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("synopsis", sa.Text(), nullable=True),
        sa.Column("story_text", sa.Text(), nullable=True),
        sa.Column("narration_text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="draft", nullable=False),
        sa.Column("narration_id", sa.String(length=32), nullable=True),
        sa.Column("narration_duration_seconds", sa.Float(), nullable=True),
        sa.Column("narration_sample_rate_hz", sa.Integer(), nullable=True),
        sa.Column("narration_channels", sa.Integer(), nullable=True),
        sa.Column("narration_pitch_semitones", sa.Float(), nullable=True),
        sa.Column("narration_speed", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_story_studio_episodes_project_id",
        "story_studio_episodes",
        ["project_id"],
    )
    op.create_index(
        "ix_story_studio_episodes_project_created",
        "story_studio_episodes",
        ["project_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_story_studio_episodes_project_created",
        table_name="story_studio_episodes",
    )
    op.drop_index(
        "ix_story_studio_episodes_project_id",
        table_name="story_studio_episodes",
    )
    op.drop_table("story_studio_episodes")

    op.drop_index(
        "ix_story_studio_projects_updated_at",
        table_name="story_studio_projects",
    )
    op.drop_table("story_studio_projects")
