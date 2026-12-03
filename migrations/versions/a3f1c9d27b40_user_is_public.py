"""user is_public

Revision ID: a3f1c9d27b40
Revises: 04c3e9976e31
Create Date: 2026-12-03 09:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a3f1c9d27b40'
down_revision = '04c3e9976e31'
branch_labels = None
depends_on = None


def upgrade():
    # Existing users start with a private profile (server_default fills their rows).
    with op.batch_alter_table('user_account', schema=None) as batch_op:
        batch_op.add_column(sa.Column('is_public', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade():
    with op.batch_alter_table('user_account', schema=None) as batch_op:
        batch_op.drop_column('is_public')
