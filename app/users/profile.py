"""Display logic for the user's own page (/me) and public profile (/users/<name>).

Same idea as hours.py and tickets.py: the database stores plain rows (visits,
wishlist entries, reviews) and this module turns them into what the page
shows. Nothing here is stored, and there is no Flask and no database access:
the caller loads the rows (see users/__init__.py).

Own page or public profile
    build_profile(public=False) is the user's own page. build_profile(public=True)
    is what everyone else sees: only the username, member since, and the
    activity (visits, reviews). Email, real name, age, residence, student
    status, the wishlist and the trip links stay private, so they are not
    even put in the view (a template can't leak what it never receives).

What the page shows
    Header    username, name, member since, and the details the trip planner
              also asks for (age, student, residence). The birth date itself is
              never shown, only the age worked out from it.
    Stats     museums visited, cities, exhibitions seen, reviews, wishlist.
    Visited   one row per museum (a museum visited three times is one row with
              "3 visits"), most recently visited first, with the user's own
              rating if they gave one. Same for exhibitions.
    Wishlist  museums and exhibitions, with a note when it is already visited
              (museums and exhibitions) or has ended (exhibitions).
    Reviews   museum and exhibition reviews together, most recently edited first.

Trip links
    The page can open the trip planner already filled in: the user as
    traveller 1 (age, student), and optionally their wishlist museums.
    Residency is not passed on: the planner's lists use the countries and
    municipalities written on tickets, which need not match what the user typed.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from ..museums.exhibitions import is_archived
from ..museums.visitor_info import duration_text


# --- What the template receives -------------------------------------------

@dataclass
class Stat:
    label: str
    value: str


@dataclass
class VisitedMuseum:
    museum_id: int
    name: str
    city: str
    image_url: str              # "" when the museum has none
    visits: int
    last_visit: date
    rating: Optional[int]       # the user's own rating, 1-10


@dataclass
class SeenExhibition:
    exhibition_id: int
    name: str
    museum_id: int
    museum_name: str
    image_url: str
    visits: int
    last_visit: date
    duration: str              # time spent on the latest visit that recorded it, or ""
    rating: Optional[int]


@dataclass
class WishlistMuseum:
    museum_id: int
    name: str
    city: str
    visited: bool


@dataclass
class WishlistExhibition:
    exhibition_id: int
    name: str
    museum_id: int
    museum_name: str
    visited: bool
    ended: bool


@dataclass
class ReviewRow:
    name: str                   # museum or exhibition name
    museum_id: int
    museum_name: str
    exhibition_id: Optional[int]    # None = a review of the museum itself
    rating: Optional[int]
    text: str
    written: date               # when it was last edited


@dataclass
class ProfileView:
    username: str
    full_name: str
    email: str
    member_since: str           # "December 2026"
    age: Optional[int]
    residence: str              # "Lisboa, Portugal" or ""
    is_student: bool
    stats: list[Stat] = field(default_factory=list)
    visited_museums: list[VisitedMuseum] = field(default_factory=list)
    seen_exhibitions: list[SeenExhibition] = field(default_factory=list)
    wishlist_museums: list[WishlistMuseum] = field(default_factory=list)
    wishlist_exhibitions: list[WishlistExhibition] = field(default_factory=list)
    reviews: list[ReviewRow] = field(default_factory=list)
    trip_params: dict = field(default_factory=dict)             # for url_for('museums.trip', **...)
    wishlist_trip_params: Optional[dict] = None                 # None when no museum is wishlisted


# --- Helpers -----------------------------------------------------------------

def age_on(born: date, today: date) -> int:
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _group(rows, key) -> dict:
    groups: dict = {}
    for row in rows:
        groups.setdefault(key(row), []).append(row)
    return groups


def _average(ratings: list[int]) -> str:
    return f"{sum(ratings) / len(ratings):.1f}"


# --- Entry point -------------------------------------------------------------

def build_profile(
    user,
    museum_visits,
    museum_wishlist,
    museum_reviews,
    exhibition_visits,
    exhibition_wishlist,
    exhibition_reviews,
    today: date,
    max_trip_museums: int,
    public: bool = False,
) -> ProfileView:
    """Everything the page needs. The row lists are the user's own rows.

    Each museum row needs its `museum` loaded, and each exhibition row its
    `exhibition` and that exhibition's `museum` (the caller does this up front).
    With public=True the private parts are left out (see the top of this file).
    """
    if public:
        museum_wishlist = exhibition_wishlist = []

    museum_ratings = {r.museum_id: r.rating for r in museum_reviews}
    exhibition_ratings = {r.exhibition_id: r.rating for r in exhibition_reviews}

    # Visited museums: one row per museum.
    visited_museums = []
    for museum_id, rows in _group(museum_visits, lambda v: v.museum_id).items():
        museum = rows[0].museum
        visited_museums.append(VisitedMuseum(
            museum_id=museum_id,
            name=museum.name,
            city=museum.city,
            image_url=museum.image_url or "",
            visits=len(rows),
            last_visit=max(v.visit_date for v in rows),
            rating=museum_ratings.get(museum_id),
        ))
    visited_museums.sort(key=lambda m: (-m.last_visit.toordinal(), m.name.casefold()))

    # Seen exhibitions: one row per exhibition.
    seen_exhibitions = []
    for exhibition_id, rows in _group(exhibition_visits, lambda v: v.exhibition_id).items():
        exhibition = rows[0].exhibition
        timed = [v for v in rows if v.duration_minutes]
        latest_timed = max(timed, key=lambda v: v.visit_date) if timed else None
        seen_exhibitions.append(SeenExhibition(
            exhibition_id=exhibition_id,
            name=exhibition.name,
            museum_id=exhibition.museum_id,
            museum_name=exhibition.museum.name,
            image_url=exhibition.image_url or "",
            visits=len(rows),
            last_visit=max(v.visit_date for v in rows),
            duration=duration_text(latest_timed.duration_minutes) if latest_timed else "",
            rating=exhibition_ratings.get(exhibition_id),
        ))
    seen_exhibitions.sort(key=lambda e: (-e.last_visit.toordinal(), e.name.casefold()))

    visited_museum_ids = {m.museum_id for m in visited_museums}
    seen_exhibition_ids = {e.exhibition_id for e in seen_exhibitions}

    # Wishlist.
    wishlist_museums = sorted(
        (WishlistMuseum(w.museum_id, w.museum.name, w.museum.city, w.museum_id in visited_museum_ids)
         for w in museum_wishlist),
        key=lambda w: w.name.casefold(),
    )
    wishlist_exhibitions = sorted(
        (WishlistExhibition(
            exhibition_id=w.exhibition_id,
            name=w.exhibition.name,
            museum_id=w.exhibition.museum_id,
            museum_name=w.exhibition.museum.name,
            visited=w.exhibition_id in seen_exhibition_ids,
            ended=is_archived(w.exhibition, today),
        ) for w in exhibition_wishlist),
        key=lambda w: (w.museum_name.casefold(), w.name.casefold()),
    )

    # Reviews of both kinds, most recently edited first.
    dated_reviews = []
    for r in museum_reviews:
        if r.rating is None and not r.review:
            continue
        dated_reviews.append((r.updated_at, ReviewRow(
            name=r.museum.name, museum_id=r.museum_id, museum_name=r.museum.name,
            exhibition_id=None, rating=r.rating, text=r.review or "", written=r.updated_at.date(),
        )))
    for r in exhibition_reviews:
        if r.rating is None and not r.review:
            continue
        dated_reviews.append((r.updated_at, ReviewRow(
            name=r.exhibition.name, museum_id=r.exhibition.museum_id,
            museum_name=r.exhibition.museum.name, exhibition_id=r.exhibition_id,
            rating=r.rating, text=r.review or "", written=r.updated_at.date(),
        )))
    dated_reviews.sort(key=lambda pair: pair[0], reverse=True)
    reviews = [row for _, row in dated_reviews]

    # Stats.
    cities = {(m.museum.city, m.museum.country) for m in museum_visits}
    ratings = [r.rating for r in reviews if r.rating is not None]
    stats = [
        Stat("Museums visited", str(len(visited_museums))),
        Stat("Cities", str(len(cities))),
        Stat("Exhibitions seen", str(len(seen_exhibitions))),
        Stat("Reviews", str(len(reviews))),
    ]
    if not public:
        stats.append(Stat("On wishlist", str(len(wishlist_museums) + len(wishlist_exhibitions))))
    if ratings:
        stats.append(Stat("Average rating", _average(ratings)))

    member_since = user.created_at.strftime("%B %Y") if user.created_at else ""
    if public:
        return ProfileView(
            username=user.username, full_name="", email="", member_since=member_since,
            age=None, residence="", is_student=False, stats=stats,
            visited_museums=visited_museums, seen_exhibitions=seen_exhibitions,
            reviews=reviews,
        )

    # Trip planner links: this user as traveller 1 (None values are left out by url_for).
    age = age_on(user.birth_date, today) if user.birth_date else None
    trip_params = {"travellers": 1, "age_0": age, "student_0": "1" if user.is_student else None}
    wishlist_trip_params = None
    if wishlist_museums:
        wishlist_trip_params = {**trip_params, "m": [w.museum_id for w in wishlist_museums[:max_trip_museums]]}

    return ProfileView(
        username=user.username,
        full_name=f"{user.first_name} {user.last_name}".strip(),
        email=user.email,
        member_since=member_since,
        age=age,
        residence=", ".join(p for p in (user.resident_municipality, user.resident_country) if p),
        is_student=bool(user.is_student),
        stats=stats,
        visited_museums=visited_museums,
        seen_exhibitions=seen_exhibitions,
        wishlist_museums=wishlist_museums,
        wishlist_exhibitions=wishlist_exhibitions,
        reviews=reviews,
        trip_params=trip_params,
        wishlist_trip_params=wishlist_trip_params,
    )
