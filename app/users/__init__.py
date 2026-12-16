"""The user's own page (/me) and the public profile (/users/<username>).

Both are built by build_profile(): /me is private (login required) and shows
the account's details and wishlist; the public profile shows only a username
and activity (see profile.py for exactly what is left out).

Each user chooses whether the public profile exists (User.is_public, private by
default). While it is private, /users/<username> is a 404 for everyone except
the owner, who sees a preview.
"""

from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_security import auth_required, current_user
from sqlalchemy.orm import selectinload

from app.auth.forms import AccountForm
from app.extensions import db
from app.models import (
    Exhibition, ExhibitionReview, ExhibitionVisit, ExhibitionWishlist,
    MuseumReview, MuseumVisit, MuseumWishlist, User,
)
from app.museums.saved_trips import saved_trip_rows
from app.museums.trip import MAX_MUSEUMS
from .profile import build_profile

bp = Blueprint("users", __name__)


def _rows(model, user_id, *options):
    """All rows of one of the user-activity tables that belong to this user."""
    stmt = db.select(model).where(model.user_id == user_id).options(*options)
    return db.session.execute(stmt).scalars().all()


def _profile(user, public: bool):
    # Load what the page needs up front, so each row doesn't trigger its own query.
    def exhibition_with_museum(attr):
        return selectinload(attr).selectinload(Exhibition.museum)

    # The wishlist is private: a public profile doesn't even load it.
    museum_wishlist, exhibition_wishlist = [], []
    if not public:
        museum_wishlist = _rows(MuseumWishlist, user.id, selectinload(MuseumWishlist.museum))
        exhibition_wishlist = _rows(
            ExhibitionWishlist, user.id, exhibition_with_museum(ExhibitionWishlist.exhibition)
        )

    return build_profile(
        user,
        museum_visits=_rows(MuseumVisit, user.id, selectinload(MuseumVisit.museum)),
        museum_wishlist=museum_wishlist,
        museum_reviews=_rows(MuseumReview, user.id, selectinload(MuseumReview.museum)),
        exhibition_visits=_rows(ExhibitionVisit, user.id, exhibition_with_museum(ExhibitionVisit.exhibition)),
        exhibition_wishlist=exhibition_wishlist,
        exhibition_reviews=_rows(ExhibitionReview, user.id, exhibition_with_museum(ExhibitionReview.exhibition)),
        today=date.today(),
        max_trip_museums=MAX_MUSEUMS,
        public=public,
    )


@bp.route("/me")
@auth_required()
def me():
    user = current_user._get_current_object()   # the real User, not the proxy
    return render_template(
        "users/profile.html", view=_profile(user, public=False),
        public=False, is_own=True, is_public=user.is_public,
        trips=saved_trip_rows(user.id, date.today()),
    )


@bp.route("/me/edit", methods=["GET", "POST"])
@auth_required()
def edit_account():
    user = current_user._get_current_object()
    form = AccountForm(user)
    if form.validate_on_submit():
        # Named one by one: nothing else on the user can be changed from here.
        for name in ("first_name", "last_name", "birth_date", "is_student",
                     "resident_country", "resident_municipality"):
            setattr(user, name, form[name].data)
        db.session.commit()
        flash("Your account was updated.")
        return redirect(url_for("users.me"))
    return render_template("users/edit_account.html", form=form)


@bp.post("/me/privacy")
@auth_required()
def set_privacy():
    """The switch on /me. CSRF is checked by the app-wide CSRFProtect."""
    user = current_user._get_current_object()
    user.is_public = request.form.get("is_public") == "1"
    db.session.commit()
    flash("Your profile is now public." if user.is_public else "Your profile is now private.")
    return redirect(url_for("users.me"))


@bp.route("/users/<username>")
def public_profile(username):
    user = db.session.execute(
        db.select(User).where(User.username == username, User.active.is_(True))
    ).scalar_one_or_none()
    is_own = user is not None and current_user.is_authenticated and current_user.id == user.id
    # A private profile looks exactly like a missing one to everybody but its owner,
    # who gets a preview (so the page doesn't reveal that the username exists).
    if user is None or not (user.is_public or is_own):
        abort(404)
    return render_template(
        "users/profile.html", view=_profile(user, public=True),
        public=True, is_own=is_own, is_public=user.is_public,
    )
