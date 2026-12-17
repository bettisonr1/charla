"""learner memory: mistake patterns, hits, practice

Revision ID: a7c4e9d2b815
Revises: 8e3f6a2c91b4
Create Date: 2026-12-17 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a7c4e9d2b815'
down_revision: Union[str, Sequence[str], None] = '8e3f6a2c91b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'conversations',
        sa.Column('memory_processed_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'mistake_patterns',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('label', sa.Text(), nullable=False),
        sa.Column('rule', sa.Text(), nullable=False),
        sa.Column('category', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), server_default='active', nullable=False),
        sa.Column('status_source', sa.Text(), server_default='rule', nullable=False),
        sa.Column('example_original', sa.Text(), server_default='', nullable=False),
        sa.Column('example_corrected', sa.Text(), server_default='', nullable=False),
        sa.Column(
            'created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column(
            'updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'pattern_hits',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('pattern_id', sa.Uuid(), nullable=False),
        sa.Column('message_id', sa.Uuid(), nullable=False),
        sa.Column('correction_index', sa.Integer(), nullable=False),
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['pattern_id'], ['mistake_patterns.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('message_id', 'correction_index'),
    )
    op.create_table(
        'pattern_practice',
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('pattern_id', sa.Uuid(), nullable=False),
        sa.Column('targeted', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('hits', sa.Integer(), server_default='0', nullable=False),
        sa.Column('correct_uses', sa.Integer(), server_default='0', nullable=False),
        sa.Column(
            'evidence', postgresql.JSONB(astext_type=sa.Text()), server_default='[]',
            nullable=False,
        ),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['pattern_id'], ['mistake_patterns.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('conversation_id', 'pattern_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('pattern_practice')
    op.drop_table('pattern_hits')
    op.drop_table('mistake_patterns')
    op.drop_column('conversations', 'memory_processed_at')
