from datetime import date

from flask import Blueprint, redirect, render_template, request, url_for
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import Museum, MuseumPass, Ticket, Exhibition, Audioguide, GuidedVisit, OpeningHours
from .exhibitions import split_exhibitions, is_archived
from .hours import build_museum_hours, build_opening_hours
from .passes import (
    MAX_COMPARE, MuseumRef, SORTS, build_pass_comparison, build_pass_list,
    build_pass_museums, build_pass_prices,
)
from .tickets import build_tickets
from .trip import MAX_TRAVELLERS, MAX_MUSEUMS, apply_action, build_trip, parse_trip, serialize_trip
from .visitor_info import build_audioguides, build_guided_visits, duration_text


bp = Blueprint("museums", __name__)

@bp.route("/")
def index():
    return render_template("museums/index.html")


@bp.route("/museums")
def museums():
    # TODO: list museums (add search/filter by city, country, category later)
    stmt = db.select(Museum).order_by(Museum.name)
    museum_list = db.session.execute(stmt).scalars().all()
    return render_template("museums/museum_list.html", museums=museum_list)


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
        db.select(Ticket.pass_id, Museum.id, Museum.name, Museum.city, Museum.country)
        .join(Museum, Museum.id == Ticket.museum_id)
        .where(Ticket.pass_id.is_not(None), Ticket.exhibitions.any(current))
        .distinct()
    ).all()
    for pass_id, museum_id, name, city, country in found:
        museums_by_pass.setdefault(pass_id, []).append(MuseumRef(museum_id, name, city, country))

    view = build_pass_list(
        pass_list, museums_by_pass,
        q=request.args.get("q", "").strip(),
        transport=request.args.get("transport") == "1",
        duration=request.args.get("duration", ""),
        place=request.args.get("place", ""),
        sort=request.args.get("sort", "name"),
    )
    return render_template("museums/museum_pass_list.html", view=view, sorts=SORTS, max_compare=MAX_COMPARE)


@bp.route("/passes/compare")
def pass_compare():
    ids = []
    for raw in request.args.getlist("ids"):
        if raw.isdigit() and int(raw) not in ids:
            ids.append(int(raw))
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


# TODO: museum detail page, e.g. /museums/<slug>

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


@bp.route("/museums/<int:museum_id>")
def museum(museum_id):
    museum = _load_museum(museum_id)
    today = date.today()
    hours = build_museum_hours(museum.opening_hours, museum.exhibitions, today)
    exhibitions = split_exhibitions(museum.exhibitions, today)
    tickets = build_tickets(museum.tickets, museum.exhibitions, today)
    audioguides = build_audioguides(museum.audioguides)
    guided_visits = build_guided_visits(museum.guided_visits, today)
    return render_template(
        "museums/museum.html",
        museum=museum,
        hours=hours,
        exhibitions=exhibitions,
        tickets=tickets,
        audioguides=audioguides,
        guided_visits=guided_visits,
    )


@bp.route("/museums/<int:museum_id>/archive")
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
    # This space's own hours (rows linked to it). Empty = it follows the museum's hours.
    hours = build_opening_hours(exhibition.opening_hours)
    return render_template(
        "museums/exhibition.html",
        exhibition=exhibition,
        museum=exhibition.museum,
        archived=archived,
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


@bp.route("/trip")
def trip():
    """Plan a visit: pick museums, say who is going and when, get the tickets and the cost."""
    plan = parse_trip(request.args)

    # The add / remove / update buttons change the plan, then redirect to the
    # plan's own address, so the address in the bar is always a clean, shareable one.
    action = request.args.get("action", "")
    if action:
        add_id = request.args.get("add_museum", type=int)
        if add_id is not None and db.session.get(Museum, add_id) is None:
            add_id = None
        if apply_action(plan, action, add_id):
            return redirect(url_for("museums.trip", **serialize_trip(plan)))

    museums = []
    if plan.museum_ids:
        found = db.session.execute(
            db.select(Museum)
            .where(Museum.id.in_(plan.museum_ids))
            .options(
                selectinload(Museum.exhibitions),
                selectinload(Museum.tickets).selectinload(Ticket.exhibitions),
                selectinload(Museum.tickets).selectinload(Ticket.museum_pass),
                selectinload(Museum.opening_hours).selectinload(OpeningHours.exhibitions),
            )
        ).scalars().all()
        by_id = {m.id: m for m in found}
        plan.museum_ids = [i for i in plan.museum_ids if i in by_id]   # a deleted museum drops out
        museums = [by_id[i] for i in plan.museum_ids]

    all_passes = db.session.execute(
        db.select(MuseumPass).order_by(MuseumPass.name).options(selectinload(MuseumPass.prices))
    ).scalars().all()
    view = build_trip(plan, museums, all_passes, date.today()) if museums else None

    # What the form offers.
    all_museums = db.session.execute(db.select(Museum).order_by(Museum.city, Museum.name)).scalars().all()
    available = {}
    for m in all_museums:
        if m.id not in plan.museum_ids:
            available.setdefault(m.city, []).append(m)
    countries = sorted(set(db.session.execute(
        db.select(Ticket.resident_country).where(Ticket.resident_country.is_not(None)).distinct()
    ).scalars().all()))
    municipalities = sorted(set(db.session.execute(
        db.select(Ticket.resident_municipality).where(Ticket.resident_municipality.is_not(None)).distinct()
    ).scalars().all()))

    return render_template(
        "museums/trip.html",
        plan=plan,
        view=view,
        available=available,
        countries=countries,
        municipalities=municipalities,
        all_passes=all_passes,
        max_travellers=MAX_TRAVELLERS,
        max_museums=MAX_MUSEUMS,
    )
