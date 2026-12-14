"""message input mode and audio length

Revision ID: 8e3f6a2c91b4
Revises: 5d2b8e41c7a9
Create Date: 2026-12-14 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '8e3f6a2c91b4'
down_revision: Union[str, Sequence[str], None] = '5d2b8e41c7a9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Every existing message was typed, which is what the default backfills.
    op.add_column(
        'messages', sa.Column('input_mode', sa.Text(), server_default='text', nullable=False)
    )
    op.add_column('messages', sa.Column('audio_ms', sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('messages', 'audio_ms')
    op.drop_column('messages', 'input_mode')
