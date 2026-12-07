"""Saving, reopening and deleting trips, against a throwaway in-memory database."""

from datetime import date

import pytest

from app import create_app
from app.extensions import db
from app.models import Museum, SavedTrip, User
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"      # in memory: never the real database
    WTF_CSRF_ENABLED = False


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def users(app):
    with app.app_context():
        assert str(db.engine.url) == "sqlite://"   # drop_all below must not reach anything else
        db.create_all()
        db.session.add(Museum(id=1, name="M1", city="Lisbon", country="PT", address="Street 1"))
        ids = []
        for name in ("ana", "rui"):
            user = User(username=name, first_name=name, last_name=name, email=f"{name}@example.com",
                        password="unused", birth_date=date(1990, 1, 1), resident_country="PT",
                        resident_municipality="Lisbon", fs_uniquifier=name)
            db.session.add(user)
            db.session.flush()
            ids.append(user.id)
        db.session.commit()
    yield ids
    with app.app_context():
        db.drop_all()


def client_for(app, name):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = name          # Flask-Security finds users by fs_uniquifier
        session["_fresh"] = True
    return client


def saved(app):
    with app.app_context():
        return db.session.execute(db.select(SavedTrip)).scalars().all()


QUERY = "from=2026-12-08&to=2026-12-09&m=1&bat_2026-12-08=13%3A00&blen_2026-12-08=60&bname_2026-12-08="


def test_save_and_open(app, users):
    ana = client_for(app, "ana")
    assert ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY}).status_code == 302
    [trip] = saved(app)
    assert "bname_2026-12-08=" in trip.query

    page = ana.get(f"/trip?{trip.query}")
    assert page.status_code == 200 and "Lisbon" in page.get_data(as_text=True)
    assert ana.get(f"/trip.ics?{trip.query}").mimetype == "text/calendar"
    assert ana.get(f"/trip/print?{trip.query}").status_code == 200


def test_a_used_name_is_refused_not_overwritten(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    page = ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY + "&pct=150"}, follow_redirects=True)
    assert "already have a trip called" in page.get_data(as_text=True)
    [trip] = saved(app)
    assert "pct=150" not in trip.query
    # Another user may use the same name.
    client_for(app, "rui").post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    assert len(saved(app)) == 2


def test_a_trip_needs_a_name_and_a_museum(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "  ", "query": QUERY})
    ana.post("/trip/saved", data={"name": "Empty", "query": "from=2026-12-08"})
    assert saved(app) == []


def test_only_the_owner_sees_and_deletes_a_trip(app, users):
    client_for(app, "ana").post("/trip/saved", data={"name": "Secret plan", "query": QUERY})
    [trip] = saved(app)
    rui = client_for(app, "rui")
    assert "Secret plan" not in rui.get("/trip").get_data(as_text=True)
    assert rui.post(f"/trip/saved/{trip.id}/delete", data={"query": ""}).status_code == 404
    assert len(saved(app)) == 1

    client_for(app, "ana").post(f"/trip/saved/{trip.id}/delete", data={"query": ""})
    assert saved(app) == []
