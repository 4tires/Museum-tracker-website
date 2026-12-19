from datetime import date, datetime, timezone
from statistics import median
from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_security import auth_required, current_user
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from werkzeug.datastructures import MultiDict

from app.countries import country_name
from app.extensions import db
from app.models import (
    Museum, MuseumPass, Ticket, Exhibition, ExhibitionVisit, Audioguide, GuidedVisit, OpeningHours,
    SavedTrip,
)
from .exhibitions import split_exhibitions, is_archived
from .inputs import paginate, whole
from .hours import build_museum_hours, build_opening_hours
from .periods import age_on
from . import tracking
from .museum_list import build_museum_list, SORTS as MUSEUM_SORTS
from .open_now import open_status
from .reviews import reviews_of
from .passes import (
    MAX_COMPARE, MuseumRef, SORTS, build_pass_comparison, build_pass_list,
    build_pass_museums, build_pass_prices,
)
from .tickets import build_tickets
from .trip import MAX_DAYS, MAX_MUSEUMS, Traveller, apply_action, build_trip, parse_trip, serialize_trip
from .trip_export import trip_to_ics
from .saved_trips import saved_trip_rows
from .walking import walking_times
from .visit_time import MAX_BREAKS, MAX_TRAVEL_MINUTES, MODES, PERCENTS
from .visitor_info import build_audioguides, build_guided_visits, duration_text


bp = Blueprint("museums", __name__)

MAX_SAVED_TRIPS = 50
MUSEUMS_PER_PAGE = 24
REVIEWS_PER_PAGE = 10
PASSES_PER_PAGE = 20

@bp.route("/")
@bp.route("/museums")
def museums():
    all_museums = db.session.execute(
        db.select(Museum).options(
            selectinload(Museum.exhibitions),
            selectinload(Museum.tickets).selectinload(Ticket.exhibitions),
            selectinload(Museum.opening_hours).selectinload(OpeningHours.exhibitions),
        )
    ).scalars().all()
    view = build_museum_list(
        all_museums, datetime.now(timezone.utc), date.today(),
        q=request.args.get("q", "").strip(),
        city=request.args.get("city", ""),
        open_today=request.args.get("open") == "1",
        sort=request.args.get("sort", "name"),
    )
    page = paginate(view.rows, request.args.get("page"), MUSEUMS_PER_PAGE)
    return render_template("museums/museum_list.html", view=view, page=page, sorts=MUSEUM_SORTS)


@bp.route("/passes")
def passes():
    pass_list = db.session.execute(
        db.select(MuseumPass).order_by(MuseumPass.name).options(selectinload(MuseumPass.prices))
    ).scalars().all()

    # The museums behind each pass: those with a ticket linked to it. Like the
    # museum page, a ticket only counts while it covers at least one current
    # exhibition: no links, or only archived ones (ended before today), and it
    # is left out.
    today = date.today()
    current = db.or_(Exhibition.end_date.is_(None), Exhibition.end_date >= today)
    museums_by_pass: dict[int, list[MuseumRef]] = {}
    found = db.session.execute(
        db.select(Ticket.pass_id, Museum.id, Museum.name, Museum.city, Museum.country, Museum.name_en)
        .join(Museum, Museum.id == Ticket.museum_id)
        .where(Ticket.pass_id.is_not(None), Ticket.exhibitions.any(current))
        .distinct()
    ).all()
    for pass_id, museum_id, name, city, country, name_en in found:
        museums_by_pass.setdefault(pass_id, []).append(MuseumRef(museum_id, name, city, country, name_en))

    view = build_pass_list(
        pass_list, museums_by_pass,
        q=request.args.get("q", "").strip(),
        transport=request.args.get("transport") == "1",
        duration=request.args.get("duration", ""),
        place=request.args.get("place", ""),
        sort=request.args.get("sort", "name"),
    )
    page = paginate(view.rows, request.args.get("page"), PASSES_PER_PAGE)
    return render_template("museums/museum_pass_list.html", view=view, page=page, sorts=SORTS, max_compare=MAX_COMPARE)


@bp.route("/passes/compare")
def pass_compare():
    ids = []
    for raw in request.args.getlist("ids"):
        if whole(raw) is not None and whole(raw) not in ids:
            ids.append(whole(raw))
    ids = ids[:MAX_COMPARE]

    chosen = db.session.execute(
        db.select(MuseumPass).where(MuseumPass.id.in_(ids)).options(selectinload(MuseumPass.prices))
    ).scalars().all()
    chosen.sort(key=lambda p: ids.index(p.id))
    if len(chosen) < 2:
        return render_template("museums/museum_pass_compare.html", comparison=None, max_compare=MAX_COMPARE)

    museums = db.session.execute(
        db.select(Museum)
        .where(Museum.tickets.any(Ticket.pass_id.in_([p.id for p in chosen])))
        .order_by(Museum.name)
        .options(
            selectinload(Museum.exhibitions),
            selectinload(Museum.tickets).selectinload(Ticket.exhibitions),
            selectinload(Museum.tickets).selectinload(Ticket.museum_pass),
        )
    ).scalars().all()
    # build_pass_museums skips museums without a ticket for that pass, so passing all is fine.
    comparison = build_pass_comparison(chosen, museums, date.today())
    return render_template("museums/museum_pass_compare.html", comparison=comparison, max_compare=MAX_COMPARE)


def _load_museum(museum_id):
    # Load what the page needs up front, so each ticket doesn't trigger its own
    # queries for its exhibitions and pass.
    return db.get_or_404(
        Museum,
        museum_id,
        options=[
            selectinload(Museum.exhibitions),
            selectinload(Museum.opening_hours).selectinload(OpeningHours.exhibitions),
            selectinload(Museum.languages),
            selectinload(Museum.audioguides).selectinload(Audioguide.languages),
            selectinload(Museum.guided_visits).selectinload(GuidedVisit.exhibition),
            selectinload(Museum.tickets).selectinload(Ticket.exhibitions),
            selectinload(Museum.tickets)
            .selectinload(Ticket.museum_pass)
            .selectinload(MuseumPass.prices),
            selectinload(Museum.languages),
            selectinload(Museum.payment_methods),
        ],
    )


@bp.route("/museums/<museum:museum_id>")
def museum(museum_id):
    museum = _load_museum(museum_id)
    today = date.today()
    reviews = reviews_of(tracking.MUSEUM, museum.id, _viewer_id())
    hours = build_museum_hours(museum.opening_hours, museum.exhibitions, today)
    exhibitions = split_exhibitions(museum.exhibitions, today)
    tickets = build_tickets(museum.tickets, museum.exhibitions, today)
    audioguides = build_audioguides(museum.audioguides)
    guided_visits = build_guided_visits(museum.guided_visits, today)
    return render_template(
        "museums/museum.html",
        museum=museum,
        activity=_activity(tracking.MUSEUM, museum.id),
        reviews=reviews,
        reviews_page=paginate(reviews.others, request.args.get("rpage"), REVIEWS_PER_PAGE),
        status=open_status(museum, datetime.now(timezone.utc)),
        hours=hours,
        exhibitions=exhibitions,
        tickets=tickets,
        audioguides=audioguides,
        guided_visits=guided_visits,
    )


@bp.route("/museums/<museum:museum_id>/archive")
def museum_archive(museum_id):
    museum = _load_museum(museum_id)
    exhibitions = split_exhibitions(museum.exhibitions, date.today())
    return render_template(
        "museums/museum_archive.html", museum=museum, exhibitions=exhibitions
    )

@bp.route("/exhibitions/<int:exhibition_id>")
def exhibition(exhibition_id):
    exhibition = db.get_or_404(Exhibition, exhibition_id)
    today = date.today()
    visits = db.session.execute(
        db.select(GuidedVisit).where(GuidedVisit.exhibition_id == exhibition.id)
    ).scalars().all()
    archived = is_archived(exhibition, today)
    reviews = reviews_of(tracking.EXHIBITION, exhibition.id, _viewer_id())
    # This space's own hours (rows linked to it). Empty = it follows the museum's hours.
    hours = build_opening_hours(exhibition.opening_hours)
    return render_template(
        "museums/exhibition.html",
        exhibition=exhibition,
        museum=exhibition.museum,
        archived=archived,
        activity=_activity(tracking.EXHIBITION, exhibition.id),
        reviews=reviews,
        reviews_page=paginate(reviews.others, request.args.get("rpage"), REVIEWS_PER_PAGE),
        hours=hours,
        duration=(
            duration_text(exhibition.typical_duration_minutes)
            if exhibition.typical_duration_minutes
            else ""
        ),
        guided_visits=build_guided_visits(visits, today),
    )


@bp.route("/passes/<int:pass_id>")
def museum_pass(pass_id):
    pass_ = db.get_or_404(MuseumPass, pass_id, options=[selectinload(MuseumPass.prices)])
    # Every museum with a ticket linked to this pass, with what the museum's
    # price grids need (so the page builds them the same way the museum page does).
    stmt = (
        db.select(Museum)
        .where(Museum.tickets.any(Ticket.pass_id == pass_.id))
        .order_by(Museum.name)
        .options(
            selectinload(Museum.exhibitions),
            selectinload(Museum.tickets).selectinload(Ticket.exhibitions),
            selectinload(Museum.tickets).selectinload(Ticket.museum_pass),
        )
    )
    museums = db.session.execute(stmt).scalars().all()
    return render_template(
        "museums/museum_pass.html",
        museum_pass=pass_,
        prices=build_pass_prices(pass_.prices),
        pass_museums=build_pass_museums(pass_, museums, date.today()),
    )


def _build_view(plan):
    """Load what the planned museums need and work the trip out for the user."""
    museums = []
    if plan.museum_ids:
        found = db.session.execute(
            db.select(Museum)
            .where(Museum.id.in_(plan.museum_ids))
            .options(
                selectinload(Museum.exhibitions),
                selectinload(Museum.tickets).selectinload(Ticket.exhibitions),
                selectinload(Museum.tickets).selectinload(Ticket.museum_pass).selectinload(MuseumPass.prices),
                selectinload(Museum.opening_hours).selectinload(OpeningHours.exhibitions),
            )
        ).scalars().all()
        by_id = {m.id: m for m in found}
        museums = [by_id[i] for i in plan.museum_ids]
        plan.walking = walking_times(museums, plan.travels)

    all_passes = db.session.execute(
        db.select(MuseumPass).order_by(MuseumPass.name).options(selectinload(MuseumPass.prices))
    ).scalars().all()

    # The traveller is the user. Ages are worked out for each visit day.
    traveller = Traveller(
        born=current_user.birth_date,
        student=bool(current_user.is_student),
        country=current_user.resident_country,
        municipality=current_user.resident_municipality or "",
    )
    # How long users said each exhibition took them: the median, per exhibition.
    recorded: dict[int, list[int]] = {}
    for exhibition_id, minutes in db.session.execute(
        db.select(ExhibitionVisit.exhibition_id, ExhibitionVisit.duration_minutes)
        .join(Exhibition)
        .where(Exhibition.museum_id.in_(plan.museum_ids), ExhibitionVisit.duration_minutes.is_not(None))
    ):
        recorded.setdefault(exhibition_id, []).append(minutes)
    medians = {i: round(median(values)) for i, values in recorded.items()}

    return build_trip(plan, traveller, museums, all_passes, medians), traveller


@bp.route("/trip")
@auth_required()
def trip():
    """Plan a visit for the logged-in user: pick museums and dates, compare days, get the cost."""
    plan = parse_trip(request.args, date.today())
    action = request.args.get("action", "")
    open_trip = _open_trip()          # the saved trip being edited, if ?trip= names one of yours

    all_museums = db.session.execute(
        db.select(Museum).order_by(Museum.country, Museum.city, Museum.name)
    ).scalars().all()
    known = {m.id for m in all_museums}
    changed = apply_action(plan, action)
    plan.museum_ids = [i for i in plan.museum_ids if i in known]   # a deleted museum drops out

    # Actions change the plan, then redirect to the plan's own address, so the
    # address in the bar is always a clean one.
    if changed:
        return redirect(url_for("museums.trip", **_trip_params(plan, open_trip)))

    view, traveller = _build_view(plan)
    ages = sorted({age_on(traveller.born, plan.start), age_on(traveller.born, plan.end)})

    return render_template(
        "museums/trip.html",
        plan=plan,
        view=view,
        plan_query=urlencode(serialize_trip(plan), doseq=True),
        export_params=serialize_trip(plan),
        traveller=traveller,
        ages="–".join(str(a) for a in ages),
        residence=", ".join(p for p in (traveller.municipality, country_name(traveller.country)) if p),
        max_days=MAX_DAYS,
        suggestions=[m for m in all_museums if m.id not in plan.museum_ids],
        places=sorted({(country_name(m.country), m.city) for m in all_museums}),
        full=len(plan.museum_ids) >= MAX_MUSEUMS,
        max_museums=MAX_MUSEUMS,
        modes=MODES,
        percents=PERCENTS,
        max_travel=MAX_TRAVEL_MINUTES,
        max_breaks=MAX_BREAKS,
        duration_text=duration_text,
        saved_trips=saved_trip_rows(current_user.id, date.today()),
        open_trip=open_trip,
        has_unsaved_changes=open_trip is not None and _stored_plan_query(open_trip) != urlencode(serialize_trip(plan), doseq=True),
    )


def _plan_from_address():
    """The plan of an export address, without museums that no longer exist."""
    plan = parse_trip(request.args, date.today())
    known = set(db.session.execute(db.select(Museum.id)).scalars())
    plan.museum_ids = [i for i in plan.museum_ids if i in known]
    return plan


@bp.route("/trip.ics")
@auth_required()
def trip_calendar():
    view, _ = _build_view(_plan_from_address())
    return Response(
        trip_to_ics(view, datetime.now(timezone.utc)), mimetype="text/calendar",
        headers={"Content-Disposition": "attachment; filename=museum-trip.ics"},
    )


@bp.route("/trip/print")
@auth_required()
def trip_print():
    plan = _plan_from_address()
    view, _ = _build_view(plan)
    return render_template(
        "museums/trip_print.html", plan=plan, view=view,
        back_url=url_for("museums.trip", **serialize_trip(plan)),
    )


def _posted_plan():
    """The plan in a form's hidden "query" field, cleaned by reading it again."""
    args = MultiDict(parse_qsl(request.form.get("query", ""), keep_blank_values=True))
    return parse_trip(args, date.today())


def _stored_plan_query(saved):
    """A saved trip's plan, cleaned the way the planner cleans any plan, so that it
    can be compared with the plan on screen."""
    plan = parse_trip(MultiDict(parse_qsl(saved.query, keep_blank_values=True)), date.today())
    return urlencode(serialize_trip(plan), doseq=True)


def _open_trip():
    """The user's saved trip named by ?trip=<id>; None for a new trip, or for an id
    that is not theirs (treated as no trip at all, so nothing leaks)."""
    trip_id = whole(request.args.get("trip"))
    saved = db.session.get(SavedTrip, trip_id) if trip_id is not None else None
    return saved if saved is not None and saved.user_id == current_user.id else None


def _trip_params(plan, saved=None):
    """The plan's own address, plus which saved trip it is (when it is one)."""
    params = serialize_trip(plan)
    if saved is not None:
        params["trip"] = [str(saved.id)]
    return params


def _free_name(base):
    """`base`, or "base (copy)", "base (copy 2)"... the first the user hasn't used."""
    used = set(db.session.execute(
        db.select(SavedTrip.name).where(SavedTrip.user_id == current_user.id)).scalars())
    for number in range(1, 1000):
        name = f"{base[:70]} (copy{'' if number == 1 else f' {number}'})"
        if name not in used:
            return name
    return base[:70] + " (copy)"


@bp.post("/trip/saved")
@auth_required()
def save_trip():
    """Save the plan under a name. A name already in use is refused: the user
    deletes the old trip or picks another name, nothing is overwritten."""
    plan = _posted_plan()
    name = request.form.get("name", "").strip()[:80]
    saved = None
    if not name or not plan.museum_ids:
        flash("Give the trip a name and add at least one museum.")
    elif db.session.scalar(
            db.select(db.func.count()).select_from(SavedTrip).where(SavedTrip.user_id == current_user.id)
    ) >= MAX_SAVED_TRIPS:
        flash(f"You can keep up to {MAX_SAVED_TRIPS} saved trips. Delete one in My trips to save another.")
    else:
        taken = db.session.execute(
            db.select(SavedTrip.id).where(SavedTrip.user_id == current_user.id, SavedTrip.name == name)
        ).first()
        if taken:
            flash(f"You already have a trip called “{name}”. Delete or rename that trip in My trips, or save this one under another name.")
        else:
            saved = SavedTrip(user_id=current_user.id, name=name,
                              query=urlencode(serialize_trip(plan), doseq=True))
            db.session.add(saved)
            try:
                db.session.commit()
            except IntegrityError:           # the same name saved twice at the same moment
                db.session.rollback()
                saved = None
                flash(f"You already have a trip called “{name}”.")
            else:
                flash(f"Saved “{name}”.")
    # The trip just saved is now the one open on screen; if nothing was saved, the plan stays as it was.
    return redirect(url_for("museums.trip", **_trip_params(plan, saved)))


@bp.post("/trip/saved/<int:trip_id>/update")
@auth_required()
def update_trip(trip_id):
    """Save the plan on screen into the trip that is open, and rename it if its name was
    changed. A new name already in use is refused, and then nothing at all is changed."""
    saved = _own_trip(trip_id)
    plan = _posted_plan()
    name = request.form.get("name", "").strip()[:80] or saved.name
    taken = db.session.execute(
        db.select(SavedTrip.id).where(
            SavedTrip.user_id == current_user.id, SavedTrip.name == name, SavedTrip.id != saved.id)
    ).first()
    if not plan.museum_ids:
        flash("A trip needs at least one museum. Nothing was saved.")
    elif taken:
        flash(f"You already have a trip called “{name}”. Pick another name. Nothing was saved.")
    else:
        saved.name = name
        saved.query = urlencode(serialize_trip(plan), doseq=True)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash(f"You already have a trip called “{name}”. Nothing was saved.")
        else:
            flash(f"Saved the changes to “{name}”.")
    return redirect(url_for("museums.trip", **_trip_params(plan, saved)))


@bp.post("/trip/saved/<int:trip_id>/copy")
@auth_required()
def copy_trip(trip_id):
    """Save the plan on screen as a new trip next to the one that is open (which stays as it was)."""
    original = _own_trip(trip_id)
    plan = _posted_plan()
    count = db.session.scalar(
        db.select(db.func.count()).select_from(SavedTrip).where(SavedTrip.user_id == current_user.id))
    if not plan.museum_ids:
        flash("A trip needs at least one museum. Nothing was saved.")
        return redirect(url_for("museums.trip", **_trip_params(plan, original)))
    if count >= MAX_SAVED_TRIPS:
        flash(f"You can keep up to {MAX_SAVED_TRIPS} saved trips. Delete one to save another.")
        return redirect(url_for("museums.trip", **_trip_params(plan, original)))
    # Never an existing name, so nothing is overwritten; the user can rename the copy.
    copy = SavedTrip(user_id=current_user.id, name=_free_name(original.name),
                     query=urlencode(serialize_trip(plan), doseq=True))
    db.session.add(copy)
    db.session.commit()
    flash(f"Saved as “{copy.name}”. “{original.name}” is as it was.")
    return redirect(url_for("museums.trip", **_trip_params(plan, copy)))


@bp.route("/trips")
@auth_required()
def my_trips():
    """Saved trips now sit on top of the planner."""
    return redirect(url_for("museums.trip"))


def _own_trip(trip_id):
    saved = db.session.get(SavedTrip, trip_id)
    if saved is None or saved.user_id != current_user.id:      # not yours: as if not there
        abort(404)
    return saved


def _back_to_trips():
    """The page the rename or delete was made from: /me or the planner."""
    if request.form.get("back") == "me":
        return redirect(url_for("users.me") + "#my-trips")
    return redirect(url_for("museums.trip"))


@bp.post("/trip/saved/<int:trip_id>/rename")
@auth_required()
def rename_trip(trip_id):
    saved = _own_trip(trip_id)
    name = request.form.get("name", "").strip()[:80]
    taken = db.session.execute(
        db.select(SavedTrip.id).where(
            SavedTrip.user_id == current_user.id, SavedTrip.name == name, SavedTrip.id != saved.id)
    ).first()
    if not name:
        flash("A trip needs a name.")
    elif taken:
        flash(f"You already have a trip called “{name}”. Pick another name.")
    else:
        saved.name = name
        db.session.commit()
        flash(f"Renamed to “{name}”.")
    return _back_to_trips()


@bp.post("/trip/saved/<int:trip_id>/delete")
@auth_required()
def delete_trip(trip_id):
    saved = _own_trip(trip_id)
    name = saved.name
    db.session.delete(saved)
    db.session.commit()
    flash(f"Deleted “{name}”.")
    return _back_to_trips()


# --- Your visits, review and wishlist --------------------------------------------------

@bp.app_context_processor
def _today():
    return {"today_iso": date.today().isoformat()}


@bp.app_template_global()
def page_url(number, param="page", anchor=""):
    """This same page, with ?<param>=<number> and every other query value kept.
    A template global (not a context value) so imported macros can call it too."""
    args = request.args.to_dict(flat=False)
    args[param] = [number]
    values = {**(request.view_args or {}), **args}
    return url_for(request.endpoint, _anchor=anchor or None, **values)


def _viewer_id():
    return current_user.id if current_user.is_authenticated else None


def _activity(kind, subject_id):
    return tracking.activity(kind, current_user.id, subject_id) if current_user.is_authenticated else None


def _add_tracking_routes(kind, prefix, model):
    """/museums/<id>/log etc. and /exhibitions/<id>/log etc., one view each."""
    def back(subject_id):
        return redirect(url_for(f"museums.{kind.name}", **{f"{kind.name}_id": subject_id}) + "#your-activity")

    def log(subject_id):
        db.get_or_404(model, subject_id)
        ok, message = tracking.save(kind, current_user.id, subject_id, request.form, date.today())
        flash(message)
        return back(subject_id)

    def delete_visit(subject_id, visit_id):
        if not tracking.delete_visit(kind, current_user.id, visit_id):
            abort(404)
        flash("Visit removed.")
        return back(subject_id)

    def delete_review(subject_id):
        flash("Review deleted." if tracking.delete_review(kind, current_user.id, subject_id)
              else "You have no review to delete.")
        return back(subject_id)

    def wishlist(subject_id):
        subject = db.get_or_404(model, subject_id)
        wished = request.form.get("action") == "add"
        if wished and kind is tracking.EXHIBITION and is_archived(subject, date.today()):
            flash("This exhibition has ended, so it can't go on your wishlist.")
        else:
            tracking.set_wished(kind, current_user.id, subject_id, wished)
            flash("Added to your wishlist." if wished else "Removed from your wishlist.")
        return back(subject_id)

    converter = "museum" if kind is tracking.MUSEUM else "int"
    base = f"/{prefix}/<{converter}:subject_id>"
    for path, name, view in ((f"{base}/log", "log", log),
                             (f"{base}/visits/<int:visit_id>/delete", "delete_visit", delete_visit),
                             (f"{base}/review/delete", "delete_review", delete_review),
                             (f"{base}/wishlist", "wishlist", wishlist)):
        bp.add_url_rule(path, f"{kind.name}_{name}", auth_required()(view), methods=["POST"])


_add_tracking_routes(tracking.MUSEUM, "museums", Museum)
_add_tracking_routes(tracking.EXHIBITION, "exhibitions", Exhibition)
