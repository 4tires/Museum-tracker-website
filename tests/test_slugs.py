"""Museum slugs: making them, the /museums/<slug> address, and the migration that backfills them."""

import sqlite3

import pytest
from alembic import command
from alembic.config import Config as AlembicConfig

from app import create_app
from app.extensions import db
from app.models import Museum
from app.slugs import make_slug, slugify
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def client(app):
    with app.app_context():
        db.create_all()
        db.session.add_all([
            Museum(id=1, name="Museu Nacional de Arte Antiga", city="Lisboa", country="PT", address="x"),
            Museum(id=2, name="Louvre", city="Paris", country="FR", address="x"),
        ])
        db.session.commit()
    yield app.test_client()
    with app.app_context():
        db.drop_all()


def test_slugify():
    assert slugify("Museu Nacional de Arte Antiga") == "museu-nacional-de-arte-antiga"
    assert slugify("Musée d'Orsay") == "musee-d-orsay"
    assert slugify("美術館") == ""


def test_make_slug_avoids_collisions_and_pure_numbers():
    assert make_slug("Louvre", "Paris", set()) == "louvre"
    assert make_slug("Louvre", "Paris", {"louvre"}) == "louvre-paris"
    assert make_slug("Louvre", "Paris", {"louvre", "louvre-paris"}) == "louvre-paris-2"
    assert make_slug("123", "X", set()) == "museum-123"
    assert make_slug("美術館", "Tokyo", set()) == "museum"


def test_new_museums_get_slugs_even_in_one_flush(app, client):
    with app.app_context():
        db.session.add_all([Museum(name="Louvre", city="Lens", country="FR", address="x"),
                            Museum(name="Louvre", city="Abu Dhabi", country="AE", address="x")])
        db.session.commit()
        slugs = set(db.session.scalars(db.select(Museum.slug)))
        assert len(slugs) == 4 and "louvre" in slugs


def test_slug_address_and_old_numeric_address(client):
    assert client.get("/museums/louvre").status_code == 200
    assert client.get("/museums/2").status_code == 200           # old address still opens
    assert client.get("/museums/nope").status_code == 404
    assert client.get("/museums/%C2%B2").status_code == 404
    assert client.get("/museums/louvre/archive").status_code == 200
    assert b"/museums/louvre" in client.get("/museums").data


def test_slug_survives_a_rename(app, client):
    with app.app_context():
        db.session.get(Museum, 2).name = "Louvre Museum"
        db.session.commit()
    assert client.get("/museums/louvre").status_code == 200


def test_migration_backfills_slugs(tmp_path):
    path = tmp_path / "old.db"

    class OldDb(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{path}"

    cfg = AlembicConfig("migrations/alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    app = create_app(OldDb)
    with app.app_context():
        command.upgrade(cfg, "9b1d6f3a82c7")
        raw = sqlite3.connect(path)
        raw.executemany(
            "INSERT INTO museum (name, city, country, address, created_at, updated_at) "
            "VALUES (?, ?, 'PT', 'x', '2026-01-01', '2026-01-01')",
            [("Louvre", "Paris"), ("Louvre", "Lens"), ("Museu do Oriente", "Lisboa")])
        raw.commit()
        raw.close()
        command.upgrade(cfg, "head")
        raw = sqlite3.connect(path)
        slugs = [r[0] for r in raw.execute("SELECT slug FROM museum ORDER BY id")]
        raw.close()
    assert slugs == ["louvre", "louvre-lens", "museu-do-oriente"]
