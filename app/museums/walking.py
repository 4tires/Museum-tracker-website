"""Walking times between museums, from OpenRouteService.

The planner's default travel time between two museums is 5 minutes. For two
museums of the same city that are close enough to walk between, this module
replaces it with a real walking time, looked up when a plan needs it:

    walking_times(museums, user_set) -> {travel_pair: minutes}

Nothing is looked up for museums without coordinates (filled in by hand in the
admin), for museums in different cities, for pairs farther apart than
WALK_MAX_KM as the crow flies, or for pairs the user set a time for. Each pair
is asked once: the answer is kept in the walking_times table until a museum's
coordinates change. When the service can't be reached, or there is no
OPENROUTESERVICE_API_KEY, the pair keeps the default and the next plan asks
again (after a pause, so a service that is down isn't hammered).

A failure, or a missing key, is written to the log (the terminal running Flask).
`python check_walking.py` runs the whole chain once and says what stops it.
"""

import json
import logging
import math
import ssl
import time
import urllib.error
import urllib.request
from itertools import combinations

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import WalkingTime

from .visit_time import WALK_MAX_KM, distance_km

log = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = 300         # pause after a failed lookup
TIMEOUT_SECONDS = 10
MATRIX_URL = "https://api.heigit.org/openrouteservice/v2/matrix/foot-walking"
# urllib's default "Python-urllib/3.x" agent is refused by some services.
USER_AGENT = "museum-tracker/1.0 (walking times)"

_failed_at = None                 # time.monotonic() of the last failure
_warned_no_key = False


def ssl_context() -> ssl.SSLContext:
    """Verify the service's certificate against certifi's list of trusted authorities.

    Python on Windows otherwise uses the system store, which can lack a current
    root certificate ("certificate has expired"). Verification stays on."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def clean_key(raw) -> str:
    """The key as it should be sent: no spaces, no quotes copied from the .env line."""
    return (raw or "").strip().strip("\"'").strip()


def near_pairs(museums, user_set) -> list[tuple[int, int]]:
    """Pairs (smaller id, larger id) worth a walking time."""
    pairs = []
    for a, b in combinations([m for m in museums if m.latitude is not None and m.longitude is not None], 2):
        pair = (min(a.id, b.id), max(a.id, b.id))
        same_city = (a.country, a.city.strip().casefold()) == (b.country, b.city.strip().casefold())
        if same_city and pair not in user_set and distance_km(a, b) <= WALK_MAX_KM:
            pairs.append(pair)
    return pairs


def fetch_matrix(points, key):
    """Seconds of walking between every two (latitude, longitude) points, as
    rows of the matrix; None where there is no route."""
    body = json.dumps({
        "locations": [[lon, lat] for lat, lon in points],
        "metrics": ["duration"],
    }).encode()
    request = urllib.request.Request(MATRIX_URL, data=body, headers={
        "Authorization": key, "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=ssl_context()) as response:
            return json.load(response)["durations"]
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {error.code} from OpenRouteService: {detail}") from error


def walking_times(museums, user_set, fetch=fetch_matrix) -> dict[tuple[int, int], int]:
    """Minutes of walking for the pairs that have one, asking the service for
    those not kept yet. `fetch` is only replaced by tests."""
    global _failed_at, _warned_no_key
    wanted = near_pairs(museums, user_set)
    if not wanted:
        return {}
    ids = {i for pair in wanted for i in pair}
    kept = {
        (row.museum_a_id, row.museum_b_id): row.minutes
        for row in db.session.execute(
            db.select(WalkingTime).where(WalkingTime.museum_a_id.in_(ids), WalkingTime.museum_b_id.in_(ids))
        ).scalars()
    }
    missing = [pair for pair in wanted if pair not in kept]
    key = clean_key(current_app.config.get("OPENROUTESERVICE_API_KEY"))
    if missing and not key and not _warned_no_key:
        _warned_no_key = True
        log.warning("Walking times: OPENROUTESERVICE_API_KEY is empty, so %d pair(s) keep the "
                    "default travel time. Is .env next to config.py, and was Flask restarted "
                    "after editing it?", len(missing))
    cooling = _failed_at is not None and time.monotonic() - _failed_at < RETRY_AFTER_SECONDS
    if missing and key and not cooling:
        by_id = {m.id: m for m in museums}
        asked = sorted({i for pair in missing for i in pair})
        try:
            rows = fetch([(by_id[i].latitude, by_id[i].longitude) for i in asked], key)
        except Exception as error:                # network, key, quota, odd answer: keep the defaults
            _failed_at = time.monotonic()
            log.warning("Walking time lookup failed: %s", error)
        else:
            _failed_at = None
            for a, b in missing:
                seconds = rows[asked.index(a)][asked.index(b)]
                if seconds is not None:
                    kept[(a, b)] = max(1, math.ceil(seconds / 60))
                    db.session.add(WalkingTime(museum_a_id=a, museum_b_id=b, minutes=kept[(a, b)]))
            try:
                db.session.commit()
            except IntegrityError:                # another request kept the same pair first
                db.session.rollback()
    return {pair: kept[pair] for pair in wanted if pair in kept}
