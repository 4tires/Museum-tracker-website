"""Helpers for yearly date periods (month/day to month/day, no wrapping).

A period like "1 Apr – 31 Aug" is stored as four columns on the row
(month_from, day_from, month_to, day_to) and repeats every year. A row with all
four empty is "year-round". These helpers are shared by anything that groups
rows by period: opening hours today, ticket prices later.
"""

from calendar import monthrange
from datetime import date

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
FULL_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]

def age_on(born: date, day: date) -> int:
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def in_period(row, day: date) -> bool:
    """Is the date inside the row's yearly period? (No period = always.)"""
    if row.month_from is None:
        return True
    return (row.month_from, row.day_from or 1) <= (day.month, day.day) <= (row.month_to, row.day_to or 31)


def nth_weekday(day: date) -> tuple[int, bool]:
    """(which one of its weekday in the month, is it the last one)."""
    return (day.day - 1) // 7 + 1, day.day + 7 > monthrange(day.year, day.month)[1]


def matches_week_of_month(week_of_month, day: date) -> bool:
    if week_of_month is None:
        return True
    nth, is_last = nth_weekday(day)
    return week_of_month == nth or (week_of_month == -1 and is_last)


def period_of(row) -> tuple:
    """The row's period as a hashable key: (month_from, day_from, month_to, day_to)."""
    return (row.month_from, row.day_from, row.month_to, row.day_to)


def period_text(month_from, day_from, month_to, day_to, full_month: bool = False) -> str:
    """'1 Apr – 31 Aug', 'Feb – Mar', 'Feb', or '' for a year-round row.

    With full_month=True the month names are spelled out ('1 April – 31 August').
    """
    names = FULL_MONTHS if full_month else MONTHS
    if month_from is None or month_to is None:
        return ""                                    # year-round
    if day_from is None or day_to is None:
        if month_from == month_to:
            return names[month_from - 1]             # "Feb"
        return f"{names[month_from - 1]} – {names[month_to - 1]}"
    return f"{day_from} {names[month_from - 1]} – {day_to} {names[month_to - 1]}"


def period_sort_key(period: tuple):
    """Year-round first, then by start date through the year, then by end date.

    Tuples containing None can't be compared with tuples containing numbers,
    so None is turned into a flag plus zeros.
    """
    month_from, day_from, month_to, day_to = period
    return (
        month_from is not None, # False when the period is all year / True when the period is seasonal 
        month_from or 0,
        day_from or 0,
        month_to or 0,
        day_to or 0)


def _day_of_year(month: int, day: int) -> int:
    """Day of a non-leap year (1-365); a day past the end of the month counts as its last day."""
    return date(2023, month, min(day, monthrange(2023, month)[1])).timetuple().tm_yday


def covers_whole_year(periods) -> bool:
    """True when the (seasonal) periods together cover every day of the year.

    A period without days covers its months completely ("Feb - Mar"). Periods
    may overlap. A year-round period covers everything; an empty list nothing.
    """
    covered = set()
    for month_from, day_from, month_to, day_to in periods:
        if month_from is None or month_to is None:
            return True
        covered.update(range(_day_of_year(month_from, day_from or 1),
                             _day_of_year(month_to, day_to or 31) + 1))
    return len(covered) == 365
