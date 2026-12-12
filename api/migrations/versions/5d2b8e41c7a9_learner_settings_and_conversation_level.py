"""learner settings and per-conversation level

Revision ID: 5d2b8e41c7a9
Revises: 3c1f5a9d7e42
Create Date: 2026-12-12 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '5d2b8e41c7a9'
down_revision: Union[str, Sequence[str], None] = '3c1f5a9d7e42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'learner_settings',
        sa.Column('id', sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column('level', sa.Text(), server_default='B1', nullable=False),
        sa.Column('dialect', sa.Text(), server_default='neutral', nullable=False),
        sa.CheckConstraint('id = 1', name='learner_settings_singleton'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.execute("INSERT INTO learner_settings (id) VALUES (1)")
    # Existing conversations were effectively B1 / neutral, which is what the defaults backfill.
    op.add_column(
        'conversations', sa.Column('level', sa.Text(), server_default='B1', nullable=False)
    )
    op.add_column(
        'conversations', sa.Column('dialect', sa.Text(), server_default='neutral', nullable=False)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('conversations', 'dialect')
    op.drop_column('conversations', 'level')
    op.drop_table('learner_settings')
