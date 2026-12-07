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
"""

import json
import logging
import math
import time
import urllib.request
from itertools import combinations

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import WalkingTime

log = logging.getLogger(__name__)

WALK_MAX_KM = 3.0                 # straight line; farther than that nobody walks
RETRY_AFTER_SECONDS = 300         # pause after a failed lookup
TIMEOUT_SECONDS = 5
MATRIX_URL = "https://api.openrouteservice.org/v2/matrix/foot-walking"

_failed_at = None                 # time.monotonic() of the last failure


def distance_km(a, b) -> float:
    """Straight-line distance between two museums (haversine)."""
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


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
    })
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)["durations"]


def walking_times(museums, user_set, fetch=fetch_matrix) -> dict[tuple[int, int], int]:
    """Minutes of walking for the pairs that have one, asking the service for
    those not kept yet. `fetch` is only replaced by tests."""
    global _failed_at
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
    key = current_app.config.get("OPENROUTESERVICE_API_KEY")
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
