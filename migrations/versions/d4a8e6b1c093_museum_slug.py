"""museum slug for readable page addresses

Revision ID: d4a8e6b1c093
Revises: 9b1d6f3a82c7
Create Date: 2026-12-18 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

from app.slugs import make_slug


# revision identifiers, used by Alembic.
revision = 'd4a8e6b1c093'
down_revision = '9b1d6f3a82c7'
branch_labels = None
depends_on = None


# No batch_alter_table, for the reason given in 9b1d6f3a82c7: rebuilding `museum`
# would cascade into the rows that reference it. A plain column and a plain index
# can be added in place.
def upgrade():
    op.add_column('museum', sa.Column('slug', sa.String(length=80), nullable=True))
    conn = op.get_bind()
    taken = set()
    for museum_id, name, city in conn.execute(sa.text("SELECT id, name, city FROM museum ORDER BY id")).all():
        slug = make_slug(name, city, taken)
        taken.add(slug)
        conn.execute(sa.text("UPDATE museum SET slug = :slug WHERE id = :id"), {"slug": slug, "id": museum_id})
    op.create_index('ix_museum_slug', 'museum', ['slug'], unique=True)


def downgrade():
    op.drop_index('ix_museum_slug', table_name='museum')
    op.drop_column('museum', 'slug')
