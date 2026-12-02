"""Display logic for a pass page (city card, museum pass, ...).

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
from typing import Optional

from .tickets import (
    UNIT_HOURS, Schedule, _age_phrase, _duration_text, _money, _residency, build_tickets,
)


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
