"""The user's saved trips, as the lists on /trips and /me show them."""

from dataclasses import dataclass
from datetime import date
from urllib.parse import parse_qsl

from werkzeug.datastructures import MultiDict

from app.extensions import db
from app.models import Museum, SavedTrip
from .trip import parse_trip


@dataclass
class SavedTripRow:
    id: int
    name: str
    query: str
    start: date
    end: date
    museums: list[str]      # names, in the trip's order; deleted museums left out
    past: bool


def saved_trip_rows(user_id: int, today: date) -> list[SavedTripRow]:
    """Upcoming trips first (soonest first), then past ones (most recent first)."""
    saved = db.session.execute(
        db.select(SavedTrip).where(SavedTrip.user_id == user_id)
    ).scalars().all()
    plans = {s.id: parse_trip(MultiDict(parse_qsl(s.query, keep_blank_values=True)), today) for s in saved}
    ids = {i for plan in plans.values() for i in plan.museum_ids}
    names = dict(db.session.execute(db.select(Museum.id, Museum.name).where(Museum.id.in_(ids))).all())

    rows = [
        SavedTripRow(
            id=s.id, name=s.name, query=s.query, start=plans[s.id].start, end=plans[s.id].end,
            museums=[names[i] for i in plans[s.id].museum_ids if i in names],
            past=plans[s.id].end < today,
        )
        for s in saved
    ]
    rows.sort(key=lambda r: (r.past, -r.start.toordinal() if r.past else r.start.toordinal(), r.name.casefold()))
    return rows
