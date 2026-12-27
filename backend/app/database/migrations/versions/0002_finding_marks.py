"""marks that users set on findings

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('finding_marks',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('environment_id', sa.String(length=32), nullable=False),
    sa.Column('fingerprint', sa.String(length=400), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('priority', sa.String(length=16), nullable=False),
    sa.Column('agent', sa.String(length=32), nullable=False),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('marked_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('basis', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('outcome', sa.String(length=32), nullable=True),
    sa.Column('checked_scan_id', sa.String(length=32), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['environment_id'], ['environments.id'], name=op.f('fk_finding_marks_environment_id_environments'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_finding_marks')),
    sa.UniqueConstraint('environment_id', 'fingerprint', name=op.f('uq_finding_marks_environment_id'))
    )
    # "Dismissed" became "not needed".
    op.execute("UPDATE findings SET status = 'not_needed' WHERE status = 'dismissed'")


def downgrade() -> None:
    op.execute("UPDATE findings SET status = 'dismissed' WHERE status = 'not_needed'")
    op.execute("UPDATE findings SET status = 'acknowledged' WHERE status = 'corrected'")
    op.execute("UPDATE findings SET status = 'open' WHERE status IN ('confirmed', 'reopened')")
    op.drop_table('finding_marks')
