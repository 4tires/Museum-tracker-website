"""English names of museums and exhibitions: shown under the original, and searchable."""

import pytest

from app import create_app
from app.extensions import db
from app.models import Exhibition, Museum, MuseumPass, Ticket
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
        assert str(db.engine.url) == "sqlite://"
        db.create_all()
        coaches = Museum(id=1, name="Museu dos Coches", name_en="Coach Museum",
                         city="Lisbon", country="PT", address="x")
        show = Exhibition(id=1, name="Elas foram", name_en="They went", is_permanent=True)
        coaches.exhibitions = [show]
        coaches.tickets = [Ticket(label="Card", price=0, currency="EUR",
                                  museum_pass=MuseumPass(name="City card"), exhibitions=[show])]
        db.session.add_all([coaches, Museum(id=2, name="MACAM", city="Lisbon", country="PT", address="y")])
        db.session.commit()
    yield app.test_client()
    with app.app_context():
        db.drop_all()


def test_pages_show_both_names(client):
    museum = client.get("/museums/1").get_data(as_text=True)
    assert "Museu dos Coches" in museum and "Coach Museum" in museum and "They went" in museum
    assert "They went" in client.get("/exhibitions/1").get_data(as_text=True)
    assert "Coach Museum" in client.get("/museums").get_data(as_text=True)


def test_nothing_is_shown_without_an_english_name(client):
    assert 'class="name-en"' not in client.get("/museums/2").get_data(as_text=True)


def test_pass_search_finds_a_museum_by_its_english_name(client):
    assert "City card" in client.get("/passes?q=coach+museum").get_data(as_text=True)
    assert "City card" not in client.get("/passes?q=zzzz").get_data(as_text=True)
