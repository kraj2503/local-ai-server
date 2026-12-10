"""merge job feed sync and report delivery heads

Revision ID: 6414fadf375b
Revises: a7e6d4c2b190, cf81d3a9b720
Create Date: 2026-12-10 18:53:39.898128

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6414fadf375b'
down_revision: Union[str, Sequence[str], None] = ('a7e6d4c2b190', 'cf81d3a9b720')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
