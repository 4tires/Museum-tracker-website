"""Holiday names and dates. Dates are worked out when needed, never stored.

Two things on a row refer to holidays:
    OpeningHours.movable_holiday   a holiday that follows Easter ("easter_sunday")
    .holidays                      "on public holidays": the national public
                                   holidays of the museum's country, from the
                                   `holidays` package (municipal ones not included)

To add a movable holiday: add a line below and its distance from Easter in
EASTER_OFFSETS. The order is the order through the year,
used to sort them on the page and in the admin. There is no database
constraint on the keys, so no migration is needed. Don't rename or remove a
key that rows already use.
"""

from datetime import date, timedelta
from functools import lru_cache

import holidays as holiday_calendars
from dateutil.easter import EASTER_ORTHODOX, EASTER_WESTERN, easter

MOVABLE_HOLIDAYS = {
    "carnival": "Carnival",
    "ash_wednesday": "Ash Wednesday",
    "holy_thursday": "Holy Thursday",
    "good_friday": "Good Friday",
    "holy_saturday": "Holy Saturday",
    "easter_sunday": "Easter Sunday",
    "easter_monday": "Easter Monday",
    "ascension_day": "Ascension Day",
    "pentecost_sunday": "Pentecost Sunday",
    "whit_monday": "Whit Monday",
    "corpus_christi": "Corpus Christi",
}

# Days after Easter Sunday (negative = before).
EASTER_OFFSETS = {
    "carnival": -47,
    "ash_wednesday": -46,
    "holy_thursday": -3,
    "good_friday": -2,
    "holy_saturday": -1,
    "easter_sunday": 0,
    "easter_monday": 1,
    "ascension_day": 39,
    "pentecost_sunday": 49,
    "whit_monday": 50,
    "corpus_christi": 60,
}

# Countries whose holidays follow the Orthodox Easter.
ORTHODOX_EASTER = frozenset({"BG", "CY", "GE", "GR", "MD", "ME", "MK", "RO", "RS", "UA"})

_ORDER = {key: i for i, key in enumerate(MOVABLE_HOLIDAYS)}


def holiday_name(key: str) -> str:
    # An unknown key (typo in the database) still shows something instead of crashing.
    return MOVABLE_HOLIDAYS.get(key, key)


def holiday_order(key: str) -> int:
    return _ORDER.get(key, len(_ORDER))


def movable_date(key: str, year: int, country: str | None) -> date | None:
    """The date of a movable holiday that year, or None for an unknown key."""
    offset = EASTER_OFFSETS.get(key)
    if offset is None:
        return None
    method = EASTER_ORTHODOX if country in ORTHODOX_EASTER else EASTER_WESTERN
    return easter(year, method) + timedelta(days=offset)


@lru_cache(maxsize=64)
def _calendar(country: str, year: int):
    try:
        return holiday_calendars.country_holidays(country, years=year, language="en_US")
    except NotImplementedError:      # the package has no calendar for this country
        return {}


def public_holiday_name(country: str | None, day: date) -> str:
    """The public holiday's name, or "" when the day isn't one (or the country is unknown)."""
    if not country:
        return ""
    return _calendar(country, day.year).get(day, "")
