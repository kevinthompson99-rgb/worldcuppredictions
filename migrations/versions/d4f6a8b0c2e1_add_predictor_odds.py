"""Add predictor_odds table

Revision ID: d4f6a8b0c2e1
Revises: c8e4f1a2b3d5
Create Date: 2026-12-03 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd4f6a8b0c2e1'
down_revision = 'c8e4f1a2b3d5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('predictor_odds',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('fixture_id', sa.Integer(), nullable=False),
        sa.Column('fetched_at', sa.DateTime(), nullable=False),
        sa.Column('home_odds', sa.Float(), nullable=False),
        sa.Column('draw_odds', sa.Float(), nullable=False),
        sa.Column('away_odds', sa.Float(), nullable=False),
        sa.Column('over25_odds', sa.Float(), nullable=True),
        sa.Column('under25_odds', sa.Float(), nullable=True),
        sa.Column('bookmaker_count', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['fixture_id'], ['fixtures.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('predictor_odds', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_predictor_odds_fixture_id'), ['fixture_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_predictor_odds_fetched_at'), ['fetched_at'], unique=False)


def downgrade():
    with op.batch_alter_table('predictor_odds', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_predictor_odds_fetched_at'))
        batch_op.drop_index(batch_op.f('ix_predictor_odds_fixture_id'))
    op.drop_table('predictor_odds')
