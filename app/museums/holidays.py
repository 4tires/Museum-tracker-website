"""Holidays whose date moves every year (most follow Easter).

Only the key is stored on a row (OpeningHours.movable_holiday = "easter_sunday");
no dates are stored. The page shows the name from this list.

To add a holiday: add a line below. The order is the order through the year,
used to sort them on the page and in the admin. There is no database
constraint on the keys, so no migration is needed. Don't rename or remove a
key that rows already use.
"""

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

_ORDER = {key: i for i, key in enumerate(MOVABLE_HOLIDAYS)}


def holiday_name(key: str) -> str:
    # An unknown key (typo in the database) still shows something instead of crashing.
    return MOVABLE_HOLIDAYS.get(key, key)


def holiday_order(key: str) -> int:
    return _ORDER.get(key, len(_ORDER))
