"""Walking times: which pairs are asked, what is kept, and what the planner uses.

The routing service is replaced by a fake: nothing here touches the network.
"""

import importlib
from datetime import date

import pytest

from app import create_app
from app.extensions import db
from app.models import Museum, WalkingTime
from config import Config

walking = importlib.import_module("app.museums.walking")
trips = importlib.import_module("app.museums.trip")


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False
    OPENROUTESERVICE_API_KEY = "test-key"


@pytest.fixture(scope="module")
def app():
    return create_app(TestConfig)


@pytest.fixture
def museums(app):
    """1 and 2 are a few hundred metres apart in Lisbon, 3 is in Lisbon but 9 km
    away, 4 is in Porto, 5 has no coordinates."""
    with app.app_context():
        assert str(db.engine.url) == "sqlite://"
        db.create_all()
        spots = [(1, "Lisbon", 38.7139, -9.1394), (2, "Lisbon", 38.7110, -9.1330),
                 (3, "Lisbon", 38.6970, -9.2060), (4, "Porto", 41.1496, -8.6110), (5, "Lisbon", None, None)]
        for mid, city, lat, lon in spots:
            db.session.add(Museum(id=mid, name=f"M{mid}", city=city, country="PT", address="x",
                                  latitude=lat, longitude=lon))
        db.session.commit()
        walking._failed_at = None
        yield db.session.execute(db.select(Museum).order_by(Museum.id)).scalars().all()
        db.session.remove()
        db.drop_all()


class Fake:
    def __init__(self, seconds=600):
        self.calls, self.seconds = [], seconds

    def __call__(self, points, key):
        self.calls.append(points)
        return [[0 if i == j else self.seconds for j in range(len(points))] for i in range(len(points))]


def test_only_close_pairs_of_one_city_with_coordinates_are_asked(app, museums):
    with app.app_context():
        assert walking.near_pairs(museums, {}) == [(1, 2)]


def test_a_pair_is_asked_once_and_kept(app, museums):
    fake = Fake(seconds=601)
    with app.app_context():
        assert walking.walking_times(museums, {}, fetch=fake) == {(1, 2): 11}   # rounded up
        assert walking.walking_times(museums, {}, fetch=fake) == {(1, 2): 11}
        assert len(fake.calls) == 1 and len(fake.calls[0]) == 2     # only the museums of that pair
        assert db.session.execute(db.select(WalkingTime)).scalars().one().minutes == 11


def test_a_time_the_user_set_is_not_asked(app, museums):
    fake = Fake()
    with app.app_context():
        assert walking.walking_times(museums, {(1, 2): 30}, fetch=fake) == {}
        assert fake.calls == []


def test_without_a_key_nothing_is_asked(app, museums, caplog):
    fake = Fake()
    app.config["OPENROUTESERVICE_API_KEY"] = None
    walking._warned_no_key = False
    walking.log.disabled = False        # alembic's logging setup in test_slugs.py switches loggers off
    try:
        with app.app_context(), caplog.at_level("WARNING", logger=walking.log.name):
            assert walking.walking_times(museums, {}, fetch=fake) == {}
            assert walking.walking_times(museums, {}, fetch=fake) == {}
    finally:
        app.config["OPENROUTESERVICE_API_KEY"] = "test-key"
    assert fake.calls == []
    assert [r.getMessage() for r in caplog.records].count(caplog.records[0].getMessage()) == 1   # said once
    assert "OPENROUTESERVICE_API_KEY is empty" in caplog.text


def test_the_key_is_sent_without_spaces_or_quotes(app, museums):
    fake = Fake()
    seen = []
    app.config["OPENROUTESERVICE_API_KEY"] = ' "abc123" '
    try:
        with app.app_context():
            walking.walking_times(museums, {}, fetch=lambda points, key: seen.append(key) or fake(points, key))
    finally:
        app.config["OPENROUTESERVICE_API_KEY"] = "test-key"
    assert seen == ["abc123"]


def test_a_refused_request_says_what_the_service_said(monkeypatch):
    import io
    import urllib.error

    def refuse(request, timeout, context=None):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"error":"Access denied"}'))
    monkeypatch.setattr(walking.urllib.request, "urlopen", refuse)
    with pytest.raises(RuntimeError, match="HTTP 403.*Access denied"):
        walking.fetch_matrix([(38.7, -9.1), (38.71, -9.13)], "k")


def test_a_failed_lookup_keeps_the_default_and_pauses(app, museums):
    def broken(points, key):
        broken.calls += 1
        raise OSError("down")
    broken.calls = 0
    with app.app_context():
        assert walking.walking_times(museums, {}, fetch=broken) == {}
        assert walking.walking_times(museums, {}, fetch=broken) == {}      # paused: not asked again
        assert broken.calls == 1
        assert db.session.execute(db.select(WalkingTime)).first() is None
        walking._failed_at = None
        assert walking.walking_times(museums, {}, fetch=Fake(120)) == {(1, 2): 2}


def test_no_route_leaves_the_default(app, museums):
    with app.app_context():
        assert walking.walking_times(museums, {}, fetch=lambda p, k: [[0, None], [None, 0]]) == {}


def test_the_planner_uses_walking_time_unless_the_user_set_one(app):
    plan = trips.TripInput(date(2026, 12, 8), date(2026, 12, 8), walking={(1, 2): 14})
    assert trips._travel(plan, 2, 1) == 14
    plan.travels[(1, 2)] = 3
    assert trips._travel(plan, 1, 2) == 3
    assert trips._travel(trips.TripInput(date(2026, 12, 8), date(2026, 12, 8)), 1, 2) == 5
