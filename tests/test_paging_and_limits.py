"""Pagination, the saved-trip cap, double-submit races and the rating picker."""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.extensions import db
from app.models import Museum, MuseumReview, SavedTrip, User
from app.museums.inputs import paginate
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False
    SECURITY_EMAIL_VALIDATOR_ARGS = {"check_deliverability": False}


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def client(app):
    with app.app_context():
        db.create_all()
        db.session.add(Museum(id=1, name="M", city="Lisbon", country="PT", address="x"))
        db.session.add(User(id=1, username="ana", first_name="a", last_name="a", email="a@example.com",
                            password="x", birth_date=date(1990, 1, 1), resident_country="PT",
                            resident_municipality="Lisbon", fs_uniquifier="ana", is_public=True))
        db.session.commit()
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = "ana"
        s["_fresh"] = True
    yield c
    with app.app_context():
        db.drop_all()


def test_paginate_clamps_page_numbers():
    items = list(range(25))
    assert paginate(items, "2", 10).items == list(range(10, 20))
    assert paginate(items, "99", 10).number == 3
    assert paginate(items, "0", 10).number == 1
    assert paginate(items, "²", 10).number == 1
    assert paginate([], None, 10).pages == 1 and not paginate([], None, 10).has_pages


def test_museum_list_is_paged(app, client):
    with app.app_context():
        db.session.add_all(Museum(name=f"Museum {i:03}", city="Porto", country="PT", address="x")
                           for i in range(30))
        db.session.commit()
    first = client.get("/museums")
    assert first.status_code == 200 and b"Page 1 of 2" in first.data
    assert b'rel="next"' in first.data
    second = client.get("/museums?page=2")
    assert b"Page 2 of 2" in second.data
    assert client.get("/museums?page=banana").status_code == 200
    assert client.get("/museums?page=999").status_code == 200


def test_reviews_are_paged_and_keep_their_anchor(app, client):
    with app.app_context():
        for i in range(2, 16):
            db.session.add(User(id=i, username=f"u{i}", first_name="a", last_name="a",
                                email=f"u{i}@example.com", password="x", birth_date=date(1990, 1, 1),
                                resident_country="PT", resident_municipality="Lisbon",
                                fs_uniquifier=f"u{i}", is_public=True))
            db.session.add(MuseumReview(user_id=i, museum_id=1, rating=5, review=f"text {i}"))
        db.session.commit()
    r = client.get("/museums/1")
    assert r.status_code == 200 and b"Page 1 of 2" in r.data
    assert b"rpage=2" in r.data and b"#reviews" in r.data
    assert client.get("/museums/1?rpage=2").status_code == 200


def test_saved_trip_cap(app, client):
    with app.app_context():
        db.session.add_all(SavedTrip(user_id=1, name=f"t{i}", query="m=1") for i in range(50))
        db.session.commit()
    client.post("/trip/saved", data={"name": "one more", "query": "m=1"})
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(SavedTrip)) == 50


def test_saving_a_trip_below_the_cap_works(app, client):
    client.post("/trip/saved", data={"name": "first", "query": "m=1"})
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(SavedTrip)) == 1


def _commit_fails(monkeypatch):
    def boom():
        raise IntegrityError("x", {}, Exception("duplicate"))
    monkeypatch.setattr(db.session, "commit", boom)


def test_double_submitted_visit_does_not_500(app, client, monkeypatch):
    _commit_fails(monkeypatch)
    r = client.post("/museums/1/log", data={"visit_date": "2020-01-01"}, follow_redirects=True)
    assert r.status_code == 200 and b"already saved" in r.data


def test_double_submitted_wishlist_does_not_500(app, client, monkeypatch):
    _commit_fails(monkeypatch)
    r = client.post("/museums/1/wishlist", data={"action": "add"}, follow_redirects=True)
    assert r.status_code == 200


def test_double_submitted_trip_name_does_not_500(app, client, monkeypatch):
    _commit_fails(monkeypatch)
    r = client.post("/trip/saved", data={"name": "x", "query": "m=1"}, follow_redirects=True)
    assert r.status_code == 200


def test_rating_picker_posts_its_value(app, client):
    page = client.get("/museums/1").data
    assert page.count(b'name="rating"') == 11               # 1..10 and "No rating"
    client.post("/museums/1/log", data={"rating": "7", "review": "nice"})
    with app.app_context():
        assert db.session.scalar(db.select(MuseumReview.rating)) == 7
    assert b'value="7" class="visually-hidden" checked' in client.get("/museums/1").data
    client.post("/museums/1/log", data={"rating": "", "review": "nice"})   # "No rating"
    with app.app_context():
        assert db.session.scalar(db.select(MuseumReview.rating)) is None
