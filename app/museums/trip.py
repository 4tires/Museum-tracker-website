"""Trip planning: when should the user visit each museum, and with which ticket?

The traveller is always the logged-in user. Over the chosen date range every
museum gets one row of days, each with its opening hours and the user's price,
so long openings, late days and free days can be seen and compared. The plan
lives in the page address; nothing is stored. No Flask in here:

    parse_trip(args, today)                   address -> TripInput
    serialize_trip(trip)                      TripInput -> address
    build_trip(trip, user, museums, passes)   -> TripView (what the page shows)

Tickets
    Ruled out by who the user is (age on that day, student, residency): hidden.
    Ruled out by a choice (another day, a pass): listed, but not selectable.
    By default the cheapest combination covering the ticked exhibitions counts;
    month- or year-long tickets are never picked automatically.

Days
    A museum without a chosen day gets the cheapest one with everything ticked
    on: among equally good days, the first where the visit fits with the others.
    Museums of different cities are kept on different days where possible, even
    at a higher price, unless the user set the travel time between them.

Order
    The visits of a day happen in the order of the user's list, which they can
    rearrange, with the travel time between one museum and the next (5 minutes
    unless set; it belongs to the pair of museums, whichever comes first).
    When another order of a day is clearly better, it is suggested, not applied.

Breaks
    The user's own, any number up to a limit per day, each with a start, a length
    and a name. They stay where they are put; suggested visits go around them.

Times
    Every visit has an entry and an exit inside the opening hours (visit_time.py).
    Duration, in order of preference: what the user typed; otherwise the museum's
    recommendation or the median of recorded visits, summed over the ticked
    exhibitions, times a percentage. Those two settings can be set for the trip,
    a day or one museum; the narrowest one set wins.

Passes
    The user is assumed to hold none. Each pass length is tried starting at every
    visit: hour passes run exactly that many hours from an entry, day passes whole
    calendar days. One pass can be tried on, which changes tiles and totals.

Holidays
    Opening hours, closures and tickets for holidays follow the museum's
    country (see holidays.py).
"""

import copy
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import combinations, permutations
from typing import Optional

from ..countries import lives_in
from ..municipalities import place_key
from .exhibitions import exhibition_sort_key, set_title
from .inputs import whole
from .holidays import public_holiday_name
from .hours import DayOpening, opening_on, rule_text
from .passes import _duration_key
from .periods import age_on, in_period, matches_week_of_month, period_of, period_text
from .tickets import (
    _audience_key, _duration_text, _is_rule, _money, _policy_label,
    _ticket_policy, _time_window, _validity_key, audience_text,
)
from .visitor_info import duration_text
from .visit_time import (
    BREAK_AT, BREAK_MINUTES, MAX_BREAK_MINUTES, MAX_BREAKS, MIN_BREAK_MINUTES,
    MAX_MINUTES, MAX_PERCENT, MAX_TRAVEL_MINUTES, MIN_MINUTES, MIN_PERCENT, MODES,
    TRAVEL_MINUTES, LONG_WALK_MINUTES, WALK_MAX_KM,
    Estimate, clock, distance_km, estimate, fit, periods_of, suggest, visit_minutes,
)

MAX_MUSEUMS = 12
MAX_DAYS = 14
# Up to this many visits a day, every order is tried; beyond it, only trades of two.
MAX_PERMUTED = 5

# The part of the day the little opening-hours bars cover.
BAR_FROM, BAR_TO = 8 * 60, 24 * 60

# As an entry time: "only tickets that have no entry times".
ANYTIME = -1


# --- What the user filled in -------------------------------------------------

@dataclass(order=True)
class Break:
    start: int                  # minutes after midnight
    minutes: int
    name: str = ""

    @property
    def end(self) -> int:
        return self.start + self.minutes

    @property
    def start_text(self) -> str:
        return clock(self.start)

    @property
    def end_text(self) -> str:
        return clock(self.end)

@dataclass
class TripInput:
    start: date
    end: date
    museum_ids: list[int] = field(default_factory=list)
    # Museum id -> the exhibitions left ticked. A museum is only here once its
    # boxes have been submitted; until then every exhibition is ticked.
    chosen: dict[int, list[int]] = field(default_factory=dict)
    days: dict[int, date] = field(default_factory=dict)    # visit day the user picked; absent = best
    picks: dict[int, int] = field(default_factory=dict)    # ticket the user picked; absent = cheapest
    message: str = ""                                      # about the dates
    # Visit length: for the whole trip, then per day and per museum overrides.
    mode: str = "rec"                                      # "rec" or "med" (visit_time.MODES)
    percent: int = 100
    day_modes: dict[date, str] = field(default_factory=dict)
    day_percents: dict[date, int] = field(default_factory=dict)
    modes: dict[int, str] = field(default_factory=dict)
    percents: dict[int, int] = field(default_factory=dict)
    durations: dict[int, int] = field(default_factory=dict)     # minutes the user typed
    entries: dict[int, int] = field(default_factory=dict)       # entry the user set, minutes after midnight
    # Travel minutes between two museums, keyed by travel_pair(); default ones left out.
    travels: dict[tuple[int, int], int] = field(default_factory=dict)
    # Walking times looked up for museums close to each other (museums/walking.py).
    # Not part of what the user filled in: never in the address, and any time in
    # `travels` wins over them.
    walking: dict[tuple[int, int], int] = field(default_factory=dict)
    breaks: dict[date, list[Break]] = field(default_factory=dict)   # each day's, by start
    # The pass being tried on: (pass id, validity value, validity unit).
    try_pass: Optional[tuple[int, int, str]] = None
    try_start: Optional[datetime] = None                        # absent = the best start

    @property
    def dates(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range((self.end - self.start).days + 1)]


@dataclass
class Traveller:
    """The user, as far as ticket conditions care."""
    born: date
    student: bool
    country: str          # two-letter code
    municipality: str


def _date(raw) -> Optional[date]:
    try:
        value = date.fromisoformat((raw or "").strip())
    except ValueError:
        return None
    return value if 1900 <= value.year <= 2200 else None


def _percent(raw) -> Optional[int]:
    value = whole(raw)
    if value is None:
        return None
    return min(max(value, MIN_PERCENT), MAX_PERCENT)


def _time_of_day(raw) -> Optional[int]:
    try:
        value = time.fromisoformat((raw or "").strip())
    except ValueError:
        return None
    return value.hour * 60 + value.minute


def travel_pair(a: int, b: int) -> tuple[int, int]:
    return (min(a, b), max(a, b))


def _travel(trip: TripInput, a: int, b: int) -> int:
    pair = travel_pair(a, b)
    return trip.travels.get(pair, trip.walking.get(pair, TRAVEL_MINUTES))


def parse_trip(args, today: date) -> TripInput:
    """Read the plan from the query string (a werkzeug MultiDict). Bad values are ignored."""
    start = _date(args.get("from")) or today
    end = _date(args.get("to"))
    message = ""
    if end is None:
        end = start
    elif end < start:
        end = start
    elif (end - start).days >= MAX_DAYS:
        end = start + timedelta(days=MAX_DAYS - 1)
        message = f"A trip can be up to {MAX_DAYS} days, so the last day was moved."
    trip = TripInput(start, end, message=message)

    for raw in args.getlist("m"):
        if whole(raw) is not None and whole(raw) not in trip.museum_ids:
            trip.museum_ids.append(whole(raw))
    del trip.museum_ids[MAX_MUSEUMS:]

    for mid in trip.museum_ids:
        if args.get(f"exs_{mid}") == "1":
            trip.chosen[mid] = [whole(x) for x in args.getlist(f"ex_{mid}") if whole(x) is not None]
        day = _date(args.get(f"day_{mid}"))
        if day and start <= day <= end:
            trip.days[mid] = day
        pick = whole(args.get(f"pick_{mid}"))
        if pick is not None:
            trip.picks[mid] = pick
        if args.get(f"mode_{mid}") in MODES:
            trip.modes[mid] = args[f"mode_{mid}"]
        percent = _percent(args.get(f"pct_{mid}"))
        if percent:
            trip.percents[mid] = percent
        duration = whole(args.get(f"dur_{mid}"))
        if duration:
            trip.durations[mid] = min(max(duration, MIN_MINUTES), MAX_MINUTES)
        entry = _time_of_day(args.get(f"in_{mid}"))
        if entry is not None:
            trip.entries[mid] = entry

    for key in args:
        found = re.fullmatch(r"travel_(\d+)_(\d+)", key)
        minutes = whole(args.get(key))
        if found and minutes is not None:
            a, b = int(found[1]), int(found[2])
            # Any value sent is the user's, 5 included: the page leaves out the
            # times it filled in itself (data-auto-travel, see trip.js).
            if a in trip.museum_ids and b in trip.museum_ids:
                trip.travels[travel_pair(a, b)] = min(minutes, MAX_TRAVEL_MINUTES)

    if args.get("mode") in MODES:
        trip.mode = args["mode"]
    trip.percent = _percent(args.get("pct")) or 100
    for d in trip.dates:
        if args.get(f"dmode_{d.isoformat()}") in MODES:
            trip.day_modes[d] = args[f"dmode_{d.isoformat()}"]
        percent = _percent(args.get(f"dpct_{d.isoformat()}"))
        if percent:
            trip.day_percents[d] = percent

    # One break is the n-th value of each of the three fields of its day.
    for d in trip.dates:
        starts = args.getlist(f"bat_{d.isoformat()}")[:MAX_BREAKS]
        lengths = args.getlist(f"blen_{d.isoformat()}")
        names = args.getlist(f"bname_{d.isoformat()}")
        found_breaks = []
        for i, raw in enumerate(starts):
            start_at = _time_of_day(raw)
            length = lengths[i] if i < len(lengths) else ""
            minutes = whole(length)
            if minutes is None:
                minutes = BREAK_MINUTES
            found_breaks.append(Break(
                BREAK_AT if start_at is None else start_at,
                min(max(minutes, MIN_BREAK_MINUTES), MAX_BREAK_MINUTES),
                (names[i] if i < len(names) else "").strip()[:40],
            ))
        if found_breaks:
            trip.breaks[d] = sorted(found_breaks)

    parts = (args.get("try") or "").split(":")
    if len(parts) == 3 and whole(parts[0]) is not None and whole(parts[1]) is not None:
        trip.try_pass = (whole(parts[0]), whole(parts[1]), parts[2])
        try:
            # Naive on purpose: opening hours and windows are local clock times,
            # and comparing an aware with a naive datetime raises TypeError.
            trip.try_start = datetime.fromisoformat((args.get("trystart") or "").strip()).replace(tzinfo=None)
        except ValueError:
            pass
        if trip.try_start and not (1900 <= trip.try_start.year <= 2200):
            trip.try_start = None
    return trip


def serialize_trip(trip: TripInput) -> dict[str, list[str]]:
    """The plan as query parameters, empty ones left out (for url_for)."""
    params: dict[str, list[str]] = {"from": [trip.start.isoformat()], "to": [trip.end.isoformat()]}
    if trip.museum_ids:
        params["m"] = [str(i) for i in trip.museum_ids]
    for mid in trip.museum_ids:
        if mid in trip.chosen:
            params[f"exs_{mid}"] = ["1"]
            if trip.chosen[mid]:
                params[f"ex_{mid}"] = [str(e) for e in trip.chosen[mid]]
        if mid in trip.days:
            params[f"day_{mid}"] = [trip.days[mid].isoformat()]
        if mid in trip.picks:
            params[f"pick_{mid}"] = [str(trip.picks[mid])]
        if mid in trip.modes:
            params[f"mode_{mid}"] = [trip.modes[mid]]
        if mid in trip.percents:
            params[f"pct_{mid}"] = [str(trip.percents[mid])]
        if mid in trip.durations:
            params[f"dur_{mid}"] = [str(trip.durations[mid])]
        if mid in trip.entries:
            params[f"in_{mid}"] = [clock(trip.entries[mid])]
    for (a, b), minutes in trip.travels.items():
        params[f"travel_{a}_{b}"] = [str(minutes)]
    if trip.mode != "rec":
        params["mode"] = [trip.mode]
    if trip.percent != 100:
        params["pct"] = [str(trip.percent)]
    for d, mode in trip.day_modes.items():
        params[f"dmode_{d.isoformat()}"] = [mode]
    for d, percent in trip.day_percents.items():
        params[f"dpct_{d.isoformat()}"] = [str(percent)]
    for d, breaks in trip.breaks.items():
        params[f"bat_{d.isoformat()}"] = [b.start_text for b in breaks]
        params[f"blen_{d.isoformat()}"] = [str(b.minutes) for b in breaks]
        params[f"bname_{d.isoformat()}"] = [b.name for b in breaks]
    if trip.try_pass:
        params["try"] = [":".join(str(x) for x in trip.try_pass)]
        if trip.try_start:
            params["trystart"] = [trip.try_start.isoformat(timespec="minutes")]
    return params


def apply_action(trip: TripInput, action: str) -> bool:
    """Apply "add:<id>", "remove:<id>", "up:<id>:<other>", "down:<id>:<other>",
    "move:<id>:<date>:<first|last>" (to another day, as its first or last visit),
    "break:<date>", "unbreak:<date>:<position>", "order:<date>:<id,id,...>"
    (those museums, in this order, in the places they hold in the list) or "update". Up and down trade places with `other`, the neighbour on the same
    day, which need not be next to it in the list.
    Returns True when `action` was one of them."""
    if action == "update":
        return True
    verb, _, raw = action.partition(":")
    if verb == "order":
        ids = [whole(x) for x in raw.partition(":")[2].split(",") if whole(x) is not None]
        if len(set(ids)) != len(ids) or not set(ids) <= set(trip.museum_ids):
            return False
        trip.museum_ids = _reordered(trip.museum_ids, ids)
        return True
    if verb == "move":
        raw_id, _, rest = raw.partition(":")
        raw_day, _, where = rest.partition(":")
        d = _date(raw_day)
        if (whole(raw_id) is None or whole(raw_id) not in trip.museum_ids
                or d is None or not trip.start <= d <= trip.end or where not in ("first", "last")):
            return False
        mid = whole(raw_id)
        # A day shows its museums in list order, so the ends of the list are
        # also the ends of the day.
        trip.museum_ids.remove(mid)
        trip.museum_ids.insert(0 if where == "first" else len(trip.museum_ids), mid)
        trip.days[mid] = d
        # The arrival and the ticket were for the old day.
        trip.entries.pop(mid, None)
        trip.picks.pop(mid, None)
        return True
    if verb in ("break", "unbreak"):
        raw, _, position = raw.partition(":")
        d = _date(raw)
        if d is None or not trip.start <= d <= trip.end:
            return False
        breaks = trip.breaks.get(d, [])
        if verb == "break" and len(breaks) < MAX_BREAKS:
            # Lunch first; further ones start an hour after the last one ends.
            start_at = min(breaks[-1].end + 60, 23 * 60) if breaks else BREAK_AT
            breaks = sorted(breaks + [Break(start_at, BREAK_MINUTES, "Break" if breaks else "Lunch")])
        elif verb == "unbreak" and whole(position) is not None and whole(position) < len(breaks):
            del breaks[int(position)]
        if breaks:
            trip.breaks[d] = breaks
        else:
            trip.breaks.pop(d, None)
        return True
    raw, _, raw_other = raw.partition(":")
    if verb not in ("add", "remove", "up", "down") or whole(raw) is None:
        return False
    mid = whole(raw)
    if verb == "add":
        if mid not in trip.museum_ids and len(trip.museum_ids) < MAX_MUSEUMS:
            trip.museum_ids.append(mid)
    elif verb in ("up", "down") and mid in trip.museum_ids:
        other = whole(raw_other)
        if other in trip.museum_ids:
            here, there = trip.museum_ids.index(mid), trip.museum_ids.index(other)
            trip.museum_ids[here], trip.museum_ids[there] = other, mid
    elif verb == "remove" and mid in trip.museum_ids:
        trip.museum_ids.remove(mid)
        trip.travels = {pair: m for pair, m in trip.travels.items() if mid not in pair}
        for per_museum in (trip.chosen, trip.days, trip.picks, trip.modes,
                           trip.percents, trip.durations, trip.entries):
            per_museum.pop(mid, None)
    return True


def _reordered(museum_ids: list[int], ids: list[int]) -> list[int]:
    """The list with `ids` in the given order, in the places they held between them."""
    queue = iter(ids)
    return [next(queue) if i in ids else i for i in museum_ids]


# --- What the page receives ------------------------------------------------------

@dataclass
class DayCell:
    date: date
    hours: str                  # "10:00–18:00", "Closed", "Hours unknown"
    bars: list                  # (left %, width %) of each opening period
    price: str                  # the cheapest way in that day, "" when closed
    price_value: Optional[Decimal]
    hint: str                   # "until 14:00", "partly closed", ...
    closed: bool
    missing: int                # ticked exhibitions that aren't on that day
    holiday: str = ""           # the public holiday's name
    selected: bool = False
    cheapest: bool = False
    longest: bool = False
    in_pass: bool = False       # inside the window of the pass being tried


@dataclass
class HoursLine:
    where: str                  # "" for the whole museum, else the spaces
    text: str
    last_entry: str
    notes: str


@dataclass
class TicketOption:
    ticket_id: int
    label: str
    price: str
    details: list[str]          # covers, audience, season, when, validity, booking
    notes: str
    reason: str = ""            # what to change to use it ("" = usable)
    selected: bool = False


@dataclass
class Plan:
    uses: list                  # the Ticket rows that count
    cost: Decimal
    currency: str

    @property
    def cost_text(self) -> str:
        return _money(self.cost, self.currency)


@dataclass
class MuseumResult:
    museum: object
    choose: bool                                  # the museum sells separate tickets: let them choose
    exhibitions: list[tuple[object, bool]]        # (exhibition, ticked)
    days: list[DayCell] = field(default_factory=list)
    day: Optional[date] = None                    # the visit day in use
    day_picked: bool = False                      # by the user, not automatically
    hours: list[HoursLine] = field(default_factory=list)
    options: list[TicketOption] = field(default_factory=list)
    # Tickets that need another day: (what to change, tickets), one line each on the page.
    other_groups: list[tuple[str, list[TicketOption]]] = field(default_factory=list)
    cheapest: Optional[Plan] = None
    cheapest_text: str = ""
    picked: bool = False
    plan: Optional[Plan] = None                   # what counts in the total
    notes: list[str] = field(default_factory=list)
    cheapest_ticket: Optional[int] = None         # set when the cheapest way in is one listed ticket
    current_text: str = ""                        # the ticket(s) that count
    pass_lines: list[tuple[str, str, str]] = field(default_factory=list)   # (pass, its price, tickets here)
    via_pass: str = ""                            # the tried pass, when it is what gets you in
    # The visit's times. entry is None when there is no visit to time (closed, nothing ticked).
    entry: Optional[int] = None
    exit: Optional[int] = None
    wanted_minutes: int = 0                       # what was asked, before opening hours cut it
    estimate: Optional[Estimate] = None
    mode: str = "rec"                             # the one in use
    percent: int = 100
    inherited_mode: str = "rec"                   # what the day or trip says
    inherited_percent: int = 100
    time_notes: list[str] = field(default_factory=list)
    # The visit before this one on the same day, and the travel time from there.
    previous: object = None                       # its Museum; None for the day's first
    travel: int = TRAVEL_MINUTES
    travel_key: str = ""                          # the form field holding the travel time
    travel_walking: bool = False                  # a looked-up walking time, not the user's or the default
    travel_auto: bool = True                      # not set by the user: looked up or the default
    free: int = 0                                 # spare minutes since the visit before
    # Working data for the later steps.
    current: list = field(default_factory=list)
    selected: set = field(default_factory=set)
    periods: list = field(default_factory=list)
    equal_days: list = field(default_factory=list)     # days as good as the best one, earliest first

    @property
    def entry_text(self) -> str:
        return "" if self.entry is None else clock(self.entry)

    @property
    def exit_text(self) -> str:
        return "" if self.exit is None else clock(self.exit)

    @property
    def minutes(self) -> int:
        return 0 if self.entry is None else self.exit - self.entry


@dataclass
class PassOption:
    pass_id: int
    key: str                    # "<pass id>:<value>:<unit>", for the "try" setting
    name: str
    length: str                 # "48 hours"
    pass_price: str
    when: str                   # the window it was worked out for
    total: str                  # pass plus the tickets still needed
    total_value: Decimal
    difference: Decimal         # total - no pass: negative saves money
    difference_text: str
    covered: list[str]          # visits inside the window
    accepted: int               # museums of the trip that take this pass at all
    outside: list[str]          # why the others aren't covered, and what would change that
    not_accepted: list[str]
    trying: bool = False


@dataclass
class Trial:
    """The pass being tried on."""
    name: str
    length: str
    price: str
    start: datetime
    when: str
    by_hour: bool               # the start has a time, not only a date


@dataclass
class OrderSuggestion:
    ids: list[int]              # the day's museums in the better order
    names: list[str]
    gains: str                  # "fewer problems, done 40 min earlier"


@dataclass
class TripDay:
    date: date
    museums: list[MuseumResult]     # in the order of the user's list
    mode: str                   # the day's own setting, "" = the trip's
    percent: Optional[int]
    breaks: list[Break] = field(default_factory=list)
    better: Optional[OrderSuggestion] = None


@dataclass
class TripView:
    museums: list[MuseumResult]
    total: str
    total_value: Decimal
    itinerary: list[TripDay]
    unpriced: list[str] = field(default_factory=list)
    pass_options: list[PassOption] = field(default_factory=list)
    trial: Optional[Trial] = None

    @property
    def best_pass(self) -> Optional[PassOption]:
        if self.pass_options and self.pass_options[0].difference < 0:
            return self.pass_options[0]
        return None


# --- Who and when a ticket is for ------------------------------------------------

def _fold(text) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def _eligible(c, tr: Traveller, d: date) -> bool:
    """Do a Ticket's / PassPrice's audience conditions fit the user on this date?"""
    if c.resident_municipality and place_key(c.resident_municipality) != place_key(tr.municipality):
        return False
    if c.resident_country and not lives_in(c.resident_country, tr.country):
        return False
    if c.is_student and not tr.student:
        return False
    age = age_on(tr.born, d)
    return (c.min_age is None or age >= c.min_age) and (c.max_age is None or age <= c.max_age)


def _valid_on(t, d: date, country: Optional[str]) -> bool:
    """Season and special-access rule; `country` is the museum's code (for holidays)."""
    if not in_period(t, d):
        return False
    if t.holidays and not public_holiday_name(country, d):
        return False
    if t.weekday is not None and d.weekday() != t.weekday:
        return False
    if not matches_week_of_month(t.week_of_month, d):
        return False
    if t.month is not None and (d.month != t.month or (t.day is not None and d.day != t.day)):
        return False
    return True


def _time_ok(t, at: Optional[int]) -> bool:
    """Can someone entering at `at` use this ticket? None = don't look at times."""
    if at is None:
        return True
    if at == ANYTIME:
        return not (t.start_time or t.end_time)
    return ((t.start_time is None or at >= _minutes(t.start_time))
            and (t.end_time is None or at <= _minutes(t.end_time)))


def _runs_on(exhibition, d: date) -> bool:
    return ((exhibition.start_date is None or exhibition.start_date <= d)
            and (exhibition.end_date is None or exhibition.end_date >= d))


def _short_date(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


# --- The cheapest way in ----------------------------------------------------------

def _candidates(museum, on_ids: set, tr: Traveller, held: Optional[int], d: date,
                at: Optional[int] = None) -> list:
    """(ticket, exhibition ids) the user could buy for date d, `held` being a pass id.

    A seasonal ticket beats a year-round one for the same audience and exhibitions.
    """
    country = museum.country
    groups: dict[tuple, list] = {}
    for t in museum.tickets:
        ids = frozenset(e.id for e in t.exhibitions if e.id in on_ids)
        if (not ids or _validity_key(t)[0] != "daily" or (t.pass_id and t.pass_id != held)
                or not _eligible(t, tr, d) or not _valid_on(t, d, country) or not _time_ok(t, at)):
            continue
        groups.setdefault((_audience_key(t), ids, bool(_is_rule(t)), t.label if _is_rule(t) else ""), []).append(t)

    result = []
    for (_, ids, _, _), tickets in groups.items():
        if any(t.month_from is not None for t in tickets):
            tickets = [t for t in tickets if t.month_from is not None]
        result.extend((t, ids) for t in tickets)
    return result


def _cheapest_cover(options: list, wanted: int):
    """Cheapest set of tickets that together cover every wanted exhibition.

    options: (ticket, bitmask of the wanted exhibitions it covers). A small
    0/1 knapsack over bitmasks: states[mask] = cheapest way found to cover
    exactly those exhibitions. Returns a list of tickets, or None.
    """
    states: dict[int, tuple] = {0: (Decimal(0), 0, [])}
    for t, mask in options:
        for have, (cost, count, used) in list(states.items()):
            new = have | mask
            if new == have:
                continue
            candidate = (cost + t.price, count + 1, used + [t])
            if new not in states or candidate[:2] < states[new][:2]:
                states[new] = candidate
    found = states.get(wanted)
    return found[2] if found else None


def _plan_of(tickets: list) -> Plan:
    return Plan(tickets, sum((t.price for t in tickets), Decimal(0)), tickets[0].currency)


def _cheapest_plan(museum, current: list, selected: set, tr: Traveller,
                   held: Optional[int], d: date, at: Optional[int] = None) -> Optional[Plan]:
    """Cheapest tickets for the ticked exhibitions that are on that day, or None."""
    on_ids = {e.id for e in current if _runs_on(e, d)}
    wanted_ids = [e.id for e in current if e.id in selected and e.id in on_ids]
    if not wanted_ids:
        return None
    bit = {eid: 1 << i for i, eid in enumerate(wanted_ids)}
    options = []
    for t, ids in _candidates(museum, on_ids, tr, held, d, at):
        mask = sum(bit[i] for i in ids if i in bit)
        if mask:
            options.append((t, mask))
    cover = _cheapest_cover(options, (1 << len(wanted_ids)) - 1)
    return _plan_of(cover) if cover else None


# --- Opening hours of what was ticked ---------------------------------------------

def _hours_on(museum, current: list, wanted: set, d: date) -> list[tuple[str, DayOpening]]:
    """(spaces, opening) for the wanted exhibitions: a space with its own hours
    uses those, the rest share the museum's ("" as the name)."""
    country = museum.country
    museum_rows = [h for h in museum.opening_hours if not h.exhibitions]
    own: dict[int, list] = {}
    for h in museum.opening_hours:
        for e in h.exhibitions:
            own.setdefault(e.id, []).append(h)

    groups: dict[tuple, tuple[list, list]] = {}      # row ids -> (rows, exhibitions)
    for e in current:
        if e.id in wanted:
            rows = own.get(e.id) or museum_rows
            groups.setdefault(tuple(h.id for h in rows), (rows, []))[1].append(e)

    result = []
    for rows, exhibitions in groups.values():
        name = ""
        if any(e.id in own for e in exhibitions):
            name = " + ".join(e.name for e in exhibitions)
        result.append((name, opening_on(rows, d, country)))
    result.sort(key=lambda pair: pair[0] != "")     # the museum's own first
    return result or [("", opening_on(museum_rows, d, country))]


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _bars(opening: DayOpening) -> list:
    if opening.state != "open":
        return []
    bars = []
    for h in opening.rows:
        left = max(_minutes(h.start_time), BAR_FROM)
        right = min(_minutes(h.end_time), BAR_TO)
        if right > left:
            bars.append((round((left - BAR_FROM) * 100 / (BAR_TO - BAR_FROM), 1),
                         round((right - left) * 100 / (BAR_TO - BAR_FROM), 1)))
    return bars


def _open_minutes(opening: DayOpening) -> int:
    if opening.state != "open":
        return 0
    return sum(_minutes(h.end_time) - _minutes(h.start_time) for h in opening.rows)


def _opening_of_day(museum, current: list, selected: set, d: date) -> tuple[list, DayOpening, bool]:
    """(hours per space, the opening that stands for the museum, is it all closed)."""
    wanted = {e.id for e in current if e.id in selected and _runs_on(e, d)}
    hours = _hours_on(museum, current, wanted, d)
    main = hours[0][1]
    closed = all(o.state == "closed" for _, o in hours)
    if not closed and main.state == "closed":
        main = next(o for _, o in hours if o.state != "closed")
    return hours, main, closed


def _price_text(plan: Optional[Plan], closed: bool) -> str:
    if plan:
        return "Free" if plan.cost == 0 else plan.cost_text
    return "" if closed else "—"


def _day_cell(museum, current: list, selected: set, tr: Traveller, d: date) -> DayCell:
    """One day tile. Its price is the best of that day, whatever time that takes."""
    wanted = {e.id for e in current if e.id in selected and _runs_on(e, d)}
    hours, main, closed = _opening_of_day(museum, current, selected, d)
    plan = None if closed else _cheapest_plan(museum, current, selected, tr, None, d)

    hint = []
    if not closed and any(o.state == "closed" for _, o in hours):
        hint.append("partly closed")
    if plan:
        hint.extend(dict.fromkeys(_time_window(t) for t in plan.uses if _time_window(t)))
    missing = len(selected) - len(wanted)
    if missing:
        hint.append("not everything on")

    return DayCell(
        date=d, hours="Closed" if closed else main.text, bars=[] if closed else _bars(main),
        price=_price_text(plan, closed), price_value=plan.cost if plan else None, hint=" · ".join(hint),
        closed=closed, missing=missing,
        holiday=public_holiday_name(museum.country, d),
    )


def _hours_lines(hours: list) -> list[HoursLine]:
    lines = []
    for where, opening in hours:
        entries = [h.last_entry for h in opening.rows if opening.state == "open" and h.last_entry]
        notes = [p for h in opening.rows for p in (h.label, h.notes) if p]
        lines.append(HoursLine(
            where=where, text=opening.text,
            last_entry=f"{max(entries):%H:%M}" if entries else "",
            notes="\n".join(dict.fromkeys(notes)),
        ))
    return lines


# --- The ticket list of one day -----------------------------------------------------

def _pass_price_text(museum_pass, tr: Traveller, d: date) -> str:
    fitting = [p for p in museum_pass.prices if _eligible(p, tr, d)]
    if not fitting:
        return ""
    cheapest = min(fitting, key=lambda p: p.price)
    return f"the pass costs from {_money(cheapest.price, cheapest.currency)}"


def _option(t, ids: set, current: list) -> TicketOption:
    details = [set_title(frozenset(ids), current)]
    audience = "" if t.pass_id else audience_text(t)
    if audience and audience not in (t.label, "Full price"):
        details.append(audience)
    season = period_text(*period_of(t))
    if season:
        details.append(season)
    if _is_rule(t):
        details.extend(p for p in (rule_text(t), _time_window(t)) if p)
    kind = _validity_key(t)
    if kind[0] == "period":
        details.append(f"valid {_duration_text(kind[1], kind[2])}")
    if _ticket_policy(t) != "anytime":
        details.append(_policy_label(_ticket_policy(t)))
    if t.price == 0:
        price = "Included" if t.pass_id else "Free"
    else:
        price = _money(t.price, t.currency)
    return TicketOption(t.id, t.label, price, details, t.notes or "")


def _reason(t, ids: set, current: list, tr: Traveller, d: date, dates: list, country: Optional[str],
            at: Optional[int]) -> str:
    """What the user would have to change to use this ticket on date d ("" = nothing)."""
    reasons = []
    if t.pass_id and t.museum_pass:
        price = _pass_price_text(t.museum_pass, tr, d)
        reasons.append(f"Needs {t.museum_pass.name}" + (f" ({price})" if price else ""))
    on_that_day = any(e.id in ids and _runs_on(e, d) for e in current)
    if not (on_that_day and _valid_on(t, d, country) and _eligible(t, tr, d)):
        other = [x for x in dates
                 if _valid_on(t, x, country) and _eligible(t, tr, x) and any(e.id in ids and _runs_on(e, x) for e in current)]
        if other:
            shown = ", ".join(_short_date(x) for x in other[:3])
            reasons.append(f"Choose {shown}" + (" …" if len(other) > 3 else ""))
        else:
            return "Public holidays only" if t.holidays else "Not during your dates"
    if not _time_ok(t, at):
        reasons.append(f"Arrive {_time_window(t)}")
    return " · ".join(reasons)


def _list_tickets(result: MuseumResult, tr: Traveller, dates: list, pick: Optional[int]):
    """Fill the two ticket lists for result.day. Returns the picked (ticket, ids) or None."""
    d, current = result.day, result.current
    country = result.museum.country
    current_ids = {e.id for e in current}
    picked = None
    with_pass: dict[str, tuple] = {}       # pass name -> (pass, "label price" texts)
    others: dict[str, list] = {}           # what to change -> tickets
    for t in sorted(result.museum.tickets, key=lambda t: (-t.price, t.label, t.month_from or 0)):
        ids = {e.id for e in t.exhibitions} & current_ids
        # Ruled out by who they are, on every day of the trip: not listed at all.
        if not ids or not any(_eligible(t, tr, x) for x in dates):
            continue
        option = _option(t, ids, current)
        option.reason = _reason(t, ids, current, tr, d, dates, country, result.entry)
        if (t.pass_id and t.museum_pass and _valid_on(t, d, country) and _eligible(t, tr, d)
                and any(e.id in ids and _runs_on(e, d) for e in current)):
            _, texts = with_pass.setdefault(t.museum_pass.name, (t.museum_pass, []))
            label = t.label.replace(t.museum_pass.name, "").strip(" -–") or "Entry"
            texts.append(f"{label} {option.price.lower() if t.price == 0 else option.price}")
            continue
        if option.reason == "Not during your dates":
            # Another season: say which one. The pass versions would only repeat the list.
            if not t.pass_id:
                season = period_text(*period_of(t))
                others.setdefault(f"Only {season}" if season else option.reason, []).append(option)
            continue
        if option.reason:
            others.setdefault(option.reason, []).append(option)
            continue
        result.options.append(option)
        if pick == t.id:
            option.selected = True
            picked = (t, ids)
    result.pass_lines = [(name, _pass_price_text(mp, tr, d), ", ".join(dict.fromkeys(texts)))
                         for name, (mp, texts) in sorted(with_pass.items())]
    # Things that can be changed from here (days) before things that can't.
    result.other_groups = sorted(others.items(), key=lambda g: (not g[0].startswith("Choose"), g[0]))
    return picked


# --- Putting it together ----------------------------------------------------------------

def _needs_choice(museum, current: list) -> bool:
    """Separate tickets exist for different exhibitions: the visitor has to decide."""
    if len(current) < 2:
        return False
    current_ids = {e.id for e in current}
    sets = {frozenset(e.id for e in t.exhibitions if e.id in current_ids)
            for t in museum.tickets if not _is_rule(t) and not t.pass_id}
    sets.discard(frozenset())
    return len(sets) > 1


def _draft(trip: TripInput, tr: Traveller, museum, medians: dict) -> MuseumResult:
    """First step: what is ticked, the day tiles and the best visit day."""
    dates = trip.dates
    current = sorted((e for e in museum.exhibitions if any(_runs_on(e, d) for d in dates)), key=exhibition_sort_key)
    current_ids = {e.id for e in current}
    choose = _needs_choice(museum, current)
    selected = set(current_ids)
    if choose and museum.id in trip.chosen:
        selected &= set(trip.chosen[museum.id])
    result = MuseumResult(museum, choose, [(e, e.id in selected) for e in current],
                          current=current, selected=selected)
    for d in dates:
        result.days.append(_day_cell(museum, current, selected, tr, d))

    # The best day: open, everything ticked on, then cheapest, then earliest.
    def rank(c):
        return c.closed, c.missing, c.price_value is None, c.price_value or 0

    best = min(result.days, key=lambda c: (rank(c), c.date))
    result.equal_days = [c.date for c in result.days if rank(c) == rank(best)]
    result.day_picked = museum.id in trip.days
    _set_day(result, trip, medians, trip.days.get(museum.id, best.date))
    return result


def _set_day(result: MuseumResult, trip: TripInput, medians: dict, d: date) -> None:
    """Everything about a visit that depends on its day."""
    museum, current, selected = result.museum, result.current, result.selected
    result.day = d
    for cell in result.days:
        cell.selected = cell.date == d
    result.estimate, result.wanted_minutes, result.periods = None, 0, []

    on_that_day = [e for e in current if e.id in selected and _runs_on(e, d)]
    hours, main, closed = _opening_of_day(museum, current, selected, d)
    result.hours = _hours_lines(hours)
    result.inherited_mode = trip.day_modes.get(result.day, trip.mode)
    result.inherited_percent = trip.day_percents.get(result.day, trip.percent)
    result.mode = trip.modes.get(museum.id, result.inherited_mode)
    result.percent = trip.percents.get(museum.id, result.inherited_percent)
    if on_that_day:
        result.estimate = estimate(on_that_day, medians)
        result.wanted_minutes = (trip.durations.get(museum.id)
                                 or visit_minutes(result.estimate, result.mode, result.percent))
    if on_that_day and not closed:
        result.periods = periods_of(main)


def _entry_window(result: MuseumResult, trip: TripInput, tr: Traveller) -> tuple:
    """(from, until) the entry has to be in for the picked or the cheaper ticket."""
    museum, d = result.museum, result.day
    pick = trip.picks.get(museum.id)
    tickets = [t for t in museum.tickets if t.id == pick and _valid_on(t, d, museum.country)]
    if not tickets:
        best = _cheapest_plan(museum, result.current, result.selected, tr, None, d)
        anytime = _cheapest_plan(museum, result.current, result.selected, tr, None, d, ANYTIME)
        if best and (anytime is None or best.cost < anytime.cost):
            tickets = best.uses
    lows = [_minutes(t.start_time) for t in tickets if t.start_time]
    highs = [_minutes(t.end_time) for t in tickets if t.end_time]
    return (max(lows, default=None), min(highs, default=None))


def _far_apart(trip: TripInput, a, b) -> bool:
    """Museums of different cities whose travel time the user hasn't set."""
    return ((a.country, _fold(a.city)) != (b.country, _fold(b.city))
            and travel_pair(a.id, b.id) not in trip.travels)


def _too_far_to_walk(trip: TripInput, a, b) -> Optional[float]:
    """Km between two museums of one city that are farther apart than a walk, when
    the user hasn't set the travel time (5 minutes would be wrong); else None."""
    km = distance_km(a, b)
    if km is None or km <= WALK_MAX_KM or travel_pair(a.id, b.id) in trip.travels:
        return None
    return km if (a.country, _fold(a.city)) == (b.country, _fold(b.city)) else None


def _place(result: MuseumResult, slot) -> None:
    result.entry, result.exit = slot.entry, slot.exit
    result.time_notes.extend(slot.notes)


def _is_visit(result: MuseumResult) -> bool:
    return result.estimate is not None and not next(c.closed for c in result.days if c.selected)


def _place_day(visits: list, trip: TripInput, tr: Traveller) -> bool:
    """Entry and exit for the visits of one day, in the order of the user's list.
    The user's own entries go first; the rest follow one another around them
    and the day's breaks. True when they all fit."""
    visits = sorted(visits, key=lambda r: trip.museum_ids.index(r.museum.id))
    breaks = trip.breaks.get(visits[0].day, [])

    # If waiting for a cheaper entry time pushes a later visit out, try without.
    for use_windows in (True, False):
        for r in visits:
            r.entry, r.exit, r.time_notes = None, None, []
        for r in visits:
            if r.museum.id in trip.entries:
                _place(r, fit(r.periods, trip.entries[r.museum.id], r.wanted_minutes))
        for i, r in enumerate(visits):
            if r.entry is not None:
                continue
            mid = r.museum.id
            busy = [(o.entry, o.exit, _travel(trip, mid, o.museum.id))
                    for o in visits if o.entry is not None]
            before = visits[i - 1] if i else None
            travel = _travel(trip, before.museum.id, mid) if before else 0
            # A break after the previous visit comes on top of the travel: the
            # way here starts when it ends.
            busy += [(b.start, b.end + (travel if before and b.end > before.exit else 0), 0)
                     for b in breaks]
            earliest = before.exit + travel if before else 0
            later = next((o for o in visits[i + 1:] if o.entry is not None), None)
            latest_leave = later.entry - _travel(trip, mid, later.museum.id) if later else None
            window = _entry_window(r, trip, tr) if use_windows else (None, None)
            slot = suggest(r.periods, r.wanted_minutes, busy, window, earliest, latest_leave)
            # No room for all of it: keep its place in the order and cut it short,
            # as long as the museum can still be entered by then.
            if slot.entry < earliest and any(earliest <= latest for _, _, latest in r.periods):
                slot = fit(r.periods, earliest, r.wanted_minutes)
            _place(r, slot)
        late = [(before, r) for before, r in zip(visits, visits[1:], strict=False)
                if r.entry < before.exit + _travel(trip, before.museum.id, r.museum.id)]
        # Arrivals after a break that leave no time to travel from the visit before.
        rushed = [(before, r, b) for before, r in zip(visits, visits[1:], strict=False) for b in breaks
                  if before.exit < b.end <= r.entry < b.end + _travel(trip, before.museum.id, r.museum.id)]
        overlaps = [(r, b) for r in visits for b in breaks if r.entry < b.end and r.exit > b.start]
        fits = (not late and not any(r.time_notes for r in visits if r.museum.id not in trip.entries)
                and not any(r.museum.id not in trip.entries for r, _ in overlaps)
                and not any(r.museum.id not in trip.entries for _, r, _ in rushed))
        if fits:
            break

    for before, r in late:
        r.time_notes.append(
            f"Doesn't fit after {before.museum.name} with {_travel(trip, before.museum.id, r.museum.id)} "
            "min of travel: change the order, the times or the day.")
    for before, r, b in rushed:
        if (before, r) not in late:            # already said
            r.time_notes.append(
                f"No time for the {_travel(trip, before.museum.id, r.museum.id)} min of travel "
                f"after {b.name or 'your break'} (ends {b.end_text}).")
    for r, b in overlaps:
        r.time_notes.append(f"Overlaps {b.name or 'your break'} ({b.start_text}–{b.end_text}).")
    return fits


def _schedule(trip: TripInput, tr: Traveller, results: list, medians: dict) -> None:
    """Second step: a day for the museums that have none chosen, then entry and
    exit for every visit."""
    by_day: dict[date, list] = {}
    for r in results:
        if r.day_picked and _is_visit(r):
            by_day.setdefault(r.day, []).append(r)

    # The museums with the fewest equally good days are placed first.
    for r in sorted((r for r in results if not r.day_picked), key=lambda r: len(r.equal_days)):
        def apart(d, r=r):
            return not any(_far_apart(trip, r.museum, o.museum) for o in by_day.get(d, []))

        candidates = [d for d in r.equal_days if apart(d)]
        pricier = []
        if not candidates:
            # Every best day is taken by another city: then a day that costs
            # more, and only after that a day shared between cities.
            best = next(c for c in r.days if c.date == r.equal_days[0])
            pricier = [c.date for c in sorted(r.days, key=lambda c: (c.price_value or 0, c.date))
                       if not c.closed and c.missing == best.missing and c.price_value is not None
                       and c.date not in r.equal_days and apart(c.date)]
            candidates = pricier + r.equal_days
        for d in candidates:
            _set_day(r, trip, medians, d)
            if not _is_visit(r) or _place_day(by_day.get(d, []) + [r], trip, tr):
                break
        else:                                  # no day has room: the first choice
            _set_day(r, trip, medians, candidates[0])
        if r.day in pricier:
            r.notes.append("Put on a day that isn't the cheapest, to keep cities apart.")
        if _is_visit(r):
            by_day.setdefault(r.day, []).append(r)

    for visits in by_day.values():
        _place_day(visits, trip, tr)


def _order_score(visits: list, trip: TripInput, tr: Traveller, ids: list[int]) -> tuple:
    """How good a day is with its museums in this order, lower being better:
    (problems, minutes cut from visits, ticket cost, when the day ends)."""
    trial = [copy.copy(r) for r in visits]
    _place_day(trial, replace(trip, museum_ids=_reordered(trip.museum_ids, ids)), tr)
    trial.sort(key=lambda r: ids.index(r.museum.id))
    problems = sum(len(r.time_notes) for r in trial)
    problems += sum(bool(_far_apart(trip, a.museum, b.museum) or _too_far_to_walk(trip, a.museum, b.museum))
                    for a, b in zip(trial, trial[1:], strict=False))
    lost = sum(max(0, r.wanted_minutes - (r.exit - r.entry)) for r in trial)
    cost, unpriced = Decimal(0), 0
    for r in trial:
        plan = _cheapest_plan(r.museum, r.current, r.selected, tr, None, r.day, r.entry)
        if plan:
            cost += plan.cost
        else:
            unpriced += 1
    return problems + unpriced, lost, cost, max(r.exit for r in trial)


def _better_order(visits: list, trip: TripInput, tr: Traveller) -> Optional[OrderSuggestion]:
    """`visits` are one day's timed visits in the user's order."""
    if len(visits) < 2:
        return None
    now = [r.museum.id for r in visits]
    scores = {tuple(now): _order_score(visits, trip, tr, now)}

    def score(ids):
        if tuple(ids) not in scores:
            scores[tuple(ids)] = _order_score(visits, trip, tr, list(ids))
        return scores[tuple(ids)]

    if len(now) <= MAX_PERMUTED:
        best = min(permutations(now), key=score)
    else:
        best = tuple(now)
        while True:
            trades = []
            for i, j in combinations(range(len(best)), 2):
                ids = list(best)
                ids[i], ids[j] = ids[j], ids[i]
                trades.append(tuple(ids))
            found = min(trades, key=score)
            if score(found) >= score(best):
                break
            best = found

    old, new = scores[tuple(now)], score(best)
    # Finishing a few minutes earlier is not worth a suggestion.
    if not (new[:3] < old[:3] or (new[:3] == old[:3] and old[3] - new[3] >= 15)):
        return None
    gains = []
    if new[0] < old[0]:
        gains.append("fewer problems")
    if new[1] < old[1]:
        gains.append(f"{duration_text(old[1] - new[1])} more in museums")
    if new[2] < old[2]:
        gains.append("cheaper tickets")
    if new[3] < old[3]:
        gains.append(f"done {duration_text(old[3] - new[3])} earlier")
    names = {r.museum.id: r.museum.name for r in visits}
    return OrderSuggestion(list(best), [names[i] for i in best], ", ".join(gains))


def _space_notes(result: MuseumResult) -> None:
    """Spaces with their own hours that the visit doesn't fit in."""
    hours = _opening_of_day(result.museum, result.current, result.selected, result.day)[0]
    for where, opening in hours:
        periods = periods_of(opening)
        if where and periods and not any(o <= result.entry <= latest and result.exit <= c
                                         for o, c, latest in periods):
            result.time_notes.append(f"{where} is open {opening.text}: check your times.")


def _finish(result: MuseumResult, trip: TripInput, tr: Traveller) -> None:
    """Third step: the tickets for the day and time the visit ended up at."""
    museum, current, selected = result.museum, result.current, result.selected
    chosen_cell = next(c for c in result.days if c.selected)
    open_days = [c for c in result.days if not c.closed]

    if not chosen_cell.closed:
        result.cheapest = _cheapest_plan(museum, current, selected, tr, None, result.day, result.entry)
        any_time = _cheapest_plan(museum, current, selected, tr, None, result.day)
        # The tile shows what this entry time costs.
        chosen_cell.price = _price_text(result.cheapest, False)
        chosen_cell.price_value = result.cheapest.cost if result.cheapest else None
        if any_time and (result.cheapest is None or any_time.cost < result.cheapest.cost):
            windows = ", ".join(dict.fromkeys(_time_window(t) for t in any_time.uses if _time_window(t)))
            price = "free" if any_time.cost == 0 else any_time.cost_text
            result.time_notes.append(f"Arrive {windows} and it's {price}.")
    if result.cheapest:
        result.cheapest_text = " + ".join(t.label for t in result.cheapest.uses)
    if result.entry is not None:
        _space_notes(result)

    picked = _list_tickets(result, tr, trip.dates, trip.picks.get(museum.id))
    if museum.id in trip.picks and picked is None:
        del trip.picks[museum.id]
        result.notes.append("The ticket you chose isn't valid at this day and time, so the cheapest is used.")

    if picked and not chosen_cell.closed:
        ticket, ids = picked
        result.picked = True
        result.plan = _plan_of([ticket])
        missing = [e.name for e in current if e.id in selected - ids]
        if missing:
            result.notes.append(f"This ticket doesn't include: {', '.join(missing)}.")
    else:
        result.plan = result.cheapest

    if (result.cheapest and len(result.cheapest.uses) == 1
            and any(o.ticket_id == result.cheapest.uses[0].id for o in result.options)):
        result.cheapest_ticket = result.cheapest.uses[0].id
    result.current_text = " + ".join(t.label for t in result.plan.uses) if result.plan else "none"

    not_on = [e.name for e in current if e.id in selected and not _runs_on(e, result.day)]
    if not_on:
        result.notes.append(f"Not on that day: {', '.join(not_on)}.")
    if chosen_cell.closed:
        result.notes.append("Closed on the chosen day." if open_days else "Closed on all your dates.")
    elif not current:
        result.notes.append("No exhibitions listed for these dates.")
    elif not selected:
        result.notes.append("Tick at least one exhibition.")
    elif result.plan is None:
        result.notes.append("No ticket you can buy covers everything ticked.")


def _mark_days(result: MuseumResult) -> None:
    """Mark the cheapest and longest days, but only when the days actually differ."""
    open_days = [c for c in result.days if not c.closed]
    priced = [c for c in open_days if c.price_value is not None and not c.missing]
    if len({c.price_value for c in priced}) > 1:
        low = min(c.price_value for c in priced)
        for c in priced:
            c.cheapest = c.price_value == low
    minutes = {c.date: _open_minutes(_opening_of_day(result.museum, result.current, result.selected, c.date)[1])
               for c in open_days}
    if len({m for m in minutes.values() if m}) > 1:
        most = max(minutes.values())
        for c in open_days:
            c.longest = minutes[c.date] == most


# --- Passes -------------------------------------------------------------------------

@dataclass
class Window:
    """When a pass bought for `start` is valid: from start up to (not including) end."""
    start: datetime
    end: Optional[datetime]      # None: months or years, longer than any trip
    by_hour: bool

    def covers(self, d: date, at: int) -> bool:
        moment = datetime.combine(d, time()) + timedelta(minutes=at)
        return self.start <= moment and (self.end is None or moment < self.end)

    def part_of(self, d: date) -> Optional[tuple[int, int]]:
        """The (first, last) entry minute of date d inside the window, or None."""
        midnight = datetime.combine(d, time())
        first = max(0, int((self.start - midnight).total_seconds() // 60))
        last = 24 * 60 - 1
        if self.end is not None:
            last = min(last, int((self.end - midnight).total_seconds() // 60) - 1)
        return (first, last) if first <= last else None

    @property
    def text(self) -> str:
        first = self.start.date()
        if self.end is None:
            return f"from {_short_date(first)}"
        if self.by_hour:
            return (f"{_short_date(first)} {self.start:%H:%M} to "
                    f"{_short_date(self.end.date())} {self.end:%H:%M}")
        last = self.end.date() - timedelta(days=1)
        return _short_date(first) if first == last else f"{_short_date(first)} – {_short_date(last)}"


def _window(value: int, unit: str, start: datetime) -> Window:
    if unit == "hours":
        return Window(start, start + timedelta(hours=value), True)
    start = datetime.combine(start.date(), time())
    return Window(start, start + timedelta(days=value) if unit == "days" else None, False)


def _pass_price(mp, key: tuple, tr: Traveller, d: date):
    fitting = [p for p in mp.prices if _duration_key(p) == key and _eligible(p, tr, d)]
    return min(fitting, key=lambda p: p.price) if fitting else None


def _takes_pass(result: MuseumResult, pass_id: int, tr: Traveller, d: date, at: Optional[int] = None) -> bool:
    """Does the pass get the user into something ticked, that day (and time)?"""
    on_ids = {e.id for e in result.current if e.id in result.selected and _runs_on(e, d)}
    return any(t.pass_id == pass_id and ids & on_ids for t, ids in
               _candidates(result.museum, {e.id for e in result.current}, tr, pass_id, d, at))


@dataclass
class Use:
    """One visit under a pass window."""
    result: MuseumResult
    covered: bool                  # the pass is accepted at the visit's day and time
    plan: Optional[Plan]           # what to buy or show, pass included when cheaper
    by_pass: bool                  # `plan` is the pass


def _apply_window(results: list, pass_id: int, window: Window, tr: Traveller) -> list[Use]:
    uses = []
    for r in results:
        use = Use(r, False, r.plan, False)
        if (r.entry is not None and window.covers(r.day, r.entry)
                and _takes_pass(r, pass_id, tr, r.day, r.entry)):
            use.covered = True
            with_pass = _cheapest_plan(r.museum, r.current, r.selected, tr, pass_id, r.day, r.entry)
            if with_pass and (r.plan is None or with_pass.cost < r.plan.cost):
                use.plan, use.by_pass = with_pass, True
        uses.append(use)
    return uses


def _total(price, uses: list) -> Decimal:
    return price.price + sum((u.plan.cost for u in uses if u.plan), Decimal(0))


def _best_start(results: list, mp, key: tuple, tr: Traveller):
    """(total, window, price, uses) for the start that costs least, among starts at
    a visit. None when no start gets the user in anywhere."""
    _, value, unit = key
    best = None
    for start in sorted({datetime.combine(r.day, time()) + timedelta(minutes=r.entry)
                         for r in results if r.entry is not None}):
        price = _pass_price(mp, key, tr, start.date())
        if price is None:
            continue
        window = _window(value, unit, start)
        uses = _apply_window(results, mp.id, window, tr)
        covered = sum(u.covered for u in uses)
        total = _total(price, uses)
        if covered and (best is None or (total, -covered) < (best[0], -sum(u.covered for u in best[3]))):
            best = (total, window, price, uses)
    return best


def _move_into(result: MuseumResult, results: list, pass_id: int, window: Window, tr: Traveller,
               trip: TripInput):
    """The best other day or time inside the window that would make this visit
    cheaper than it is now: (saving, date, entry), or None. The time has to be
    one the schedule would accept: travel, breaks and the user's order."""
    if result.plan is None or result.plan.cost == 0:
        return None
    best = None
    mid = result.museum.id
    place = trip.museum_ids.index(mid)
    missing_now = next(c.missing for c in result.days if c.selected)
    for cell in result.days:
        part = window.part_of(cell.date)
        if cell.closed or cell.missing > missing_now or part is None:
            continue
        others = sorted((o for o in results if o is not result and o.entry is not None and o.day == cell.date),
                        key=lambda o: trip.museum_ids.index(o.museum.id))
        before = next((o for o in reversed(others) if trip.museum_ids.index(o.museum.id) < place), None)
        after = next((o for o in others if trip.museum_ids.index(o.museum.id) > place), None)
        if any(o and _far_apart(trip, o.museum, result.museum) for o in (before, after)):
            continue
        way_in = _travel(trip, before.museum.id, mid) if before else 0
        way_out = _travel(trip, mid, after.museum.id) if after else 0
        breaks = trip.breaks.get(cell.date, [])
        busy = [(o.entry, o.exit, _travel(trip, mid, o.museum.id)) for o in others]
        busy += [(b.start, b.end + (way_in if before and b.end > before.exit else 0), 0) for b in breaks]
        earliest = before.exit + way_in if before else 0
        latest_leave = after.entry - way_out if after else None
        opening = _opening_of_day(result.museum, result.current, result.selected, cell.date)[1]
        slot = suggest(periods_of(opening), result.wanted_minutes, busy, part, earliest, latest_leave)
        clashes = (slot.entry < earliest or (latest_leave is not None and slot.exit > latest_leave)
                   or any(slot.entry < end + travel and slot.exit + travel > start
                          for start, end, travel in busy)
                   or (after and any(slot.exit < b.end <= after.entry < b.end + way_out for b in breaks)))
        entry = slot.entry
        if clashes or not window.covers(cell.date, entry) or not _takes_pass(result, pass_id, tr, cell.date, entry):
            continue
        plan = _cheapest_plan(result.museum, result.current, result.selected, tr, pass_id, cell.date, entry)
        if plan is None:
            continue
        saving = result.plan.cost - plan.cost
        if saving > 0 and (best is None or saving > best[0]):
            best = (saving, cell.date, entry)
    return best


def _pass_option(results: list, mp, key: tuple, found: tuple, tr: Traveller,
                 tickets_only: Decimal, trying: bool, trip: TripInput) -> PassOption:
    total, window, price, uses = found
    _, value, unit = key

    covered, outside, not_accepted, accepted = [], [], [], 0
    for use in uses:
        r = use.result
        name = r.museum.name
        takes = use.covered or any(_takes_pass(r, mp.id, tr, d) for d in trip.dates)
        if not takes:
            not_accepted.append(name)
            continue
        accepted += 1
        if use.covered:
            covered.append(name)
            continue
        if r.entry is None:
            outside.append(f"{name} has no visit on {_short_date(r.day)}.")
            continue
        when = f"{_short_date(r.day)} {clock(r.entry)}"
        if window.covers(r.day, r.entry):
            line = f"{name}: not accepted on {when}."
        else:
            line = f"{name} ({when}) is outside."
        move = _move_into(r, results, mp.id, window, tr, trip)
        if move:
            saving, d, entry = move
            line += f" On {_short_date(d)} at {clock(entry)} you'd save {_money(saving, price.currency)}."
        outside.append(line)

    difference = total - tickets_only
    return PassOption(
        pass_id=mp.id,
        key=f"{mp.id}:{value}:{unit}",
        name=mp.name,
        length=_duration_text(value, unit),
        pass_price=_money(price.price, price.currency),
        when=window.text,
        total=_money(total, price.currency),
        total_value=total,
        difference=difference,
        difference_text=(
            f"saves {_money(-difference, price.currency)}" if difference < 0
            else f"costs {_money(difference, price.currency)} more" if difference > 0
            else "same price"
        ),
        covered=covered,
        accepted=accepted,
        outside=outside,
        not_accepted=not_accepted,
        trying=trying,
    )


def _shade_days(results: list, pass_id: int, window: Window, tr: Traveller) -> None:
    """Mark the day tiles inside the window, and show the price with the pass."""
    for r in results:
        for cell in r.days:
            part = window.part_of(cell.date)
            if part is None:
                continue
            cell.in_pass = True
            if cell.closed:
                continue
            first, last = part
            opening = _opening_of_day(r.museum, r.current, r.selected, cell.date)[1]
            periods = periods_of(opening)
            # Can the user still enter during the part of the day the pass covers?
            if periods and not any(opens <= last and latest >= first for opens, _, latest in periods):
                continue
            if not _takes_pass(r, pass_id, tr, cell.date):
                continue
            plan = _cheapest_plan(r.museum, r.current, r.selected, tr, pass_id, cell.date)
            if plan and not cell.selected and (cell.price_value is None or plan.cost < cell.price_value):
                cell.price, cell.price_value = _price_text(plan, False), plan.cost
                note = "with pass"
                if periods and first > periods[0][0]:
                    note += f" from {clock(first)}"
                elif periods and last < periods[-1][2]:
                    note += f" until {clock(last)}"
                cell.hint = " · ".join(p for p in (note, cell.hint) if p)


# --- Putting it together ----------------------------------------------------------------

def build_trip(trip: TripInput, tr: Traveller, museums: list, passes: list,
               medians: Optional[dict] = None) -> TripView:
    """`museums` are the Museum objects for trip.museum_ids (in that order) with their
    tickets, ticket exhibitions, exhibitions and opening hours loaded; `passes` is every
    MuseumPass with its prices loaded; `medians` is exhibition id -> median minutes of
    the recorded visits.

    Picks that are no longer valid are removed from `trip`."""
    medians = medians or {}
    results = [_draft(trip, tr, museum, medians) for museum in museums]
    _schedule(trip, tr, results, medians)
    for result in results:
        _finish(result, trip, tr)
    last_of_day: dict[date, object] = {}
    for r in results:                          # in the user's order
        if r.entry is None:
            continue
        before = last_of_day.get(r.day)
        if before:
            r.previous = before.museum
            a, b = travel_pair(r.previous.id, r.museum.id)
            r.travel, r.travel_key = _travel(trip, a, b), f"travel_{a}_{b}"
            r.travel_auto = (a, b) not in trip.travels
            r.travel_walking = (a, b) in trip.walking and r.travel_auto
            on_break = sum(max(0, min(k.end, r.entry) - max(k.start, before.exit))
                           for k in trip.breaks.get(r.day, []))
            r.free = max(0, r.entry - before.exit - r.travel - on_break)
            km = _too_far_to_walk(trip, r.previous, r.museum)
            if _far_apart(trip, r.previous, r.museum):
                r.time_notes.append(f"{r.previous.name} is in {r.previous.city}, this is in "
                                    f"{r.museum.city}: set the real travel time.")
            elif km is not None:
                r.time_notes.append(f"{r.previous.name} is about {km:.0f} km from here, too far to walk "
                                    "in the 5 minutes assumed: set the real travel time.")
            elif r.travel_walking and r.travel >= LONG_WALK_MINUTES:
                r.time_notes.append(f"{r.travel} min on foot from {r.previous.name}: a long walk, "
                                    "set the time if you'll go by transport.")
        last_of_day[r.day] = r

    def totals_of(plans) -> dict[str, Decimal]:
        totals: dict[str, Decimal] = {}
        for plan in plans:
            if plan:
                totals[plan.currency] = totals.get(plan.currency, Decimal(0)) + plan.cost
        return totals

    totals = totals_of(r.plan for r in results)
    tickets_only = sum(totals.values(), Decimal(0))

    # Every pass that gets the user into one of these museums, so they can compare.
    candidates = {t.pass_id for m in museums for t in m.tickets if t.pass_id}
    options, trial, trial_uses = [], None, None
    if len(totals) <= 1:
        for mp in passes:
            if mp.id not in candidates:
                continue
            for key in sorted({_duration_key(p) for p in mp.prices}):
                _, value, unit = key
                found = _best_start(results, mp, key, tr)
                trying = trip.try_pass == (mp.id, value, unit)
                if trying and trip.try_start is None and found:
                    trip.try_start = found[1].start
                if trying and trip.try_start:
                    price = _pass_price(mp, key, tr, trip.try_start.date())
                    if price:
                        window = _window(value, unit, trip.try_start)
                        trial_uses = _apply_window(results, mp.id, window, tr)
                        found = (_total(price, trial_uses), window, price, trial_uses)
                        trial = (mp, Trial(mp.name, _duration_text(value, unit),
                                           _money(price.price, price.currency), window.start,
                                           window.text, window.by_hour), window, price)
                if found:
                    options.append(_pass_option(results, mp, key, found, tr, tickets_only,
                                                trial is not None and trying, trip))
        options.sort(key=lambda o: (o.total_value, _fold(o.name)))
    if trial is None:
        trip.try_pass = trip.try_start = None

    # Tiles and cards under the tried pass; the table above compares against no pass.
    if trial:
        mp, _, window, price = trial
        _shade_days(results, mp.id, window, tr)
        for use in trial_uses:
            if use.by_pass:
                use.result.plan = use.plan
                use.result.via_pass = mp.name
                use.result.current_text = " + ".join(t.label for t in use.plan.uses)
        totals = totals_of(r.plan for r in results)
        totals[price.currency] = totals.get(price.currency, Decimal(0)) + price.price
    for result in results:
        _mark_days(result)

    by_day: dict[date, list] = {}
    for r in results:
        by_day.setdefault(r.day, []).append(r)
    itinerary = []
    for d in trip.dates:
        visits = by_day.get(d, [])
        itinerary.append(TripDay(
            date=d,
            museums=visits,
            mode=trip.day_modes.get(d, ""),
            percent=trip.day_percents.get(d),
            breaks=trip.breaks.get(d, []),
            better=_better_order([r for r in visits if r.entry is not None], trip, tr),
        ))

    return TripView(
        museums=results,
        total=" + ".join(_money(v, c) for c, v in sorted(totals.items())) or "—",
        total_value=sum(totals.values(), Decimal(0)),
        itinerary=itinerary,
        unpriced=[r.museum.name for r in results if r.plan is None],
        pass_options=options,
        trial=trial[1] if trial else None,
    )
