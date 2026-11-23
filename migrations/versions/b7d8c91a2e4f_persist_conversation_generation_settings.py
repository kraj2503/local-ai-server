"""persist generation settings per conversation

Revision ID: b7d8c91a2e4f
Revises: 3ac90e8c9ff0
Create Date: 2026-11-23
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7d8c91a2e4f"
down_revision: Union[str, Sequence[str], None] = "3ac90e8c9ff0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("model", sa.String(length=100), nullable=True))
    op.add_column("conversations", sa.Column("temperature", sa.Float(), nullable=True))
    op.add_column("conversations", sa.Column("reasoning", sa.JSON(), nullable=True))
    op.add_column("conversations", sa.Column("num_predict", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversations", "num_predict")
    op.drop_column("conversations", "reasoning")
    op.drop_column("conversations", "temperature")
    op.drop_column("conversations", "model")
