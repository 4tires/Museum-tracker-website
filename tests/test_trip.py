"""Scheduling rules of the trip planner. Plain objects only: no database.

    python -m pytest
"""

import importlib
from datetime import date, datetime, time
from decimal import Decimal
from urllib.parse import urlencode

from werkzeug.datastructures import MultiDict

from app.models import (
    EntryPolicy, Exhibition, Museum, OpeningHours, Ticket, Validity,
)
from app.museums.trip_export import trip_to_ics

# `from app.museums import trip` would give the route function of the same name.
trips = importlib.import_module("app.museums.trip")

TUESDAY, WEDNESDAY = date(2026, 12, 8), date(2026, 12, 9)
TRAVELLER = trips.Traveller(born=date(1990, 1, 1), student=False, country="PT", municipality="Lisbon")


def museum(mid, city="Lisbon", minutes=60, opens=9, closes=19, prices=None, at=None):
    """A museum with one exhibition, open every day. `prices`: weekday -> ticket
    price (default: 10 every day)."""
    result = Museum(id=mid, name=f"M{mid}", city=city, country="PT", address=f"Street {mid}",
                    latitude=at[0] if at else None, longitude=at[1] if at else None)
    exhibition = Exhibition(id=mid, name="Collection", is_permanent=True, typical_duration_minutes=minutes)
    result.exhibitions = [exhibition]
    result.opening_hours = [
        OpeningHours(id=mid * 10 + weekday, weekday=weekday, start_time=time(opens), end_time=time(closes),
                     is_closed=False, is_special=False, holidays=False)
        for weekday in range(7)
    ]
    for i, (weekday, price) in enumerate((prices or {None: 10}).items()):
        result.tickets.append(Ticket(
            id=mid * 100 + i, label=f"Entry {i}", price=Decimal(price), currency="EUR", weekday=weekday,
            holidays=False, entry_policy=EntryPolicy.anytime, validity=Validity.single_entry,
            exhibitions=[exhibition],
        ))
    return result


def build(museums, start=TUESDAY, end=TUESDAY, **settings):
    plan = trips.TripInput(start, end, museum_ids=[m.id for m in museums], **settings)
    return trips.build_trip(plan, TRAVELLER, museums, []), plan


def times(view):
    return [(r.entry_text, r.exit_text) for r in view.museums]


def test_next_visit_waits_for_travel():
    view, _ = build([museum(1), museum(2)], travels={(1, 2): 20})
    assert times(view) == [("09:00", "10:00"), ("10:20", "11:20")]


def test_travel_comes_after_a_break():
    view, _ = build([museum(1, minutes=240), museum(2, minutes=120)], travels={(1, 2): 20},
                    breaks={TUESDAY: [trips.Break(13 * 60, 60, "Lunch")]})
    assert times(view)[1] == ("14:20", "16:20")
    assert not view.museums[1].time_notes


def test_arrival_set_too_soon_after_a_break_is_warned():
    view, _ = build([museum(1, minutes=240), museum(2)], travels={(1, 2): 20}, entries={2: 14 * 60},
                    breaks={TUESDAY: [trips.Break(13 * 60, 60, "Lunch")]})
    assert "No time for the 20 min of travel" in view.museums[1].time_notes[0]


def test_visit_is_cut_at_closing_time():
    view, _ = build([museum(1, minutes=240, opens=10, closes=12)])
    assert times(view) == [("10:00", "12:00")]
    assert "shortened" in view.museums[0].time_notes[0]


def test_free_time_leaves_out_travel_and_breaks():
    view, _ = build([museum(1), museum(2)], travels={(1, 2): 30}, entries={2: 14 * 60},
                    breaks={TUESDAY: [trips.Break(12 * 60, 60)]})
    assert view.museums[1].free == 14 * 60 - 10 * 60 - 30 - 60


def test_other_cities_get_other_days():
    view, _ = build([museum(1), museum(2, city="Porto")], end=WEDNESDAY)
    assert {r.day for r in view.museums} == {TUESDAY, WEDNESDAY}


def test_a_set_travel_time_lets_cities_share_a_day():
    view, _ = build([museum(1), museum(2, city="Porto")], end=WEDNESDAY, travels={(1, 2): 180})
    assert [r.day for r in view.museums] == [TUESDAY, TUESDAY]
    assert not view.museums[1].time_notes


def test_a_pricier_day_beats_sharing_one_between_cities():
    cheap_tuesday = {TUESDAY.weekday(): 5, WEDNESDAY.weekday(): 8}
    view, _ = build([museum(1, prices=cheap_tuesday), museum(2, city="Porto", prices=cheap_tuesday)],
                    end=WEDNESDAY)
    assert {r.day for r in view.museums} == {TUESDAY, WEDNESDAY}
    assert any("keep cities apart" in n for r in view.museums for n in r.notes)


def test_cities_forced_onto_one_day_are_warned():
    view, _ = build([museum(1), museum(2, city="Porto")])
    assert "set the real travel time" in view.museums[1].time_notes[0]


BAIRRO = (38.7139, -9.1394)
NEARBY = (38.7110, -9.1330)        # a few hundred metres from BAIRRO
BELEM = (38.6979, -9.2064)         # about 6 km from BAIRRO


def test_museums_too_far_to_walk_are_warned_but_share_a_day():
    view, _ = build([museum(1, at=BAIRRO), museum(2, at=BELEM)], end=WEDNESDAY)
    assert [r.day for r in view.museums] == [TUESDAY, TUESDAY]
    assert "about 6 km from here" in view.museums[1].time_notes[0]


def test_near_museums_and_museums_without_coordinates_are_not_warned():
    view, _ = build([museum(1, at=BAIRRO), museum(2, at=NEARBY), museum(3)])
    assert not any(r.time_notes for r in view.museums)


def test_a_set_travel_time_silences_the_distance_warning():
    view, _ = build([museum(1, at=BAIRRO), museum(2, at=BELEM)], travels={(1, 2): 25})
    assert not view.museums[1].time_notes


def test_a_long_walk_is_noted_and_a_short_one_is_not():
    view, _ = build([museum(1, at=BAIRRO), museum(2, at=NEARBY)], walking={(1, 2): 35})
    assert "35 min on foot" in view.museums[1].time_notes[0]
    view, _ = build([museum(1, at=BAIRRO), museum(2, at=NEARBY)], walking={(1, 2): 12})
    assert not view.museums[1].time_notes
    view, _ = build([museum(1, at=BAIRRO), museum(2, at=NEARBY)], walking={(1, 2): 35}, travels={(1, 2): 35})
    assert not view.museums[1].time_notes          # the user's own time is not second-guessed


def test_better_order_is_suggested_and_can_be_applied():
    # The second museum closes early, so it has to come first.
    museums = [museum(1, minutes=180), museum(2, minutes=120, closes=11)]
    view, plan = build(museums)
    better = view.itinerary[0].better
    assert better.ids == [2, 1]

    assert trips.apply_action(plan, f"order:{TUESDAY.isoformat()}:2,1")
    assert plan.museum_ids == [2, 1]


def test_no_suggestion_when_the_order_is_fine():
    view, _ = build([museum(1), museum(2)])
    assert view.itinerary[0].better is None


def test_up_and_down_trade_places_across_other_days():
    plan = trips.TripInput(TUESDAY, WEDNESDAY, museum_ids=[1, 2, 3])
    assert trips.apply_action(plan, "down:1:3")
    assert plan.museum_ids == [3, 2, 1]


def test_every_date_is_listed_and_keeps_its_breaks():
    view, _ = build([], end=WEDNESDAY, breaks={WEDNESDAY: [trips.Break(13 * 60, 60, "Lunch")]})
    assert [d.date for d in view.itinerary] == [TUESDAY, WEDNESDAY]
    assert view.itinerary[1].breaks[0].name == "Lunch"


def test_breaks_survive_the_address():
    plan = trips.TripInput(TUESDAY, TUESDAY, breaks={TUESDAY: [trips.Break(13 * 60, 45, "")]})
    query = urlencode(trips.serialize_trip(plan), doseq=True)
    pairs = [part.split("=", 1) for part in query.split("&")]
    assert trips.parse_trip(MultiDict(pairs), TUESDAY).breaks == plan.breaks


def test_calendar_has_visits_and_breaks():
    view, _ = build([museum(1)], breaks={TUESDAY: [trips.Break(13 * 60, 60, "Lunch, then; coffee")]})
    text = trip_to_ics(view, datetime(2026, 12, 1, 12, 0))
    assert text.count("BEGIN:VEVENT") == 2
    assert "DTSTART:20261208T090000\r\n" in text
    assert "SUMMARY:Lunch\\, then\\; coffee\r\n" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))


def test_move_to_an_earlier_day_as_its_last_visit():
    plan = trips.TripInput(TUESDAY, WEDNESDAY, museum_ids=[1, 2, 3],
                           days={1: TUESDAY, 2: WEDNESDAY, 3: TUESDAY}, entries={2: 600}, picks={2: 200})
    assert trips.apply_action(plan, f"move:2:{TUESDAY}:last")
    assert plan.museum_ids == [1, 3, 2] and plan.days[2] == TUESDAY
    assert 2 not in plan.entries and 2 not in plan.picks


def test_move_to_a_later_day_as_its_first_visit():
    plan = trips.TripInput(TUESDAY, WEDNESDAY, museum_ids=[1, 2, 3],
                           days={1: TUESDAY, 2: TUESDAY, 3: WEDNESDAY})
    assert trips.apply_action(plan, f"move:2:{WEDNESDAY}:first")
    assert plan.museum_ids == [2, 1, 3] and plan.days[2] == WEDNESDAY


def test_bad_moves_change_nothing():
    for action in ("move:1:2030-01-01:first", "move:9:2026-12-09:first", "move:1:2026-12-09:middle", "move:1"):
        plan = trips.TripInput(TUESDAY, WEDNESDAY, museum_ids=[1, 2])
        assert not trips.apply_action(plan, action)
        assert plan.museum_ids == [1, 2] and not plan.days


def test_five_minutes_of_travel_can_be_set_over_a_walking_time():
    plan = trips.parse_trip(MultiDict([("m", "1"), ("m", "2"), ("travel_1_2", "5")]), TUESDAY)
    assert plan.travels == {(1, 2): 5}
    plan.walking = {(1, 2): 17}
    assert trips._travel(plan, 1, 2) == 5
    assert trips.serialize_trip(plan)["travel_1_2"] == ["5"]
