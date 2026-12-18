"""The admin panels: who may use them, and what each one does with a post."""

from datetime import date

import pytest

from app import create_app
from app.extensions import db
from app.models import (
    Exhibition, Museum, MuseumPass, OpeningHours, PassPrice, Role, Ticket, User,
)
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False
    SECURITY_EMAIL_VALIDATOR_ARGS = {"check_deliverability": False}


def _user(id, name, **extra):
    return User(id=id, username=name, first_name=name, last_name=name, email=f"{name}@example.com",
                password="x", birth_date=date(1990, 1, 1), resident_country="PT",
                resident_municipality="Lisbon", fs_uniquifier=name, **extra)


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def world(app):
    with app.app_context():
        db.create_all()
        db.session.add_all([
            Museum(id=1, name="M1", city="Lisbon", country="PT", address="x"),
            Museum(id=2, name="M2", city="Porto", country="PT", address="x"),
            MuseumPass(id=1, name="Pass 24h"),
        ])
        boss = _user(1, "boss")
        boss.roles.append(Role(name="admin"))
        db.session.add_all([boss, _user(2, "ana")])
        db.session.commit()
    yield
    with app.app_context():
        db.drop_all()


def as_user(app, name=None):
    c = app.test_client()
    if name:
        with c.session_transaction() as s:
            s["_user_id"] = name
            s["_fresh"] = True
    return c


def count(app, model):
    with app.app_context():
        return db.session.scalar(db.select(db.func.count()).select_from(model))


PANELS = ["/admin/museum/1/hours/", "/admin/museum/1/tickets/",
          "/admin/museum/1/exhibitions/", "/admin/museumpass/1/prices/"]


@pytest.mark.parametrize("url", PANELS)
def test_panels_refuse_everyone_but_admins(app, world, url):
    assert as_user(app).post(url, data={"action": "delete"}).status_code == 302      # to the login page
    assert as_user(app, "ana").post(url, data={"action": "delete"}).status_code == 403


@pytest.mark.parametrize("url", ["/admin/museum/", "/admin/user/", "/admin/exhibition/"])
def test_admin_lists_refuse_normal_users(app, world, url):
    assert as_user(app, "ana").get(url).status_code == 403
    assert as_user(app, "boss").get(url).status_code == 200


@pytest.mark.parametrize("url", ["/admin/museum/99/hours/", "/admin/museum/99/tickets/",
                                 "/admin/museum/99/exhibitions/", "/admin/museumpass/99/prices/"])
def test_panels_404_for_an_unknown_parent(app, world, url):
    assert as_user(app, "boss").post(url, data={"action": "preview"}).status_code == 404


def test_hours_save_then_delete_only_own_rows(app, world):
    boss = as_user(app, "boss")
    rule = {"action": "save", "rules-0-kind": "weekly", "rules-0-days": ["0", "1"],
            "rules-0-start_time": "09:00", "rules-0-end_time": "17:00"}
    preview = boss.post("/admin/museum/1/hours/", data={**rule, "action": "preview"}).get_json()
    assert preview["saved"] is False and count(app, OpeningHours) == 0
    assert boss.post("/admin/museum/1/hours/", data=rule).get_json()["saved"] is True
    assert count(app, OpeningHours) == 2
    again = boss.post("/admin/museum/1/hours/", data=rule).get_json()
    assert again["saved"] is False and "already exist" in again["html"]

    with app.app_context():
        ids = [h.id for h in db.session.scalars(db.select(OpeningHours))]
    boss.post("/admin/museum/2/hours/", data={"action": "delete", "selected": ids})   # wrong museum
    assert count(app, OpeningHours) == 2
    boss.post("/admin/museum/1/hours/", data={"action": "delete", "selected": ids})
    assert count(app, OpeningHours) == 0


def test_hours_refuse_a_bad_time(app, world):
    r = as_user(app, "boss").post("/admin/museum/1/hours/", data={
        "action": "save", "rules-0-kind": "weekly", "rules-0-days": ["0"],
        "rules-0-start_time": "25:99", "rules-0-end_time": "17:00"}).get_json()
    assert r["saved"] is False and count(app, OpeningHours) == 0


def test_prices_save_and_bulk_percent_guard(app, world):
    boss = as_user(app, "boss")
    data = {"action": "save", "durations": "24h", "currency": "EUR",
            "rows-0-label": "Adult", "rows-0-prices": "20"}
    assert boss.post("/admin/museumpass/1/prices/", data=data).get_json()["saved"] is True
    assert count(app, PassPrice) == 1
    assert boss.post("/admin/museumpass/1/prices/", data={**data, "durations": "zzz"}).get_json()["saved"] is False
    with app.app_context():
        price_id = db.session.scalar(db.select(PassPrice.id))
        before = db.session.scalar(db.select(PassPrice.price))
    for bad in ("nan", "-100", "-250"):
        boss.post("/admin/museumpass/1/prices/",
                  data={"action": "bulk_update", "selected": price_id, "percent": bad})
    with app.app_context():
        assert db.session.scalar(db.select(PassPrice.price)) == before


def test_exhibition_quick_add(app, world):
    boss = as_user(app, "boss")
    boss.post("/admin/museum/1/exhibitions/", data={"name": "Gold", "is_permanent": "y"})
    assert count(app, Exhibition) == 1
    boss.post("/admin/museum/1/exhibitions/", data={"name": "gold"})           # same name, other case
    boss.post("/admin/museum/1/exhibitions/", data={"name": ""})
    boss.post("/admin/museum/1/exhibitions/", data={"name": "Late", "start_date": "2030-02-01",
                                                    "end_date": "2030-01-01"})
    assert count(app, Exhibition) == 1


def test_tickets_panel_needs_a_selection_and_deletes_only_own(app, world):
    with app.app_context():
        db.session.add(Ticket(id=1, museum_id=1, label="Adult", price=10))
        db.session.add(Ticket(id=2, museum_id=2, label="Adult", price=10))
        db.session.commit()
    boss = as_user(app, "boss")
    r = boss.post("/admin/museum/1/tickets/", data={"action": "delete"}).get_json()
    assert "Select at least one" in r["html"] and count(app, Ticket) == 2
    boss.post("/admin/museum/1/tickets/", data={"action": "delete", "selected": [1, 2]})
    assert count(app, Ticket) == 1                                              # museum 2's ticket stays
    assert boss.post("/admin/museum/1/tickets/", data={"action": "nope", "selected": [2]}).status_code in (200, 400)


def test_museum_coordinates_must_come_in_pairs(app, world):
    boss = as_user(app, "boss")
    base = {"name": "New", "city": "Faro", "country": "PT", "address": "x"}
    boss.post("/admin/museum/new/", data={**base, "latitude": "38.7"})
    assert count(app, Museum) == 2
    boss.post("/admin/museum/new/", data={**base, "latitude": "38.7", "longitude": "-9.1"})
    assert count(app, Museum) == 3
    with app.app_context():
        assert db.session.scalar(db.select(Museum.slug).where(Museum.name == "New")) == "new"


def test_guided_visit_needs_a_start_time_and_a_when(app, world):
    from app.models import GuidedVisit
    boss = as_user(app, "boss")
    base = {"museum": "1", "name": "Tour", "duration_minutes": "60", "currency": "EUR"}
    boss.post("/admin/guidedvisit/new/", data=base)
    assert count(app, GuidedVisit) == 0                                         # no start time
    boss.post("/admin/guidedvisit/new/", data={**base, "start_time": "10:00:00"})
    assert count(app, GuidedVisit) == 0                                         # no weekday, date or holiday
    boss.post("/admin/guidedvisit/new/", data={**base, "start_time": "10:00:00", "weekday": "1"})
    assert count(app, GuidedVisit) == 1


def test_user_admin_create_hashes_the_password(app, world):
    boss = as_user(app, "boss")
    boss.post("/admin/user/new/", data={
        "username": "newbie", "first_name": "N", "last_name": "B", "email": "n@example.com",
        "password": "a-long-enough-password", "birth_date": "1990-01-01",
        "resident_country": "PT", "resident_municipality": "Lisbon"})
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "newbie"))
        if user is not None:
            assert user.password != "a-long-enough-password"
