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


def test_trips_are_listed_on_their_page_and_on_me(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Lisbon in December", "query": QUERY})
    for url in ("/trip", "/me"):
        page = ana.get(url).get_data(as_text=True)
        assert "Lisbon in December" in page and "8 Dec" in page and "M1" in page
    assert "Lisbon in December" not in client_for(app, "rui").get("/trip").get_data(as_text=True)
    assert ana.get("/trips").status_code == 302


def test_trips_stay_off_the_public_profile(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Secret plan", "query": QUERY})
    ana.post("/me/privacy", data={"is_public": "1"})
    page = app.test_client().get("/users/ana")
    assert page.status_code == 200 and "Secret plan" not in page.get_data(as_text=True)


def test_rename(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "One", "query": QUERY})
    ana.post("/trip/saved", data={"name": "Two", "query": QUERY})
    one = next(t for t in saved(app) if t.name == "One")
    url = f"/trip/saved/{one.id}/rename"

    assert client_for(app, "rui").post(url, data={"name": "Mine now"}).status_code == 404
    page = ana.post(url, data={"name": "Two"}, follow_redirects=True)
    assert "already have a trip called" in page.get_data(as_text=True)
    ana.post(url, data={"name": "   "})
    assert sorted(t.name for t in saved(app)) == ["One", "Two"]

    response = ana.post(url, data={"name": "Three", "back": "me"})
    assert response.location.endswith("/me#my-trips")
    assert sorted(t.name for t in saved(app)) == ["Three", "Two"]


# --- the toolbar: opening, saving in place, copying

def only_trip(app):
    [trip] = saved(app)
    return trip


def test_saving_opens_the_new_trip(app, users):
    ana = client_for(app, "ana")
    response = ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    assert f"trip={only_trip(app).id}" in response.location
    page = ana.get(response.location).get_data(as_text=True)
    assert "All changes saved" in page and "Unsaved changes" not in page
    assert "Keep this trip" not in page


def test_a_new_trip_says_it_is_not_saved(app, users):
    page = client_for(app, "ana").get(f"/trip?{QUERY}").get_data(as_text=True)
    assert "not saved yet" in page and "Save trip" in page and "Save changes" not in page


def test_changes_to_an_open_trip_are_flagged_until_saved(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    trip = only_trip(app)

    assert "Unsaved changes" not in ana.get(f"/trip?{trip.query}&trip={trip.id}").get_data(as_text=True)
    changed = ana.get(f"/trip?{trip.query}&pct=150&trip={trip.id}").get_data(as_text=True)
    assert "Unsaved changes" in changed and "Discard changes" in changed

    response = ana.post(f"/trip/saved/{trip.id}/update", data={"name": "Lisbon", "query": trip.query + "&pct=150"})
    assert response.status_code == 302 and f"trip={trip.id}" in response.location
    assert "pct=150" in only_trip(app).query                 # saved in place: still one trip
    assert "Unsaved changes" not in ana.get(response.location).get_data(as_text=True)


def test_an_open_trip_can_be_renamed_while_saving(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "One", "query": QUERY})
    ana.post("/trip/saved", data={"name": "Two", "query": QUERY})
    one = next(t for t in saved(app) if t.name == "One")
    url = f"/trip/saved/{one.id}/update"

    page = ana.post(url, data={"name": "Two", "query": QUERY + "&pct=150"}, follow_redirects=True)
    assert "already have a trip called" in page.get_data(as_text=True)
    unchanged = next(t for t in saved(app) if t.id == one.id)
    assert (unchanged.name, "pct=150" in unchanged.query) == ("One", False)    # nothing was changed

    ana.post(url, data={"name": "Three", "query": QUERY + "&pct=150"})
    renamed = next(t for t in saved(app) if t.id == one.id)
    assert renamed.name == "Three" and "pct=150" in renamed.query


def test_an_open_trip_cannot_be_saved_empty(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    trip = only_trip(app)
    ana.post(f"/trip/saved/{trip.id}/update", data={"name": "Lisbon", "query": "from=2026-12-08"})
    assert only_trip(app).query == trip.query


def test_save_as_copy_keeps_the_original_and_never_reuses_a_name(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    trip = only_trip(app)
    url = f"/trip/saved/{trip.id}/copy"

    response = ana.post(url, data={"name": "Lisbon", "query": QUERY + "&pct=150"})
    ana.post(url, data={"name": "Lisbon", "query": QUERY + "&pct=75"})
    by_name = {t.name: t for t in saved(app)}
    assert sorted(by_name) == ["Lisbon", "Lisbon (copy 2)", "Lisbon (copy)"]
    assert "pct=" not in by_name["Lisbon"].query                       # the original is as it was
    assert "pct=150" in by_name["Lisbon (copy)"].query
    assert f"trip={by_name['Lisbon (copy)'].id}" in response.location  # the copy is now the open trip


def test_someone_elses_trip_cannot_be_updated_copied_or_opened(app, users):
    client_for(app, "ana").post("/trip/saved", data={"name": "Secret plan", "query": QUERY})
    trip = only_trip(app)
    rui = client_for(app, "rui")
    assert rui.post(f"/trip/saved/{trip.id}/update", data={"name": "Mine", "query": QUERY}).status_code == 404
    assert rui.post(f"/trip/saved/{trip.id}/copy", data={"query": QUERY}).status_code == 404
    page = rui.get(f"/trip?{QUERY}&trip={trip.id}").get_data(as_text=True)      # treated as a new trip
    assert "Secret plan" not in page and "not saved yet" in page
    assert only_trip(app).name == "Secret plan"


def test_the_open_trip_is_marked_in_the_reel_and_kept_by_actions(app, users):
    ana = client_for(app, "ana")
    ana.post("/trip/saved", data={"name": "Lisbon", "query": QUERY})
    trip = only_trip(app)
    page = ana.get(f"/trip?{trip.query}&trip={trip.id}").get_data(as_text=True)
    assert 'aria-current="true"' in page and f"&amp;trip={trip.id}" in page
    response = ana.get(f"/trip?{trip.query}&trip={trip.id}&action=update")
    assert response.status_code in (200, 302)
    removed = ana.get(f"/trip?{trip.query}&trip={trip.id}&action=remove:1")
    assert removed.status_code == 302 and f"trip={trip.id}" in removed.location
