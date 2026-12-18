"""Regression tests for bugs found in the code review."""

from datetime import date

import pytest

from app import create_app
from app.extensions import db
from app.models import Museum, User
from app.museums.trip import apply_action, parse_trip
from werkzeug.datastructures import MultiDict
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
        db.session.add(User(id=2, username="boss", first_name="b", last_name="b", email="b@example.com",
                            password="x", birth_date=date(1990, 1, 1), resident_country="PT",
                            resident_municipality="Lisbon", fs_uniquifier="boss"))
        db.session.commit()
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = "ana"
        s["_fresh"] = True
    yield c
    with app.app_context():
        db.drop_all()


# Strings that str.isdigit() accepts but int() rejects, and numbers SQLite can't hold.
WEIRD = ["²", "٣", "9" * 40]


@pytest.mark.parametrize("raw", WEIRD)
def test_parse_trip_survives_odd_digits(raw):
    args = MultiDict([("m", raw), ("m", "1"), ("ex_1", raw), ("exs_1", "1"), ("pick_1", raw),
                      ("dur_1", raw), ("travel_1_2", raw), ("blen_2026-12-17", raw),
                      ("bat_2026-12-17", "13:00"), ("try", f"{raw}:{raw}:hours"), ("pct", raw)])
    trip = parse_trip(args, date(2026, 12, 17))
    assert trip.museum_ids == [1]


@pytest.mark.parametrize("action", ["remove:²", "up:1:²", "unbreak:2026-12-17:²", "order:2026-12-17:²,1",
                                    "move:²:2026-12-17:first"])
def test_apply_action_survives_odd_digits(action):
    trip = parse_trip(MultiDict([("m", "1")]), date(2026, 12, 17))
    apply_action(trip, action)


def test_timezone_aware_pass_start_does_not_crash(client):
    r = client.get("/trip?from=2026-12-17&m=1&try=1:24:hours&trystart=2026-12-17T10:00%2B01:00")
    assert r.status_code == 200


def test_trip_page_with_odd_digits(client):
    assert client.get("/trip?m=%C2%B2&m=1&dur_1=%C2%B2").status_code == 200


@pytest.mark.parametrize("raw", WEIRD)
def test_compare_survives_odd_ids(client, raw):
    assert client.get(f"/passes/compare?ids={raw}&ids=1").status_code == 200


@pytest.mark.parametrize("raw", WEIRD)
def test_logging_a_visit_with_odd_numbers_is_refused_politely(client, raw):
    r = client.post("/museums/1/log", data={"rating": raw}, follow_redirects=True)
    assert r.status_code == 200
    assert "whole number" in r.get_data(as_text=True)


def test_admin_refuses_a_permanent_exhibition_with_an_end_date(app, client):
    with app.app_context():
        from app.models import Role
        boss = db.session.get(User, 2)
        boss.roles.append(Role(name="admin"))
        db.session.commit()
    with client.session_transaction() as s:
        s["_user_id"] = "boss"
    r = client.post("/admin/exhibition/new/", data={
        "museum": "1", "name": "X", "is_permanent": "y", "end_date": "2030-01-01"})
    assert r.status_code == 200
    assert "A permanent exhibition can&#39;t have an end date." in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.query(db.func.count()).select_from(
            __import__("app.models", fromlist=["x"]).Exhibition).scalar() == 0
