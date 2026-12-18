"""A user's own visits, review and wishlist entry for a museum or an exhibition.

Both kinds have the same three tables (visits, one review per user, wishlist), so
one set of functions serves both; `Kind` says which tables. No Flask in here: the
routes pass in the form and get back (ok, message).

A visit and a review are saved from one form, and either can be left out. The
review part is only touched when a rating or text is given, so logging another
visit never changes or deletes the review; deleting it is its own action.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from app.extensions import db
from sqlalchemy.exc import IntegrityError

from .inputs import whole
from app.models import (
    ExhibitionReview, ExhibitionVisit, ExhibitionWishlist,
    MuseumReview, MuseumVisit, MuseumWishlist,
)

MAX_REVIEW_CHARS = 5000
MAX_DURATION_MINUTES = 24 * 60
EARLIEST_VISIT = date(1900, 1, 1)


@dataclass(frozen=True)
class Kind:
    name: str            # "museum" / "exhibition"
    column: str          # the foreign key column on the three tables
    visit: type
    wishlist: type
    review: type
    has_duration: bool   # exhibition visits can say how long they took


MUSEUM = Kind("museum", "museum_id", MuseumVisit, MuseumWishlist, MuseumReview, False)
EXHIBITION = Kind("exhibition", "exhibition_id", ExhibitionVisit, ExhibitionWishlist, ExhibitionReview, True)


@dataclass
class Activity:
    visits: list = field(default_factory=list)     # newest first
    review: Optional[object] = None
    wished: bool = False
    suggest_today: bool = False                    # first visit: the date box starts as today


def _where(kind: Kind, model, user_id: int, subject_id: int):
    return (model.user_id == user_id, getattr(model, kind.column) == subject_id)


def activity(kind: Kind, user_id: int, subject_id: int) -> Activity:
    visits = db.session.execute(
        db.select(kind.visit).where(*_where(kind, kind.visit, user_id, subject_id))
        .order_by(kind.visit.visit_date.desc(), kind.visit.id.desc())
    ).scalars().all()
    review = db.session.execute(
        db.select(kind.review).where(*_where(kind, kind.review, user_id, subject_id))
    ).scalar_one_or_none()
    wished = db.session.execute(
        db.select(kind.wishlist.id).where(*_where(kind, kind.wishlist, user_id, subject_id))
    ).first() is not None
    return Activity(visits, review, wished, suggest_today=not visits)


def _text(form, key: str) -> str:
    return (form.get(key) or "").strip()


def save(kind: Kind, user_id: int, subject_id: int, form, today: date) -> tuple[bool, str]:
    """Save the visit and/or the review from the combined form."""
    raw_date, raw_rating, text, raw_duration = (
        _text(form, "visit_date"), _text(form, "rating"), _text(form, "review"), _text(form, "duration"))

    visit_date = None
    if raw_date:
        try:
            visit_date = date.fromisoformat(raw_date)
        except ValueError:
            return False, "That visit date isn't a valid date."
        if visit_date > today:
            return False, "A visit can't be in the future. Use the wishlist for places you plan to go."
        if visit_date < EARLIEST_VISIT:
            return False, "That visit date is too far back."

    rating = None
    if raw_rating:
        if whole(raw_rating) is None or not 1 <= whole(raw_rating) <= 10:
            return False, "The rating must be a whole number from 1 to 10."
        rating = int(raw_rating)

    if len(text) > MAX_REVIEW_CHARS:
        return False, f"The review is too long (at most {MAX_REVIEW_CHARS} characters)."

    duration = None
    if raw_duration and kind.has_duration:
        if whole(raw_duration) is None or not 1 <= whole(raw_duration) <= MAX_DURATION_MINUTES:
            return False, "The time spent must be a number of minutes, up to 24 hours."
        if visit_date is None:
            return False, "Add the visit date to record how long you spent."
        duration = int(raw_duration)

    if visit_date is None and rating is None and not text:
        return False, "Add a visit date, a rating or a review."

    saved = []
    if visit_date is not None:
        existing = db.session.execute(
            db.select(kind.visit).where(*_where(kind, kind.visit, user_id, subject_id),
                                        kind.visit.visit_date == visit_date)
        ).scalar_one_or_none()
        if existing is None:
            values = {"user_id": user_id, kind.column: subject_id, "visit_date": visit_date}
            if kind.has_duration:
                values["duration_minutes"] = duration
            db.session.add(kind.visit(**values))
            saved.append("visit")
        elif kind.has_duration and duration is not None and existing.duration_minutes != duration:
            existing.duration_minutes = duration
            saved.append("visit")
        else:
            saved.append("visit (already logged)")

    if rating is not None or text:
        review = db.session.execute(
            db.select(kind.review).where(*_where(kind, kind.review, user_id, subject_id))
        ).scalar_one_or_none()
        if review is None:
            db.session.add(kind.review(user_id=user_id, rating=rating, review=text or None,
                                       **{kind.column: subject_id}))
        else:
            review.rating, review.review = rating, text or None
        saved.append("review")

    try:
        db.session.commit()
    except IntegrityError:
        # A double click or a second tab saved the same visit or review first.
        db.session.rollback()
        return False, "That was already saved. Reload the page to see it."
    return True, "Saved: " + " and ".join(saved) + "."


def delete_visit(kind: Kind, user_id: int, visit_id: int) -> bool:
    visit = db.session.get(kind.visit, visit_id)
    if visit is None or visit.user_id != user_id:         # not yours: as if not there
        return False
    db.session.delete(visit)
    db.session.commit()
    return True


def delete_review(kind: Kind, user_id: int, subject_id: int) -> bool:
    review = db.session.execute(
        db.select(kind.review).where(*_where(kind, kind.review, user_id, subject_id))
    ).scalar_one_or_none()
    if review is None:
        return False
    db.session.delete(review)
    db.session.commit()
    return True


def set_wished(kind: Kind, user_id: int, subject_id: int, wished: bool) -> None:
    """Add or remove, never toggle: a double click or a stale page can't flip it back."""
    row = db.session.execute(
        db.select(kind.wishlist).where(*_where(kind, kind.wishlist, user_id, subject_id))
    ).scalar_one_or_none()
    if wished and row is None:
        db.session.add(kind.wishlist(user_id=user_id, **{kind.column: subject_id}))
    elif not wished and row is not None:
        db.session.delete(row)
    try:
        db.session.commit()
    except IntegrityError:           # added twice at the same moment: it is there, which is what was asked
        db.session.rollback()
