"""Account editing, public reviews, open-now status and the museum list."""

from datetime import date, datetime, time, timezone
from types import SimpleNamespace

import pytest

from app import create_app
from app.extensions import db
from app.models import Museum, MuseumReview, User
from app.countries import lives_in
from app.municipalities import NOT_SHARED, OTHER, place_key
from app.museums import tracking
from app.museums.open_now import open_status
from app.museums.reviews import average_ratings, reviews_of
from config import Config


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"      # in memory: never the real database
    WTF_CSRF_ENABLED = False
    SECURITY_EMAIL_VALIDATOR_ARGS = {"check_deliverability": False}   # no DNS lookups in tests


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def data(app):
    with app.app_context():
        assert str(db.engine.url) == "sqlite://"   # drop_all below must not reach anything else
        db.create_all()
        db.session.add(Museum(id=1, name="Museu do Azulejo", name_en="Tile Museum",
                              city="Lisbon", country="PT", address="Street 1"))
        db.session.add(Museum(id=2, name="Soares dos Reis", city="Porto", country="PT", address="Street 2"))
        for i, (name, public) in enumerate((("ana", True), ("rui", True), ("eva", False)), start=1):
            db.session.add(User(id=i, username=name, first_name=name, last_name=name,
                                email=f"{name}@example.com", password="unused", birth_date=date(1990, 1, 1),
                                resident_country="PT", resident_municipality="Lisbon",
                                fs_uniquifier=name, is_public=public))
        db.session.flush()
        db.session.add_all([
            MuseumReview(user_id=1, museum_id=1, rating=8, review="Lovely tiles"),
            MuseumReview(user_id=2, museum_id=1, rating=6, review="A bit small"),
            MuseumReview(user_id=3, museum_id=1, rating=1, review="Secret opinion"),
        ])
        db.session.commit()
    yield
    with app.app_context():
        db.drop_all()


def client_for(app, name):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = name          # Flask-Security finds users by fs_uniquifier
        session["_fresh"] = True
    return client


# --- reviews

def test_only_public_reviews_are_shown_and_counted(app, data):
    with app.app_context():
        found = reviews_of(tracking.MUSEUM, 1, viewer_id=None)
        assert found.average == 7 and found.ratings == 2
        assert {user.username for _, user in found.others} == {"ana", "rui"}
        assert average_ratings(tracking.MUSEUM) == {1: (7, 2)}
    page = app.test_client().get("/museums/1").get_data(as_text=True)
    assert "Lovely tiles" in page and "Secret opinion" not in page


def test_your_own_review_is_not_repeated_under_other_peoples(app, data):
    with app.app_context():
        found = reviews_of(tracking.MUSEUM, 1, viewer_id=1)
        assert [user.username for _, user in found.others] == ["rui"]


# --- open now. A winter Wednesday, when Lisbon time is UTC.

def museum_with(*hours, country="PT"):
    rows = [SimpleNamespace(
        is_closed=False, is_special=False, weekday=2, week_of_month=None, month=None, day=None,
        holidays=False, movable_holiday=None, month_from=None, day_from=None, month_to=None, day_to=None,
        start_time=start, end_time=end, last_entry=last, exhibitions=[],
    ) for start, end, last in hours]
    return SimpleNamespace(country=country, longitude=None, opening_hours=rows)


@pytest.mark.parametrize("clock, headline, detail", [
    ((8, 30), "Closed now", "opens 10:00"),
    ((11, 0), "Open now", "closes 13:00"),
    ((13, 30), "Closed now", "opens 14:00"),
    ((15, 0), "Open now", "closes 18:00 (last entry 17:30)"),
    ((17, 45), "No more entries today", "closes 18:00"),
    ((19, 0), "Closed now", "closed at 18:00"),
])
def test_open_status_through_the_day(clock, headline, detail):
    museum = museum_with((time(10), time(13), None), (time(14), time(18), time(17, 30)))
    status = open_status(museum, datetime(2026, 12, 16, *clock, tzinfo=timezone.utc))
    assert (status.headline, status.detail) == (headline, detail)


def test_open_status_uses_the_museums_clock():
    museum = museum_with((time(10), time(18), None), country="ES")
    status = open_status(museum, datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc))   # 10:30 in Madrid
    assert status.headline == "Open now"


def test_no_status_without_hours_or_a_known_timezone():
    now = datetime(2026, 12, 16, 11, tzinfo=timezone.utc)
    assert open_status(museum_with(), now) is None
    assert open_status(museum_with((time(10), time(18), None), country="US"), now) is None


# --- the list

@pytest.mark.parametrize("path", ["/", "/museums"])
def test_the_list_is_the_homepage(app, data, path):
    page = app.test_client().get(path).get_data(as_text=True)
    assert "Museu do Azulejo" in page and "Soares dos Reis" in page


@pytest.mark.parametrize("query", ["q=tile", "q=AZULEJO+lisbon", "city=Lisbon"])
def test_the_list_can_be_searched_and_filtered(app, data, query):
    page = app.test_client().get(f"/museums?{query}").get_data(as_text=True)
    assert "Museu do Azulejo" in page and "Soares dos Reis" not in page


def test_best_rated_first_and_unrated_last(app, data):
    with app.app_context():
        db.session.add(MuseumReview(user_id=1, museum_id=2, rating=10))
        db.session.commit()
    page = app.test_client().get("/museums?sort=rating").get_data(as_text=True)
    assert page.index("Soares dos Reis") < page.index("Museu do Azulejo")


# --- account

FORM = dict(first_name="Ana", last_name="Silva", birth_date="1991-05-04", is_student="y",
            resident_country="PT", resident_municipality="Porto")


def test_a_user_can_edit_their_account(app, data):
    client = client_for(app, "ana")
    assert client.get("/me/edit").status_code == 200
    assert client.post("/me/edit", data=FORM).status_code == 302
    with app.app_context():
        ana = db.session.get(User, 1)
        assert (ana.last_name, ana.birth_date, ana.is_student, ana.resident_municipality) \
            == ("Silva", date(1991, 5, 4), True, "Porto")


def test_editing_needs_a_login_and_touches_only_the_listed_fields(app, data):
    assert app.test_client().post("/me/edit", data=FORM).status_code == 302
    client_for(app, "ana").post("/me/edit", data=FORM | {"email": "new@example.com", "username": "root"})
    with app.app_context():
        ana = db.session.get(User, 1)
        assert (ana.email, ana.username) == ("ana@example.com", "ana")


def test_another_municipality_can_be_typed(app, data):
    client = client_for(app, "ana")
    client.post("/me/edit", data=FORM | {"resident_municipality": OTHER, "municipality_other": " Leiria "})
    with app.app_context():
        assert db.session.get(User, 1).resident_municipality == "Leiria"


def test_a_typed_name_the_site_knows_is_stored_the_sites_way(app, data):
    client = client_for(app, "ana")
    client.post("/me/edit", data=FORM | {"resident_municipality": OTHER, "municipality_other": "lisboa"})
    with app.app_context():
        assert db.session.get(User, 1).resident_municipality == "Lisbon"


@pytest.mark.parametrize("change", [
    {"resident_municipality": ""},
    {"resident_municipality": OTHER, "municipality_other": "  "},
    {"resident_municipality": "Not in the list"},
    {"birth_date": "2999-01-01"},
    {"first_name": ""},
])
def test_bad_values_are_refused(app, data, change):
    assert client_for(app, "ana").post("/me/edit", data=FORM | change).status_code == 200
    with app.app_context():
        assert db.session.get(User, 1).last_name == "ana"


def test_lisboa_and_lisbon_are_one_place():
    assert place_key("Lisboa") == place_key(" LISBON ")
    assert place_key("Porto") == place_key("Oporto") != place_key("Lisbon")


def test_registering_with_the_dropdown(app, data):
    response = app.test_client().post("/register", data=dict(
        FORM, username="novo", email="novo@gmail.com", password="a long enough password 91",
        password_confirm="a long enough password 91"))
    assert response.status_code == 302
    with app.app_context():
        user = db.session.execute(db.select(User).where(User.username == "novo")).scalar_one()
        assert user.resident_municipality == "Porto"


def test_country_and_municipality_can_be_left_unshared(app, data):
    client = client_for(app, "ana")
    response = client.post("/me/edit", data=FORM | {"resident_country": "", "resident_municipality": NOT_SHARED})
    assert response.status_code == 302
    with app.app_context():
        ana = db.session.get(User, 1)
        assert (ana.resident_country, ana.resident_municipality) == ("", "")
    page = client.get("/me/edit").get_data(as_text=True)      # the choice is still selected
    assert page.count("I don&#39;t want to share that information") == 2
    assert f'<option selected value="{NOT_SHARED}">' in page and '<option selected value="">' in page


def test_registering_without_sharing_country_or_municipality(app, data):
    response = app.test_client().post("/register", data=dict(
        FORM, username="novo", email="novo@gmail.com", password="a long enough password 91",
        password_confirm="a long enough password 91", resident_country="", resident_municipality=NOT_SHARED))
    assert response.status_code == 302
    with app.app_context():
        user = db.session.execute(db.select(User).where(User.username == "novo")).scalar_one()
        assert (user.resident_country, user.resident_municipality) == ("", "")
    assert "I don&#39;t want to share that information" in app.test_client().get("/register").get_data(as_text=True)


def test_someone_who_shares_nothing_meets_no_resident_condition():
    assert not lives_in("PT", "") and not lives_in("EU", "")
    assert lives_in("EU", "PT")


def test_change_password_page(app, data):
    assert client_for(app, "ana").get("/change").status_code == 200


def test_register_form_refuses_bad_input_with_messages(app, data):
    good = dict(FORM, username="outro", email="outro@gmail.com", password="a long enough password 91",
                password_confirm="a long enough password 91")
    client = app.test_client()
    assert client.get("/register").status_code == 200
    taken = client.post("/register", data=dict(good, email="ana@example.com")).get_data(as_text=True)
    assert "already associated" in taken
    mismatch = client.post("/register", data=dict(good, password_confirm="something else entirely")).get_data(as_text=True)
    assert "do not match" in mismatch
    missing = client.post("/register", data={k: v for k, v in good.items() if k != "birth_date"})
    assert missing.status_code == 200
    with app.app_context():
        assert db.session.execute(db.select(User).where(User.username == "outro")).scalar_one_or_none() is None
