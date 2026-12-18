"""Visits, review and wishlist, against a throwaway in-memory database."""

from datetime import date, timedelta

import pytest

from app import create_app
from app.extensions import db
from app.models import (
    Exhibition, ExhibitionVisit, ExhibitionWishlist, Museum, MuseumReview, MuseumVisit, MuseumWishlist, User,
)
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def world(app):
    with app.app_context():
        assert str(db.engine.url) == "sqlite://"
        db.create_all()
        db.session.add(Museum(id=1, name="M1", city="Lisbon", country="PT", address="Street 1"))
        db.session.flush()
        db.session.add(Exhibition(id=1, museum_id=1, name="Permanent", is_permanent=True))
        db.session.add(Exhibition(id=2, museum_id=1, name="Old", is_permanent=False,
                                  start_date=date(2020, 1, 1), end_date=date(2020, 6, 1)))
        for name in ("ana", "rui"):
            db.session.add(User(username=name, first_name=name, last_name=name, email=f"{name}@example.com",
                                password="unused", birth_date=date(1990, 1, 1), resident_country="PT",
                                resident_municipality="Lisbon", fs_uniquifier=name))
        db.session.commit()
    yield
    with app.app_context():
        db.drop_all()


def client_for(app, name):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = name
        session["_fresh"] = True
    return client


def rows(app, model):
    with app.app_context():
        return db.session.execute(db.select(model)).scalars().all()


TODAY = date.today().isoformat()


def test_visit_and_review_from_one_form(app, world):
    r = client_for(app, "ana").post("/museums/1/log", data={"visit_date": TODAY, "rating": "8", "review": "Lovely"})
    assert r.status_code == 302 and r.location.endswith("/museums/m1#your-activity")
    [visit], [review] = rows(app, MuseumVisit), rows(app, MuseumReview)
    assert str(visit.visit_date) == TODAY and (review.rating, review.review) == (8, "Lovely")


def test_review_without_visit_and_visit_without_review(app, world):
    ana = client_for(app, "ana")
    ana.post("/museums/1/log", data={"rating": "6"})
    assert not rows(app, MuseumVisit) and rows(app, MuseumReview)[0].rating == 6
    ana.post("/museums/1/log", data={"visit_date": TODAY})
    assert len(rows(app, MuseumVisit)) == 1 and rows(app, MuseumReview)[0].rating == 6   # review untouched


def test_editing_the_review_does_not_add_a_second_one(app, world):
    ana = client_for(app, "ana")
    ana.post("/museums/1/log", data={"rating": "6", "review": "ok"})
    ana.post("/museums/1/log", data={"rating": "9", "review": "better on second thought"})
    [review] = rows(app, MuseumReview)
    assert (review.rating, review.review) == (9, "better on second thought")


def test_same_day_twice_is_one_visit_and_other_days_are_allowed(app, world):
    ana = client_for(app, "ana")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    for day in (TODAY, TODAY, yesterday):
        ana.post("/museums/1/log", data={"visit_date": day})
    assert len(rows(app, MuseumVisit)) == 2


@pytest.mark.parametrize("data", [
    {},                                                               # nothing at all
    {"visit_date": (date.today() + timedelta(days=1)).isoformat()},   # future
    {"visit_date": "not-a-date"},
    {"rating": "0"}, {"rating": "11"}, {"rating": "abc"},
    {"review": "x" * 5001},
])
def test_bad_forms_save_nothing(app, world, data):
    client_for(app, "ana").post("/museums/1/log", data=data)
    assert not rows(app, MuseumVisit) and not rows(app, MuseumReview)


def test_delete_visit_and_review_only_your_own(app, world):
    ana, rui = client_for(app, "ana"), client_for(app, "rui")
    ana.post("/museums/1/log", data={"visit_date": TODAY, "rating": "7"})
    [visit] = rows(app, MuseumVisit)
    assert rui.post(f"/museums/1/visits/{visit.id}/delete").status_code == 404
    assert rui.post("/museums/1/review/delete").status_code == 302 and rows(app, MuseumReview)
    assert ana.post(f"/museums/1/visits/{visit.id}/delete").status_code == 302 and not rows(app, MuseumVisit)
    ana.post("/museums/1/review/delete")
    assert not rows(app, MuseumReview)


def test_wishlist_add_remove_and_no_double_toggle(app, world):
    ana = client_for(app, "ana")
    for _ in range(2):
        ana.post("/museums/1/wishlist", data={"action": "add"})
    assert len(rows(app, MuseumWishlist)) == 1
    for _ in range(2):
        ana.post("/museums/1/wishlist", data={"action": "remove"})
    assert not rows(app, MuseumWishlist)


def test_exhibition_visit_with_duration_and_archived_wishlist(app, world):
    ana = client_for(app, "ana")
    ana.post("/exhibitions/1/log", data={"visit_date": TODAY, "duration": "75", "rating": "9"})
    [visit] = rows(app, ExhibitionVisit)
    assert visit.duration_minutes == 75
    ana.post("/exhibitions/1/log", data={"duration": "30"})                 # duration needs a date
    assert rows(app, ExhibitionVisit)[0].duration_minutes == 75
    ana.post("/exhibitions/2/wishlist", data={"action": "add"})             # ended exhibition
    assert not rows(app, ExhibitionWishlist)
    ana.post("/exhibitions/1/wishlist", data={"action": "add"})
    assert len(rows(app, ExhibitionWishlist)) == 1


def test_pages_render_for_users_and_visitors(app, world):
    ana = client_for(app, "ana")
    ana.post("/museums/1/log", data={"visit_date": TODAY, "rating": "8", "review": "Lovely"})
    page = ana.get("/museums/1").get_data(as_text=True)
    assert "Your visits (1)" in page and "Lovely" in page and "Add to wishlist" in page
    assert 'name="duration"' in ana.get("/exhibitions/1").get_data(as_text=True)
    assert "Add to wishlist" not in ana.get("/exhibitions/2").get_data(as_text=True)
    assert "Log in" in app.test_client().get("/museums/1").get_data(as_text=True)


def test_logged_out_cannot_post(app, world):
    r = app.test_client().post("/museums/1/log", data={"rating": "5"})
    assert r.status_code in (302, 401) and not rows(app, MuseumReview)
