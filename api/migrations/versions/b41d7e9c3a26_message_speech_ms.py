"""message speech span

Revision ID: b41d7e9c3a26
Revises: 8e3f6a2c91b4
Create Date: 2026-12-17 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b41d7e9c3a26'
down_revision: Union[str, Sequence[str], None] = '8e3f6a2c91b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable: earlier voice messages were never measured, so they stay out of speaking pace.
    op.add_column('messages', sa.Column('speech_ms', sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('messages', 'speech_ms')
