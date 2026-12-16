"""The museum list (also the homepage): search, filters and what each row shows."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from app.countries import country_name
from . import tracking
from .exhibitions import is_archived
from .hours import opening_on
from .open_now import OpenStatus, open_status, timezone_of
from .periods import in_period
from .reviews import average_ratings
from .tickets import _is_rule, _money, _validity_key
from .trip import _fold

SORTS = {"name": "Name", "rating": "Best rated", "price": "Cheapest"}


@dataclass
class MuseumRow:
    museum: object
    average: Optional[float]
    ratings: int
    price: Optional[Decimal]
    price_text: str                  # "From €8.00", "Free", or "" if we don't know
    status: Optional[OpenStatus]
    open_today: bool


@dataclass
class MuseumListView:
    rows: list
    total: int
    places: list                     # [(country name, [cities])]
    q: str = ""
    city: str = ""
    open_today: bool = False
    sort: str = "name"

    @property
    def is_filtered(self) -> bool:
        return bool(self.q or self.city or self.open_today or self.sort != "name")


def _cheapest(museum, today: date):
    """The cheapest day ticket anyone can buy today: no pass, age, student or
    residency condition, and not a special-day ticket such as a free Sunday."""
    found = None
    for t in museum.tickets:
        if t.pass_id or t.resident_country or t.resident_municipality or t.is_student:
            continue
        if t.min_age is not None or t.max_age is not None or _is_rule(t):
            continue
        if _validity_key(t)[0] != "daily" or not in_period(t, today):
            continue
        if not any(not is_archived(e, today) for e in t.exhibitions):
            continue
        if found is None or t.price < found.price:
            found = t
    return found


def build_museum_list(museums, now_utc: datetime, today: date, q: str, city: str,
                      open_today: bool, sort: str) -> MuseumListView:
    if sort not in SORTS:
        sort = "name"
    averages = average_ratings(tracking.MUSEUM)
    words = _fold(q).split()

    rows = []
    for m in museums:
        if city and m.city != city:
            continue
        haystack = _fold(" ".join(p for p in (m.name, m.name_en, m.city, country_name(m.country)) if p))
        if not all(word in haystack for word in words):
            continue

        zone = timezone_of(m)
        local_day = now_utc.astimezone(zone).date() if zone else today
        museum_hours = [h for h in m.opening_hours if not h.exhibitions]
        is_open_today = opening_on(museum_hours, local_day, m.country).state == "open"
        if open_today and not is_open_today:
            continue

        ticket = _cheapest(m, today)
        price_text = ""
        if ticket is not None:
            price_text = "Free" if ticket.price == 0 else "From " + _money(ticket.price, ticket.currency)
        average, ratings = averages.get(m.id, (None, 0))
        rows.append(MuseumRow(
            museum=m, average=average, ratings=ratings,
            price=ticket.price if ticket is not None else None, price_text=price_text,
            status=open_status(m, now_utc), open_today=is_open_today,
        ))

    rows.sort(key=lambda r: _fold(r.museum.name))
    # sort() keeps the name order between equals; museums without a value go last.
    if sort == "rating":
        rows.sort(key=lambda r: (r.average is None, -(r.average or 0), -r.ratings))
    elif sort == "price":
        rows.sort(key=lambda r: (r.price is None, r.price or 0))

    places: dict[str, set] = {}
    for m in museums:
        places.setdefault(country_name(m.country), set()).add(m.city)
    return MuseumListView(
        rows=rows, total=len(museums),
        places=[(c, sorted(places[c], key=_fold)) for c in sorted(places)],
        q=q, city=city, open_today=open_today, sort=sort,
    )
