"""Replace usernames with email login and name-based public profile slugs.

Revision ID: e7f1a2b3c4d5
Revises: d4a8e6b1c093
Create Date: 2026-12-19
"""
from alembic import op
import re
import sqlalchemy as sa
import unicodedata

revision = "e7f1a2b3c4d5"
down_revision = "d4a8e6b1c093"
branch_labels = None
depends_on = None


def _slugify(value):
    ascii_value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")


def _column_names(conn):
    return {column["name"] for column in sa.inspect(conn).get_columns("user_account")}


def upgrade():
    conn = op.get_bind()
    columns = _column_names(conn)

    # A previous attempt may have added this column before failing. Make the
    # migration safe to rerun from that partially upgraded database state.
    if "slug" not in columns:
        op.add_column("user_account", sa.Column("slug", sa.String(length=80), nullable=True))

    taken = set()
    rows = conn.execute(sa.text(
        "SELECT id, first_name, last_name FROM user_account ORDER BY id"
    )).all()
    for user_id, first_name, last_name in rows:
        base = _slugify(f"{first_name or ''}-{last_name or ''}") or "user"
        number = 1
        suffix = f"-{number}"
        slug = f"{base[:80 - len(suffix)]}{suffix}".strip("-")
        while slug in taken:
            number += 1
            suffix = f"-{number}"
            slug = f"{base[:80 - len(suffix)]}{suffix}".strip("-")
        taken.add(slug)
        conn.execute(sa.text(
            "UPDATE user_account SET slug = :slug WHERE id = :id"
        ), {"slug": slug, "id": user_id})

    # Only drop username if it is still present. This also handles a retry
    # after SQLite completed the table rebuild but failed later in the upgrade.
    columns = _column_names(conn)
    if "username" in columns:
        if conn.dialect.name == "sqlite":
            with op.batch_alter_table("user_account", recreate="always") as batch:
                batch.drop_column("username")
        else:
            op.drop_column("user_account", "username")

    indexes = {index["name"] for index in sa.inspect(conn).get_indexes("user_account")}
    if "ix_user_account_slug" not in indexes:
        op.create_index("ix_user_account_slug", "user_account", ["slug"], unique=True)


def downgrade():
    conn = op.get_bind()
    columns = _column_names(conn)
    if "username" not in columns:
        op.add_column("user_account", sa.Column("username", sa.String(length=50), nullable=True))
        for user_id, slug in conn.execute(sa.text("SELECT id, slug FROM user_account ORDER BY id")):
            conn.execute(sa.text(
                "UPDATE user_account SET username = :username WHERE id = :id"
            ), {"username": slug, "id": user_id})
        with op.batch_alter_table("user_account") as batch_op:
            batch_op.alter_column("username", existing_type=sa.String(length=50), nullable=False)
            batch_op.create_unique_constraint("uq_user_account_username", ["username"])

    indexes = {index["name"] for index in sa.inspect(conn).get_indexes("user_account")}
    if "ix_user_account_slug" in indexes:
        op.drop_index("ix_user_account_slug", table_name="user_account")
    if "slug" in _column_names(conn):
        op.drop_column("user_account", "slug")
