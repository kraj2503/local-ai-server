"""create career profile and immutable revision history

Revision ID: c4e1f5a72b90
Revises: b7d8c91a2e4f
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c4e1f5a72b90"
down_revision: Union[str, Sequence[str], None] = "b7d8c91a2e4f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "career_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("id = 1", name="ck_career_profiles_singleton_id"),
    )

    op.create_table(
        "career_profile_revisions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("change_note", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["career_profiles.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "profile_id",
            "revision",
            name="uq_career_profile_revisions_profile_revision",
        ),
    )
    op.create_index(
        "ix_career_profile_revisions_profile_id",
        "career_profile_revisions",
        ["profile_id"],
    )

    # Seed the one-user profile row. Revision 0 means no user data has been saved yet.
    op.execute(
        sa.text(
            "INSERT INTO career_profiles (id, profile_data, revision) "
            "VALUES (1, '{}'::jsonb, 0)"
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_career_profile_revisions_profile_id",
        table_name="career_profile_revisions",
    )
    op.drop_table("career_profile_revisions")
    op.drop_table("career_profiles")
