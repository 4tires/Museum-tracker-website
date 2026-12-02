from datetime import date

from flask import Blueprint, render_template
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import Museum, MuseumPass, Ticket, Exhibition, Audioguide, GuidedVisit, OpeningHours
from .exhibitions import split_exhibitions, is_archived
from .hours import build_museum_hours, build_opening_hours
from .passes import build_pass_museums, build_pass_prices, price_range_text
from .tickets import build_tickets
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
    stmt = db.select(MuseumPass).order_by(MuseumPass.name).options(selectinload(MuseumPass.prices))
    pass_list = db.session.execute(stmt).scalars().all()
    # How many museums have a ticket linked to each pass.
    museum_counts = dict(db.session.execute(
        db.select(Ticket.pass_id, db.func.count(db.distinct(Ticket.museum_id)))
        .where(Ticket.pass_id.is_not(None))
        .group_by(Ticket.pass_id)
    ).all())
    rows = [
        {"pass": p, "prices": price_range_text(p.prices), "museums": museum_counts.get(p.id, 0)}
        for p in pass_list
    ]
    return render_template("museums/museum_pass_list.html", passes=rows)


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
