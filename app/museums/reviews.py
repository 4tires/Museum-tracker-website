"""What other people thought of a museum or an exhibition.

Only reviews by users with a public page (User.is_public) are used, in the list
and in the average: a private user's rating appears nowhere but on their own pages.
`kind` is tracking.MUSEUM or tracking.EXHIBITION.
"""

from dataclasses import dataclass, field
from typing import Optional

from app.extensions import db
from app.models import User


@dataclass
class Reviews:
    average: Optional[float] = None                # None until someone has rated it
    ratings: int = 0                               # how many ratings the average is of
    others: list = field(default_factory=list)     # (review, user), newest first


def _visible():
    return (User.is_public.is_(True), User.active.is_(True))


def reviews_of(kind, subject_id: int, viewer_id: Optional[int]) -> Reviews:
    rows = db.session.execute(
        db.select(kind.review, User)
        .join(User, User.id == kind.review.user_id)
        .where(getattr(kind.review, kind.column) == subject_id, *_visible())
        .order_by(kind.review.updated_at.desc(), kind.review.id.desc())
    ).all()
    ratings = [review.rating for review, _ in rows if review.rating is not None]
    return Reviews(
        average=sum(ratings) / len(ratings) if ratings else None,
        ratings=len(ratings),
        # The viewer's own review is already in "Your activity".
        others=[(review, user) for review, user in rows if user.id != viewer_id],
    )


def average_ratings(kind) -> dict[int, tuple[float, int]]:
    """{subject id: (average, how many ratings)} for everything that has a rating."""
    subject = getattr(kind.review, kind.column)
    rows = db.session.execute(
        db.select(subject, db.func.avg(kind.review.rating), db.func.count(kind.review.rating))
        .join(User, User.id == kind.review.user_id)
        .where(kind.review.rating.is_not(None), *_visible())
        .group_by(subject)
    ).all()
    return {subject_id: (average, count) for subject_id, average, count in rows}
