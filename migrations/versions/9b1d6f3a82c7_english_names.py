"""english names for museums and exhibitions

Revision ID: 9b1d6f3a82c7
Revises: 5f22f4e8c436
Create Date: 2026-12-16 08:50:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9b1d6f3a82c7'
down_revision = '5f22f4e8c436'
branch_labels = None
depends_on = None


# No batch_alter_table: that rebuilds the table, and dropping the old `museum`
# or `exhibition` with foreign keys on would cascade into the rows that
# reference them. SQLite can add and drop a plain column in place.
def upgrade():
    op.add_column('museum', sa.Column('name_en', sa.String(length=200), nullable=True))
    op.add_column('exhibition', sa.Column('name_en', sa.String(length=200), nullable=True))


def downgrade():
    op.drop_column('exhibition', 'name_en')
    op.drop_column('museum', 'name_en')
