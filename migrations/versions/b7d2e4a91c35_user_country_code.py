"""user resident_country as a 2-letter code

Revision ID: b7d2e4a91c35
Revises: a3f1c9d27b40
Create Date: 2026-12-04 12:00:00.000000

The column is replaced (add, copy, drop, rename) instead of altered: altering a
type makes SQLite rebuild user_account, and dropping the old table with foreign
keys on would delete the rows that cascade from it.
"""
import unicodedata

from alembic import op
import pycountry
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7d2e4a91c35'
down_revision = 'a3f1c9d27b40'
branch_labels = None
depends_on = None


# Spellings pycountry doesn't know. Add to this if the upgrade reports a value.
EXTRA_NAMES = {
    "portugal": "PT", "espanha": "ES", "franca": "FR", "alemanha": "DE", "italia": "IT",
    "belgica": "BE", "paises baixos": "NL", "holanda": "NL", "the netherlands": "NL",
    "holland": "NL", "reino unido": "GB", "uk": "GB", "england": "GB", "brasil": "BR",
    "grecia": "GR", "irlanda": "IE", "suica": "CH", "estados unidos": "US", "usa": "US",
}


def _fold(text):
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def _code_for(written):
    known = dict(EXTRA_NAMES)
    for c in pycountry.countries:
        for name in (c.alpha_2, c.alpha_3, c.name,
                     getattr(c, "common_name", ""), getattr(c, "official_name", "")):
            if name:
                known[_fold(name)] = c.alpha_2
    return known.get(_fold(written))


def upgrade():
    connection = op.get_bind()
    written = connection.execute(sa.text("SELECT DISTINCT resident_country FROM user_account")).scalars().all()
    codes = {value: _code_for(value) for value in written}
    # Checked before anything changes, so a failed upgrade leaves the table as it was.
    unknown = sorted(str(value) for value, code in codes.items() if code is None)
    if unknown:
        raise RuntimeError(
            f"No country code for: {', '.join(unknown)}. Add them to EXTRA_NAMES in this migration."
        )

    op.add_column('user_account', sa.Column('country_code', sa.String(length=2), server_default='', nullable=False))
    for value, code in codes.items():
        connection.execute(
            sa.text("UPDATE user_account SET country_code = :code WHERE resident_country = :value"),
            {"code": code, "value": value},
        )
    op.drop_column('user_account', 'resident_country')
    op.alter_column('user_account', 'country_code', new_column_name='resident_country')


def downgrade():
    # The codes stay as they are; only the column's declared length goes back.
    op.add_column('user_account', sa.Column('country_text', sa.String(length=50), server_default='', nullable=False))
    op.execute("UPDATE user_account SET country_text = resident_country")
    op.drop_column('user_account', 'resident_country')
    op.alter_column('user_account', 'country_text', new_column_name='resident_country')
