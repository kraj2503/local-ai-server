"""Add local smart-home device registry.

Revision ID: ca72b0e41d90
Revises: f6c2a9d81b40
"""
from alembic import op
import sqlalchemy as sa


revision = "ca72b0e41d90"
down_revision = "f6c2a9d81b40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "smart_home_devices",
        sa.Column("device_id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("manufacturer", sa.String(length=80), nullable=False),
        sa.Column("device_type", sa.String(length=40), nullable=False),
        sa.Column("protocol", sa.String(length=40), nullable=False),
        sa.Column("last_ip", sa.String(length=45), nullable=True),
        sa.Column("protocol_version", sa.String(length=8), nullable=True),
        sa.Column(
            "is_online", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("smart_home_devices")
