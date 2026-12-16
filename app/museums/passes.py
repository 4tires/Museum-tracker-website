"""Display logic for the pass pages (city card, museum pass, ...): the pass
page, the passes list and the comparison page.

Mirrors hours.py and tickets.py: the database stores PassPrice rows and
Ticket rows, and this module turns them into what the page shows.

What the page shows
    Prices   One grid: rows = who it is for (PassPrice.label, with age /
             residency / student conditions underneath), columns = how long
             the pass lasts ("24 hours", "48 hours", "72 hours"), shortest
             first. A pass named "24h" and one named "48h" are separate passes,
             so a pass usually has a single column; a pass sold for several
             lengths gets several.
    Museums  Every museum that has a ticket linked to this pass. For each one
             the museum's own price grids (build_tickets, so seasons,
             exhibitions and badges behave exactly as on the museum page),
             cut down to the rows that matter here: the museum's "Full price"
             row, to compare with, and this pass's rows ("Included in pass" or
             the discounted price). Columns where none of those rows sell
             anything are dropped, and a season in which the pass isn't
             accepted is left out.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from typing import NamedTuple, Optional

from ..countries import country_name
from .tickets import (
    UNIT_HOURS, Schedule, _age_phrase, _duration_text, _money, _residency, build_tickets,
)


MAX_COMPARE = 4   # passes side by side on the comparison page

SORTS = {"name": "Name", "price": "Lowest price", "museums": "Most museums"}


# --- What the template receives -------------------------------------------

@dataclass
class PriceCell:
    price: str            # "€20.00", "Free"
    notes: str = ""       # shown as a "?" tooltip


@dataclass
class PriceRow:
    audience: str                     # the stored label: "Adult", "Child 5-12"
    conditions: str                   # "Ages 5–12", "Students" ... or ""
    cells: list[Optional[PriceCell]]  # one per column; None = not sold


@dataclass
class PricesView:
    columns: list[str] = field(default_factory=list)   # "24 hours", "1 year"
    rows: list[PriceRow] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.rows


@dataclass
class PassMuseum:
    museum: object                    # the Museum, for name / city / link
    schedules: list[Schedule]         # one grid per season (usually one)


# --- Prices ----------------------------------------------------------------

def _enum_value(x):
    return getattr(x, "value", x)


def _conditions_text(p) -> str:
    """'Ages 5–12', 'Student', 'Municipality residents' ... or '' (nothing special)."""
    parts = []
    if p.is_student:
        parts.append("Student")
    if _residency(p):
        parts.append(_residency(p))
    age = _age_phrase(p.min_age, p.max_age)
    if age:
        parts.append(f"ages {age}")
    if not parts:
        return ""
    text = ", ".join(parts)
    return text[0].upper() + text[1:]


def _duration_key(p) -> tuple:
    unit = _enum_value(p.duration_unit)
    return (p.duration_value * UNIT_HOURS.get(unit, 24), p.duration_value, unit)


def build_pass_prices(prices) -> PricesView:
    """Group PassPrice rows into a label x duration grid."""
    durations = sorted({_duration_key(p) for p in prices})
    column_of = {d: i for i, d in enumerate(durations)}

    by_label: dict[str, list] = {}
    for p in prices:
        by_label.setdefault(p.label, []).append(p)

    rows = []
    for label, items in by_label.items():
        cells: list[Optional[PriceCell]] = [None] * len(durations)
        for p in items:
            cells[column_of[_duration_key(p)]] = PriceCell(
                price="Free" if p.price == 0 else _money(p.price, p.currency),
                notes=p.notes or "",
            )
        rows.append(PriceRow(audience=label, conditions=_conditions_text(items[0]), cells=cells))

    # Most expensive first, like the ticket grids; label breaks ties.
    prices_by_label = {label: max(p.price for p in items) for label, items in by_label.items()}
    rows.sort(key=lambda r: (-prices_by_label[r.audience], r.audience))

    return PricesView(
        columns=[_duration_text(value, unit) for _, value, unit in durations],
        rows=rows,
    )


def price_range_text(prices) -> str:
    """'€13.00 – €42.00', '€25.00', or '' when the pass has no prices.

    Free rows (children) are left out: they would make every range start at 0.
    """
    paid = [p for p in prices if p.price > 0]
    if not paid:
        return ""
    low = min(paid, key=lambda p: p.price)
    high = max(paid, key=lambda p: p.price)
    if low.price == high.price:
        return _money(low.price, low.currency)
    return f"{_money(low.price, low.currency)} – {_money(high.price, high.currency)}"


# --- Museums ---------------------------------------------------------------

def _trim_schedule(s: Schedule, pass_name: str) -> Optional[Schedule]:
    """Keep the 'Full price' rows and this pass's rows; None if the pass isn't in the grid."""
    rows = [r for r in s.rows if r.audience in ("Full price", pass_name)]
    rule_rows = [r for r in s.rule_rows if r.who == pass_name]
    if not any(r.audience == pass_name for r in rows) and not rule_rows:
        return None

    keep = [
        j for j in range(len(s.columns))
        if any(r.cells[j] is not None for r in [*rows, *rule_rows])
    ]
    return replace(
        s,
        columns=[s.columns[j] for j in keep],
        rows=[replace(r, cells=[r.cells[j] for j in keep]) for r in rows],
        rule_rows=[replace(r, cells=[r.cells[j] for j in keep]) for r in rule_rows],
    )


def build_pass_museums(museum_pass, museums, today: date) -> list[PassMuseum]:
    """One entry per museum that accepts the pass, in the order given.

    `museums` must have their tickets, ticket exhibitions and exhibitions loaded.
    """
    result = []
    for museum in museums:
        view = build_tickets(museum.tickets, museum.exhibitions, today)
        schedules = [s for s in (_trim_schedule(s, museum_pass.name) for s in view.schedules) if s]
        if schedules:
            result.append(PassMuseum(museum=museum, schedules=schedules))
    return result


# --- Passes list -----------------------------------------------------------

class MuseumRef(NamedTuple):
    """The little the list needs to know about a museum."""
    id: int
    name: str
    city: str
    country: str
    name_en: Optional[str] = None


@dataclass
class PassRow:
    museum_pass: object
    prices: str                 # "€13.00 – €42.00" or ''
    durations: str              # "24 hours, 48 hours" or ''
    museums: list[MuseumRef]    # sorted by name


@dataclass
class PassListView:
    rows: list[PassRow]
    total: int                              # passes before filtering
    q: str
    transport: bool
    duration: str                           # selected option value, or ''
    place: str                              # selected city, or ''
    sort: str
    durations: list[tuple[str, str]]        # (value, text) options
    places: list[tuple[str, list[str]]]     # (country name, cities) options

    @property
    def is_filtered(self) -> bool:
        return bool(self.q or self.transport or self.duration or self.place)


def _duration_value(key: tuple) -> str:
    """A _duration_key as a form value: (24, 24, 'hours') -> '24-hours'."""
    return f"{key[1]}-{key[2]}"


def _lowest_price(prices):
    return min((p.price for p in prices if p.price > 0), default=None)


def build_pass_list(passes, museums_by_pass, *, q="", transport=False,
                    duration="", place="", sort="name") -> PassListView:
    """Filter and sort the passes.

    `passes` must have their prices loaded; `museums_by_pass` maps a pass id to
    its MuseumRefs. The search matches the pass name, or the name or city of
    one of its museums.
    """
    all_durations = sorted({_duration_key(p) for mp in passes for p in mp.prices})
    cities: dict[str, set] = {}
    for refs in museums_by_pass.values():
        for m in refs:
            cities.setdefault(m.country, set()).add(m.city)

    if sort not in SORTS:
        sort = "name"
    needle = q.casefold()

    found = []
    for mp in passes:
        museums = sorted(museums_by_pass.get(mp.id, []), key=lambda m: m.name.casefold())
        keys = sorted({_duration_key(p) for p in mp.prices})
        if needle and not any(
            needle in text.casefold()
            for text in [mp.name, *(m.name for m in museums), *(m.name_en or "" for m in museums),
                         *(m.city for m in museums)]
        ):
            continue
        if transport and not mp.includes_transport:
            continue
        if duration and duration not in {_duration_value(k) for k in keys}:
            continue
        if place and not any(m.city == place for m in museums):
            continue
        found.append(PassRow(
            museum_pass=mp,
            prices=price_range_text(mp.prices),
            durations=", ".join(_duration_text(value, unit) for _, value, unit in keys),
            museums=museums,
        ))

    def by_name(row):
        return row.museum_pass.name.casefold()

    def by_price(row):
        low = _lowest_price(row.museum_pass.prices)
        # Passes with no price go last.
        return (low is None, low or 0, by_name(row))

    def by_museums(row):
        return (-len(row.museums), by_name(row))

    found.sort(key={"name": by_name, "price": by_price, "museums": by_museums}[sort])

    return PassListView(
        rows=found,
        total=len(passes),
        q=q,
        transport=transport,
        duration=duration,
        place=place,
        sort=sort,
        durations=[(_duration_value(k), _duration_text(k[1], k[2])) for k in all_durations],
        places=sorted((country_name(code), sorted(names)) for code, names in cities.items()),
    )


# --- Comparison ------------------------------------------------------------

@dataclass
class ComparedPass:
    museum_pass: object
    prices: PricesView
    museum_count: int


@dataclass
class CompareLine:
    price: str          # "Included in pass", "€5.00"
    detail: str = ""    # exhibition, season, ticket label or special day


@dataclass
class CompareRow:
    museum: object
    cells: list[list[CompareLine]]   # one per pass; empty = pass not accepted


@dataclass
class Comparison:
    passes: list[ComparedPass]
    rows: list[CompareRow]


def _compare_lines(schedules, pass_name: str) -> list[CompareLine]:
    """Flatten one museum's trimmed grids into what this pass makes you pay."""
    lines = []
    for s in schedules:
        season = "" if s.is_year_round else s.title
        rows = [(r, "") for r in s.rows if r.audience == pass_name]
        rows += [(r, r.when) for r in s.rule_rows if r.who == pass_name]
        for row, when in rows:
            for column, cell in zip(s.columns, row.cells):
                for entry in cell or []:
                    parts = [
                        column.title if len(s.columns) > 1 else "",
                        entry.label if len(cell) > 1 else "",
                        when,
                        season,
                    ]
                    line = CompareLine(entry.price, " · ".join(p for p in parts if p))
                    if line not in lines:
                        lines.append(line)
    return lines


def build_pass_comparison(passes, museums, today: date) -> Comparison:
    """The chosen passes side by side: prices, then one row per museum.

    `passes` must have their prices loaded and `museums` what
    build_pass_museums needs. Rows follow the order of `museums`.
    """
    compared, accepted = [], []
    for mp in passes:
        lines_by_museum = {
            pm.museum.id: _compare_lines(pm.schedules, mp.name)
            for pm in build_pass_museums(mp, museums, today)
        }
        accepted.append(lines_by_museum)
        compared.append(ComparedPass(mp, build_pass_prices(mp.prices), len(lines_by_museum)))

    rows = [
        CompareRow(museum=m, cells=[lines.get(m.id, []) for lines in accepted])
        for m in museums
        if any(m.id in lines for lines in accepted)
    ]
    return Comparison(passes=compared, rows=rows)
