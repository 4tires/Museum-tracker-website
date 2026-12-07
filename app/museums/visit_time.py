"""How long a visit takes and when it happens (used by the trip planner).

Times of day are minutes after midnight (600 = 10:00). No Flask in here.

    estimate(exhibitions, medians)             -> Estimate
    visit_minutes(estimate, mode, percent)     -> minutes
    periods_of(opening)                        -> [(opens, closes, last entry)]
    fit(periods, entry, minutes)               -> the user's own entry, kept legal
    suggest(periods, minutes, busy, window,
            earliest, latest_leave)             -> an entry for a visit without one
"""

import math
from dataclasses import dataclass, field
from typing import Optional

MODES = {"rec": "Recommended", "med": "Median"}
PERCENTS = (50, 75, 90, 100, 110, 125, 150, 175, 200)
MIN_PERCENT, MAX_PERCENT = 25, 300
MIN_MINUTES, MAX_MINUTES = 10, 12 * 60

NO_DATA_MINUTES = 60      # an exhibition with neither a recommendation nor recorded visits
TRAVEL_MINUTES = 5        # travel time between two museums, unless the user sets one
MAX_TRAVEL_MINUTES = 10 * 60
BREAK_AT = 13 * 60        # what a new break starts as: lunch, one hour
BREAK_MINUTES = 60
MIN_BREAK_MINUTES, MAX_BREAK_MINUTES = 5, 8 * 60
MAX_BREAKS = 5            # per day
WALK_MAX_KM = 3.0         # as the crow flies: farther apart than this, nobody walks, and 5 minutes is wrong
LONG_WALK_MINUTES = 30    # a looked-up walk this long gets a note
UNKNOWN_START = 10 * 60   # suggested entry when the opening hours are unknown
LAST_MINUTE = 23 * 60 + 59


def distance_km(a, b) -> Optional[float]:
    """Straight-line distance between two museums (haversine); None unless both have coordinates."""
    if None in (a.latitude, a.longitude, b.latitude, b.longitude):
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (a.latitude, a.longitude, b.latitude, b.longitude))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def clock(minutes: int) -> str:
    minutes = min(max(minutes, 0), LAST_MINUTE)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# --- Duration ---------------------------------------------------------------------

@dataclass
class Estimate:
    recommended: int             # sum over the exhibitions, median filling the gaps
    median: int                  # sum over the exhibitions, recommendation filling the gaps
    has_recommended: bool        # at least one exhibition has one
    has_median: bool
    guessed: list[str] = field(default_factory=list)    # exhibitions with neither


def estimate(exhibitions: list, medians: dict) -> Estimate:
    """`medians` is exhibition id -> median minutes recorded by users."""
    result = Estimate(0, 0, False, False)
    for e in exhibitions:
        official, median = e.typical_duration_minutes, medians.get(e.id)
        result.has_recommended = result.has_recommended or bool(official)
        result.has_median = result.has_median or bool(median)
        if not official and not median:
            result.guessed.append(e.name)
        result.recommended += official or median or NO_DATA_MINUTES
        result.median += median or official or NO_DATA_MINUTES
    return result


def visit_minutes(est: Estimate, mode: str, percent: int) -> int:
    base = est.median if mode == "med" else est.recommended
    return max(MIN_MINUTES, 5 * round(base * percent / 100 / 5))


# --- Entry and exit -----------------------------------------------------------------

def _minutes(t) -> int:
    return t.hour * 60 + t.minute


def periods_of(opening) -> list[tuple[int, int, int]]:
    """(opens, closes, last entry) of each opening period; [] when unknown or closed.
    Without a stated last entry, entering is possible until 5 minutes before closing."""
    if opening.state != "open":
        return []
    periods = []
    for h in opening.rows:
        start, end = _minutes(h.start_time), _minutes(h.end_time)
        if end <= start:             # past midnight
            end = LAST_MINUTE
        latest = _minutes(h.last_entry) if h.last_entry else end - 5
        periods.append((start, end, max(start, min(latest, end))))
    return sorted(periods)


@dataclass
class Slot:
    entry: int
    exit: int
    notes: list[str] = field(default_factory=list)    # why it differs from what was asked


def fit(periods: list, entry: int, minutes: int) -> Slot:
    """The entry the user asked for, moved only as far as the opening hours require."""
    if not periods:                                   # unknown hours: nothing to check
        return Slot(entry, min(entry + minutes, LAST_MINUTE))

    notes = []
    inside = [p for p in periods if p[0] <= entry <= p[2]]
    if inside:
        opens, closes, latest = inside[0]
    else:
        later = [p for p in periods if p[0] > entry]
        if later:
            opens, closes, latest = later[0]
            notes.append(f"Entry moved from {clock(entry)}: opens at {clock(opens)}.")
            entry = opens
        else:
            opens, closes, latest = periods[-1]
            notes.append(f"Entry moved from {clock(entry)}: last entry is {clock(latest)}.")
            entry = latest

    leave = entry + minutes
    if leave > closes:
        leave = closes
        notes.append(f"Closes at {clock(closes)}, so the visit is shortened.")
    return Slot(entry, leave, notes)


def suggest(periods: list, minutes: int, busy: list, window: tuple = (None, None),
            earliest: int = 0, latest_leave: int = None) -> Slot:
    """The earliest good entry. `busy` is [(entry, exit, travel)] of the other visits
    that day, `travel` being the minutes between that museum and this one; `window`
    is the (from, until) a cheaper ticket asks the entry to be in. `earliest` and
    `latest_leave` keep the visit in its place in the user's order.

    First choice: inside the window and clear of the other visits. Then it gives up
    the window, then the clearance. A visit that fits no period is shortened.
    """
    if not periods:
        periods = [(UNKNOWN_START, LAST_MINUTE, LAST_MINUTE)]
    low, high = window

    starts = set()
    for opens, _, latest in periods:
        for start in [opens, low, earliest] + [leave + travel for _, leave, travel in busy]:
            if start is not None and opens <= start <= latest:
                starts.add(start)

    def whole(start):
        return any(opens <= start <= latest and start + minutes <= closes
                   for opens, closes, latest in periods)

    def clear(start):
        if start < earliest or (latest_leave is not None and start + minutes > latest_leave):
            return False
        return all(start >= leave + travel or start + minutes + travel <= entry
                   for entry, leave, travel in busy)

    def in_window(start):
        return (low is None or start >= low) and (high is None or start <= high)

    for need_window, need_clear in ((True, True), (False, True), (True, False), (False, False)):
        for start in sorted(starts):
            if whole(start) and (not need_window or in_window(start)) and (not need_clear or clear(start)):
                return Slot(start, start + minutes)

    opens, closes, _ = max(periods, key=lambda p: p[1] - p[0])
    return Slot(opens, closes, [f"Open {clock(opens)}–{clock(closes)}, so the visit is shortened."])
