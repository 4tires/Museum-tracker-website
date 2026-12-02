"""Trip planning: which tickets does each traveller need for the museums they picked?

The whole plan lives in the page address (nothing is stored), so a plan can be
bookmarked or sent to someone. This module has no Flask in it:

    parse_trip(args)      address -> TripInput        (what the user filled in)
    serialize_trip(trip)  TripInput -> address        (for the add / remove buttons)
    build_trip(...)       TripInput + database rows -> TripView   (what the page shows)

How a museum is priced for one traveller
    1. Keep the tickets that apply to this traveller on this date (see _usable):
       age, student, residency, a pass they hold, the yearly period (summer /
       winter), and "special access" rules (free on the first Sunday ...).
       Month- or year-long tickets are left out: they are for repeat visitors.
    2. The traveller chose which exhibitions to see. A ticket covers some of
       them (its set in ticket_exhibition), so the cheapest way in can be one
       ticket for everything or several separate ones. _cheapest_cover() finds
       the cheapest combination.

Passes
    A pass the traveller already holds works like any other condition: tickets
    linked to it become available (free or discounted). For passes they could
    buy, build_trip() re-prices the whole trip with that pass and shows it when
    it is cheaper than buying tickets one by one.

What it does not know
    Public holidays and movable holidays have no dates in the database, so
    "free on public holidays" tickets and holiday closures are never applied.
    Opening hours are only used to warn about explicit closures on the chosen date.
"""

import calendar
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from .exhibitions import exhibition_sort_key, is_archived
from .hours import closure_when, rule_text
from .passes import _duration_key
from .tickets import (
    _audience_key, _duration_text, _is_rule, _money, _policy_label,
    _ticket_policy, _time_window, _validity_key,
)

MAX_TRAVELLERS = 8
MAX_MUSEUMS = 12


# --- What the user filled in -------------------------------------------------

@dataclass
class Traveller:
    age: Optional[int] = None
    student: bool = False
    country: str = ""         # a ticket's resident_country code, e.g. "PT"
    municipality: str = ""    # a ticket's resident_municipality
    passes: list[int] = field(default_factory=list)   # passes they already hold


@dataclass
class TripInput:
    museum_ids: list[int] = field(default_factory=list)
    day: Optional[date] = None
    travellers: list[Traveller] = field(default_factory=lambda: [Traveller()])
    # Museum id -> the exhibitions the user ticked. A museum is only here once the
    # user has submitted a choice for it; until then the default applies.
    chosen: dict[int, list[int]] = field(default_factory=dict)
    bad_date: bool = False


def _int(raw, low: int, high: int) -> Optional[int]:
    raw = (raw or "").strip()
    if not raw.lstrip("-").isdigit():
        return None
    value = int(raw)
    return value if low <= value <= high else None


def parse_trip(args) -> TripInput:
    """Read the plan from the query string (a werkzeug MultiDict). Bad values are ignored."""
    museum_ids: list[int] = []
    for raw in args.getlist("m"):
        if raw.isdigit() and int(raw) not in museum_ids:
            museum_ids.append(int(raw))
    museum_ids = museum_ids[:MAX_MUSEUMS]

    day, bad_date = None, False
    raw_day = (args.get("date") or "").strip()
    if raw_day:
        try:
            day = date.fromisoformat(raw_day)
        except ValueError:
            bad_date = True

    count = _int(args.get("travellers"), 1, MAX_TRAVELLERS) or 1
    travellers = []
    for i in range(count):
        travellers.append(Traveller(
            age=_int(args.get(f"age_{i}"), 0, 120),
            student=args.get(f"student_{i}") == "1",
            country=(args.get(f"country_{i}") or "").strip(),
            municipality=(args.get(f"muni_{i}") or "").strip(),
            passes=[int(p) for p in args.getlist(f"passes_{i}") if p.isdigit()],
        ))

    chosen = {}
    for mid in museum_ids:
        if args.get(f"exs_{mid}") == "1":
            chosen[mid] = [int(x) for x in args.getlist(f"ex_{mid}") if x.isdigit()]

    return TripInput(museum_ids, day, travellers, chosen, bad_date)


def serialize_trip(trip: TripInput) -> dict[str, list[str]]:
    """The plan as query parameters, empty ones left out (for url_for)."""
    params: dict[str, list[str]] = {}
    if trip.museum_ids:
        params["m"] = [str(i) for i in trip.museum_ids]
    if trip.day:
        params["date"] = [trip.day.isoformat()]
    params["travellers"] = [str(len(trip.travellers))]
    for i, t in enumerate(trip.travellers):
        if t.age is not None:
            params[f"age_{i}"] = [str(t.age)]
        if t.student:
            params[f"student_{i}"] = ["1"]
        if t.country:
            params[f"country_{i}"] = [t.country]
        if t.municipality:
            params[f"muni_{i}"] = [t.municipality]
        if t.passes:
            params[f"passes_{i}"] = [str(p) for p in t.passes]
    for mid in trip.museum_ids:
        if mid in trip.chosen:
            params[f"exs_{mid}"] = ["1"]
            if trip.chosen[mid]:
                params[f"ex_{mid}"] = [str(e) for e in trip.chosen[mid]]
    return params


def apply_action(trip: TripInput, action: str, add_museum: Optional[int] = None) -> bool:
    """Run an add / remove / update button. Returns True when `action` was one of them."""
    if action == "update":
        return True
    if action == "add":
        if add_museum and add_museum not in trip.museum_ids and len(trip.museum_ids) < MAX_MUSEUMS:
            trip.museum_ids.append(add_museum)
        return True
    if action.startswith("remove:"):
        mid = _int(action.partition(":")[2], 0, 10**9)
        if mid in trip.museum_ids:
            trip.museum_ids.remove(mid)
            trip.chosen.pop(mid, None)
        return True
    if action == "add_traveller":
        if len(trip.travellers) < MAX_TRAVELLERS:
            trip.travellers.append(Traveller())
        return True
    if action.startswith("remove_traveller:"):
        i = _int(action.partition(":")[2], 0, MAX_TRAVELLERS)
        if i is not None and i < len(trip.travellers) and len(trip.travellers) > 1:
            del trip.travellers[i]
        return True
    return False


# --- What the page receives ------------------------------------------------------

@dataclass
class TicketUse:
    label: str
    price: str
    covers: str          # the exhibitions this ticket gets them into
    badge: str = ""      # "⏱️ Timed" when booking matters
    pass_name: str = ""
    when: str = ""       # for special access: "First Sunday of the month · until 14:00"
    notes: str = ""


@dataclass
class MuseumPlan:
    uses: list[TicketUse]
    cost: Decimal
    currency: str
    cost_text: str


@dataclass
class PlanGroup:
    """Travellers who end up with exactly the same tickets."""
    who: str                       # "Traveller 1, 2"
    plan: Optional[MuseumPlan]     # None: no ticket fits them


@dataclass
class MuseumResult:
    museum: object
    choose: bool                                  # the museum sells separate tickets: let them choose
    exhibitions: list[tuple[object, bool]]        # (exhibition, ticked), only used when choose
    groups: list[PlanGroup]
    closed_note: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class PassOption:
    """One way of doing the trip with a pass, for the comparison table."""
    pass_id: int
    name: str
    length: str                 # "24 hours"
    total: str                  # the whole trip when everyone who can buys this pass
    total_value: Decimal        # the same, for sorting
    difference: Decimal         # total - tickets only: negative saves money
    difference_text: str        # "saves €12.00" / "costs €5.00 more" / "same price"
    buyers: str                 # "2 of 3 travellers"
    museums: int                # museums where the pass gets someone in
    museums_total: int          # museums in the plan


@dataclass
class TripView:
    travellers: list[str]
    museums: list[MuseumResult]
    traveller_totals: list[str]
    group_total: str
    pass_options: list[PassOption] = field(default_factory=list)
    tickets_only_value: Decimal = Decimal(0)   # the comparison's baseline
    hints: list[str] = field(default_factory=list)


# --- Who a ticket is for ---------------------------------------------------------

def _fold(text) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def _eligible(c, tr: Traveller) -> bool:
    """Do a Ticket's / PassPrice's audience conditions fit this traveller?

    A condition the traveller hasn't given an answer for (no age, no residency)
    cannot be met, so those tickets stay hidden until they fill it in.
    """
    if c.is_student and not tr.student:
        return False
    if c.resident_country and _fold(c.resident_country) != _fold(tr.country):
        return False
    if c.resident_municipality and _fold(c.resident_municipality) != _fold(tr.municipality):
        return False
    if c.min_age is not None or c.max_age is not None:
        if tr.age is None:
            return False
        if c.min_age is not None and tr.age < c.min_age:
            return False
        if c.max_age is not None and tr.age > c.max_age:
            return False
    return True


def _in_period(c, d: date) -> bool:
    """Is d inside the row's yearly period? (No period = always.)"""
    if c.month_from is None:
        return True
    return (c.month_from, c.day_from or 1) <= (d.month, d.day) <= (c.month_to, c.day_to or 31)


def _nth_weekday(d: date) -> tuple[int, bool]:
    """(which one of its weekday in the month, is it the last one)."""
    return (d.day - 1) // 7 + 1, d.day + 7 > calendar.monthrange(d.year, d.month)[1]


def _rule_matches(t, d: date) -> bool:
    """A special-access rule (free on Sundays, first Monday ...) on date d.

    Public-holiday rules can't be checked (the database has no holiday dates),
    so they never match.
    """
    if t.holidays:
        return False
    if t.weekday is not None and d.weekday() != t.weekday:
        return False
    if t.week_of_month is not None:
        nth, is_last = _nth_weekday(d)
        if not (t.week_of_month == nth or (t.week_of_month == -1 and is_last)):
            return False
    if t.month is not None and (d.month != t.month or (t.day is not None and d.day != t.day)):
        return False
    return True


def _usable(t, tr: Traveller, held: set, d: Optional[date]) -> bool:
    if _validity_key(t)[0] != "daily":
        return False                      # month / year tickets: not for a trip
    if t.pass_id and t.pass_id not in held:
        return False
    if not _eligible(t, tr):
        return False
    if _is_rule(t):
        if d is None or not _rule_matches(t, d):
            return False
    if d is not None and not _in_period(t, d):
        return False
    return True


# --- Pricing one museum for one traveller --------------------------------------------

def _candidates(museum, current_ids: set, tr: Traveller, held: set, d: Optional[date]):
    """(ticket, its current exhibition ids, seasonal flag) for what this traveller could buy.

    A seasonal ticket beats a year-round one for the same audience and
    exhibitions. With no date, a seasonal ticket's season is unknown, so the
    most expensive variant is kept (a safe estimate) and the plan says so.
    """
    groups: dict[tuple, list] = {}
    for t in museum.tickets:
        ids = frozenset(e.id for e in t.exhibitions if e.id in current_ids)
        if ids and _usable(t, tr, held, d):
            groups.setdefault((_audience_key(t), ids, bool(_is_rule(t)), t.label if _is_rule(t) else ""), []).append(t)

    result, seasonal_unknown = [], False
    for (_, ids, _, _), tickets in groups.items():
        if d is None:
            if len({t.price for t in tickets}) > 1:
                seasonal_unknown = True
            tickets = [max(tickets, key=lambda t: t.price)]
        elif any(t.month_from is not None for t in tickets):
            tickets = [t for t in tickets if t.month_from is not None]
        result.extend((t, ids) for t in tickets)
    return result, seasonal_unknown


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
            candidate = (cost + t.price, count + 1, used + [(t, mask)])
            if new not in states or candidate[:2] < states[new][:2]:
                states[new] = candidate
    found = states.get(wanted)
    return found[2] if found else None


def _plan_museum(museum, current: list, selected_ids: set, tr: Traveller, held: set, d: Optional[date]) -> tuple[Optional[MuseumPlan], bool]:
    selected = [e for e in current if e.id in selected_ids]
    if not selected:
        return None, False
    bit = {e.id: 1 << i for i, e in enumerate(selected)}
    wanted = (1 << len(selected)) - 1

    candidates, seasonal_unknown = _candidates(museum, {e.id for e in current}, tr, held, d)
    options = []
    for t, ids in candidates:
        mask = sum(bit[i] for i in ids if i in bit)
        if mask:
            options.append((t, mask))
    cover = _cheapest_cover(options, wanted)
    if cover is None:
        return None, seasonal_unknown

    uses, total = [], Decimal(0)
    currency = cover[0][0].currency if cover else "EUR"
    for t, mask in cover:
        names = [e.name for e in selected if bit[e.id] & mask]
        covers = "All exhibitions" if len(names) == len(current) and len(current) > 1 else " + ".join(names)
        policy = _ticket_policy(t)
        uses.append(TicketUse(
            label=t.label,
            price="Included in pass" if t.pass_id and t.price == 0 else ("Free" if t.price == 0 else _money(t.price, t.currency)),
            covers=covers,
            badge=_policy_label(policy) if policy != "anytime" else "",
            pass_name=t.museum_pass.name if t.pass_id and t.museum_pass else "",
            when=" · ".join(p for p in (rule_text(t) if _is_rule(t) else "", _time_window(t) if _is_rule(t) else "") if p),
            notes=t.notes or "",
        ))
        total += t.price
    return MuseumPlan(uses, total, currency, _money(total, currency)), seasonal_unknown


# --- Closed days ---------------------------------------------------------------------

def _closed_note(museum, d: Optional[date], selected_ids: set) -> str:
    """Warn when the museum (or a chosen space) is explicitly closed on date d.

    Same precedence as the museum page: a matching closed row wins. Holiday
    closures can't be checked, and "no row for that day" means unknown, not closed.
    """
    if d is None:
        return ""
    notes = []
    for h in museum.opening_hours:
        if not h.is_closed or h.holidays or getattr(h, "movable_holiday", None):
            continue
        if not _in_period(h, d):
            continue
        if h.month is not None:
            if (d.month, d.day) != (h.month, h.day):
                continue
        elif h.weekday is not None:
            if d.weekday() != h.weekday:
                continue
            if h.week_of_month is not None:
                nth, is_last = _nth_weekday(d)
                if not (h.week_of_month == nth or (h.week_of_month == -1 and is_last)):
                    continue
        elif h.month_from is None:
            continue
        linked = [e for e in h.exhibitions if e.id in selected_ids]
        if h.exhibitions and not linked:
            continue                       # another space's closure
        where = f"{' + '.join(e.name for e in linked)}: " if linked else ""
        notes.append(f"{where}closed on {d:%A %d %B %Y} ({closure_when(h)})")
    if not notes:
        return ""
    text = "; ".join(dict.fromkeys(notes))
    return text[0].upper() + text[1:]


# --- Putting it together ----------------------------------------------------------------

def _totals_text(totals: dict) -> str:
    return " + ".join(_money(v, c) for c, v in sorted(totals.items())) or "—"


def _add(totals: dict, currency: str, amount: Decimal) -> None:
    totals[currency] = totals.get(currency, Decimal(0)) + amount


def _traveller_name(i: int, tr: Traveller) -> str:
    return f"Traveller {i + 1}" + (f" (age {tr.age})" if tr.age is not None else "")


def _default_selection(current: list) -> set:
    permanent = {e.id for e in current if e.is_permanent}
    return permanent or {e.id for e in current}


def _needs_choice(museum, current: list) -> bool:
    """Separate tickets exist for different exhibitions: the visitor has to decide."""
    if len(current) < 2:
        return False
    current_ids = {e.id for e in current}
    sets = {frozenset(e.id for e in t.exhibitions if e.id in current_ids)
            for t in museum.tickets if not _is_rule(t) and not t.pass_id}
    sets.discard(frozenset())
    return len(sets) > 1


def _plan_all(trip, museums, selections, held_extra: Optional[int] = None):
    """plans[museum index][traveller index] -> MuseumPlan | None."""
    plans = []
    for museum, (current, selected) in zip(museums, selections):
        row = []
        for tr in trip.travellers:
            held = set(tr.passes) | ({held_extra} if held_extra else set())
            row.append(_plan_museum(museum, current, selected, tr, held, trip.day)[0])
        plans.append(row)
    return plans


def build_trip(trip: TripInput, museums: list, passes: list, today: date) -> TripView:
    """`museums` are the Museum objects for trip.museum_ids (in that order) with their
    tickets, ticket exhibitions, exhibitions and opening hours loaded; `passes` is every
    MuseumPass with its prices loaded."""
    selections, results, hints = [], [], []

    for museum in museums:
        current = sorted((e for e in museum.exhibitions if not is_archived(e, today)), key=exhibition_sort_key)
        choose = _needs_choice(museum, current)
        if not choose:
            selected = {e.id for e in current}
        elif museum.id in trip.chosen:
            selected = {i for i in trip.chosen[museum.id] if i in {e.id for e in current}}
        else:
            selected = _default_selection(current)
        selections.append((current, selected))

        result = MuseumResult(
            museum=museum,
            choose=choose,
            exhibitions=[(e, e.id in selected) for e in current],
            groups=[],
            closed_note=_closed_note(museum, trip.day, selected),
        )
        if not current:
            result.notes.append("No ticket information yet.")
        elif not selected:
            result.notes.append("Tick at least one exhibition to see tickets.")
        results.append(result)

    # Base plan: tickets only, plus passes the travellers already hold.
    base = _plan_all(trip, museums, selections)

    for museum, (current, selected), result, row in zip(museums, selections, results, base):
        if current and selected:
            if any(_plan_museum(museum, current, selected, tr, set(tr.passes), trip.day)[1] for tr in trip.travellers):
                result.notes.append("Prices change by season: pick a date to see the right one. The highest price is shown.")
            if all(p is None for p in row):
                result.notes.append("No ticket matches the travellers' details. Check ages and residency.")
        by_signature: dict = {}
        for i, plan in enumerate(row):
            signature = None if plan is None else tuple((u.label, u.price, u.covers) for u in plan.uses)
            by_signature.setdefault(signature, []).append(i)
        for indexes in by_signature.values():
            who = ", ".join(str(i + 1) for i in indexes)
            result.groups.append(PlanGroup(
                who=(f"Traveller {who}" if len(indexes) == 1 else f"Travellers {who}")
                    if len(trip.travellers) > 1 else "",
                plan=row[indexes[0]],
            ))

    # Totals.
    totals = [dict() for _ in trip.travellers]
    for row in base:
        for i, plan in enumerate(row):
            if plan:
                _add(totals[i], plan.currency, plan.cost)
    group: dict = {}
    for t in totals:
        for c, v in t.items():
            _add(group, c, v)

    view = TripView(
        travellers=[_traveller_name(i, t) for i, t in enumerate(trip.travellers)],
        museums=results,
        traveller_totals=[_totals_text(t) for t in totals],
        group_total=_totals_text(group),
        hints=hints,
    )

    if trip.day is None and museums:
        hints.append("Pick a date to use the right season's prices, special-access tickets (such as free Sundays) and closed-day warnings.")
    if any(t.age is None for t in trip.travellers) and museums:
        hints.append("Add each traveller's age to see child, youth and senior tickets.")

    # Every pass that gets someone into one of these museums, with the trip priced
    # as if everyone who can buy it does: the site shows them all, so the visitor
    # can compare, instead of choosing a pass to look at.
    candidate_ids = {t.pass_id for m in museums for t in m.tickets if t.pass_id}
    held_by_all = [set(t.passes) for t in trip.travellers]
    currencies = {c for t in totals for c in t}
    view.tickets_only_value = sum((v for t in totals for v in t.values()), Decimal(0))
    if museums and candidate_ids and len(currencies) <= 1:
        for mp in passes:
            if mp.id in candidate_ids:
                view.pass_options.extend(
                    _pass_options(trip, museums, selections, mp, base, totals, held_by_all, view.tickets_only_value)
                )
        view.pass_options.sort(key=lambda o: (o.total_value, _fold(o.name)))
    return view


def _pass_options(trip, museums, selections, mp, base, totals, held_by_all, tickets_only) -> list[PassOption]:
    """One option per length the pass is sold for.

    Everyone who can buy the pass (a price fits their age / student / residency)
    and doesn't hold it yet buys it; the others keep their tickets. The option is
    left out only when the pass gets nobody into any of the museums.
    """
    if not mp.prices:
        return []
    with_pass = _plan_all(trip, museums, selections, held_extra=mp.id)

    options = []
    for key in sorted({_duration_key(p) for p in mp.prices}):
        total = Decimal(0)
        buyers = 0
        museums_used = set()
        currency = None
        for i, tr in enumerate(trip.travellers):
            own = sum(totals[i].values(), Decimal(0))
            fitting = [p for p in mp.prices if _duration_key(p) == key and _eligible(p, tr)]
            plans = [row[i] for row in with_pass]
            covered = all(p is not None or b[i] is None for p, b in zip(plans, base))
            if mp.id in held_by_all[i] or not fitting or not covered:
                total += own
                continue
            cheapest = min(fitting, key=lambda p: p.price)
            currency = currency or cheapest.currency
            buyers += 1
            total += cheapest.price + sum((p.cost for p in plans if p), Decimal(0))
            for m_index, plan in enumerate(plans):
                if plan and any(u.pass_name == mp.name for u in plan.uses):
                    museums_used.add(m_index)
        if not museums_used:
            continue
        currency = currency or "EUR"
        difference = total - tickets_only
        options.append(PassOption(
            pass_id=mp.id,
            name=mp.name,
            length=_duration_text(key[1], key[2]),
            total=_money(total, currency),
            total_value=total,
            difference=difference,
            difference_text=(
                f"saves {_money(-difference, currency)}" if difference < 0
                else f"costs {_money(difference, currency)} more" if difference > 0
                else "same price"
            ),
            buyers=f"{buyers} of {len(trip.travellers)} traveller{'s' if len(trip.travellers) != 1 else ''}",
            museums=len(museums_used),
            museums_total=len(museums),
        ))
    return options
