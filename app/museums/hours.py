"""Display logic for a museum's opening hours.

The database stores one flat list of OpeningHours rows. The museum page shows
three different things, so this module sorts the rows into three groups:

    regular   -> a weekday and times, optionally limited to a yearly period
                 (e.g. 1 Apr – 31 Aug), and nothing else: no specific date,
                 holiday or Nth-week rule, and not flagged is_special. Rows are
                 grouped by period, and each period becomes one Mon-Sun table
                 (one button on the page). A plain "closed every Monday" row
                 also lives here and shows as "Closed".
    closures  -> is_closed = True plus any other qualifier. e.g. 25 Dec, public
                 holidays, Easter Sunday, "closed 1 Feb – 15 Feb every year".
    special   -> everything else: open-hours overrides such as "first Thursday
                 of the month, open until 22:00", or a weekly row flagged
                 is_special ("Late Thursday").

Every row lands in exactly one group, so nothing is silently dropped.
There is no date logic: rows stay on the page until they are changed or
deleted in the database, and periods never wrap the new year (a winter
schedule that crosses 1 Jan is stored as two periods).

Spaces with their own hours (e.g. the church of Mosteiro dos Jerónimos) work
like tickets: a row linked to exhibitions through opening_hours_exhibition
applies to those spaces only, and a row with no links is the whole museum.
build_museum_hours() keeps the museum-wide rows as they are, then groups the
linked rows by their exact set of current exhibitions; each set gets its own
block on the page, built with build_opening_hours() like the museum's.
"""

from dataclasses import dataclass, field
from datetime import date, time
from typing import Iterable, Optional
from .exhibitions import exhibition_sort_key, is_archived, set_title
from .holidays import holiday_name, holiday_order, movable_date, public_holiday_name
from .periods import (
    FULL_MONTHS, MONTHS, covers_whole_year, in_period, matches_week_of_month,
    period_of, period_sort_key, period_text,
)

YEAR_ROUND = (None, None, None, None)

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
ORDINALS = {1: "First", 2: "Second", 3: "Third", 4: "Fourth", 5: "Fifth", -1: "Last"}


# --- What the template receives -------------------------------------------

@dataclass
class Slot:
    hours: str        # "10:00–18:00", or "Closed"
    last_entry: str   # "17:30", or "" if none
    notes: str = ""   # shown as a "?" tooltip


@dataclass
class DayHours:
    day: str
    slots: list[Slot]  # one per opening period of the day (a lunch break gives two); [] = "not listed"


@dataclass
class Schedule:
    title: str            # button label: "1 Apr – 31 Aug", or "All year"
    is_year_round: bool
    days: list[DayHours]  # always seven, Monday to Sunday


@dataclass
class SpecialRow:
    label: str        # "Late Thursday" or ""
    when: str         # "First Thursday of the month"
    period: str       # "1 Apr – 31 Aug" or ""
    hours: str        # "10:00–22:00"
    last_entry: str   # "21:30" or ""
    notes: str


@dataclass
class Closure:
    when: str         # "25 Dec", "1 Feb – 15 Feb", "Public holidays"
    label: str
    notes: str


@dataclass
class OpeningHoursView:
    regular: list[Schedule] = field(default_factory=list)
    special: list[SpecialRow] = field(default_factory=list)
    closures: list[Closure] = field(default_factory=list)

    @property
    def has_regular(self) -> bool:
        return any(d.slots for s in self.regular for d in s.days)

    @property
    def is_empty(self) -> bool:
        return not (self.has_regular or self.special or self.closures)


# --- Formatting helpers ----------------------------------------------------

def _fmt_hours(h) -> tuple[str, str]:
    # Always returns (hours, last_entry), so callers can unpack it safely.
    if h.is_closed:
        return "Closed", ""
    # A time is None only for a row the admin is previewing with a typo in it.
    start, end = (f"{t:%H:%M}" if t else "?" for t in (h.start_time, h.end_time))
    hours = f"{start}–{end}"
    last_entry = f"{h.last_entry:%H:%M}" if h.last_entry else ""
    return hours, last_entry


def _recurrence(h, full_month: bool = False) -> Optional[str]:
    """Which recurring pattern a row follows (without its period), or None."""
    # getattr: guided visits share this helper but have no movable holidays.
    movable = getattr(h, "movable_holiday", None)
    if movable:
        return holiday_name(movable)              # "Easter Sunday"
    if h.holidays:
        return "Public holidays"
    if h.month and h.day:
        names = FULL_MONTHS if full_month else MONTHS
        return f"{h.day} {names[h.month - 1]}"
    if h.weekday is not None and h.week_of_month:
        return f"{ORDINALS[h.week_of_month]} {WEEKDAYS[h.weekday]} of the month"
    if h.weekday is not None:
        return f"Every {WEEKDAYS[h.weekday]}"
    return None


def rule_text(h) -> str:
    return _recurrence(h) or "Special schedule"


def closure_when(h) -> str:
    # Closures spell the month out in full ("25 December"); other places keep "Dec".
    parts = [p for p in (_recurrence(h, full_month=True),
                         period_text(*period_of(h), full_month=True)) if p]
    return " · ".join(parts) or "Closed"


# --- Classification and sorting --------------------------------------------

def _is_weekly_schedule(h) -> bool:
    """A weekday, optionally within a yearly period, and nothing else."""
    return (
        h.weekday is not None
        and h.week_of_month is None
        and h.month is None
        and h.day is None
        and not h.holidays
        and not getattr(h, "movable_holiday", None)
    )


def _start(h) -> time:
    # start_time is NULL on closed rows; time.min (00:00) keeps sorting from crashing.
    return h.start_time or time.min


def _special_sort_key(h):
    return (
        h.weekday if h.weekday is not None else 9,
        h.week_of_month or 0,
        period_sort_key(period_of(h)),
        _start(h),
    )


def _closure_sort_key(h):
    # Calendar order: annual date or period start; then movable holidays (their
    # dates change every year, so in the order of MOVABLE_HOLIDAYS); public holidays and the rest last.
    if h.month and h.day:
        return (0, h.month, h.day)
    if h.month_from:
        return (0, h.month_from, h.day_from or 0)
    movable = getattr(h, "movable_holiday", None)
    if movable:
        return (1, holiday_order(movable), 0)
    return (2, 0, 0)


# --- Entry point -----------------------------------------------------------

def build_opening_hours(rows: Iterable) -> OpeningHoursView:
    # Sort OpeningHours rows into regular / special / closures for display.
    by_period: dict[tuple, dict[int, list]] = {}
    special_rows, closure_rows = [], []

    for h in rows:
        if h.is_closed and not _is_weekly_schedule(h):
            closure_rows.append(h)
        elif _is_weekly_schedule(h) and not h.is_special:
            days = by_period.setdefault(period_of(h), {i: [] for i in range(7)})
            days[h.weekday].append(h)
        else:
            special_rows.append(h)

    # A year-round weekday row applies in every season. So each seasonal table
    # also gets the year-round days it has no rows of its own for (a museum
    # closed every Monday all year shows "Closed" on Monday in every season).
    year_round_days = by_period.get(YEAR_ROUND)
    seasons = [p for p in by_period if p != YEAR_ROUND]
    if year_round_days and seasons:
        for period in seasons:
            for i in range(7):
                if not by_period[period][i]:
                    by_period[period][i] = year_round_days[i]
        # The year-round table only stays for the part of the year the seasons leave open.
        if covers_whole_year(seasons):
            del by_period[YEAR_ROUND]

    regular = []
    for period in sorted(by_period, key=period_sort_key):
        year_round = period == YEAR_ROUND
        if year_round:
            title = "Rest of the year" if seasons else "All year"
        else:
            title = period_text(*period)
        regular.append(Schedule(
            title=title,
            is_year_round=year_round,
            days=[
                DayHours(WEEKDAYS[i], [Slot(*_fmt_hours(h), notes=h.notes or "") for h in sorted(by_period[period][i], key=_start)])
                for i in range(7)
            ],
        ))

    special = []
    for h in sorted(special_rows, key=_special_sort_key):
        hours, last_entry = _fmt_hours(h)
        special.append(SpecialRow(
            label=h.label or "",
            when=rule_text(h),
            period=period_text(*period_of(h)),
            hours=hours,
            last_entry=last_entry,
            notes=h.notes or "",
        ))

    closures = [
        Closure(when=closure_when(h), label=h.label or "", notes=h.notes or "")
        for h in sorted(closure_rows, key=_closure_sort_key)
    ]
    return OpeningHoursView(regular=regular, special=special, closures=closures)


# --- Spaces with their own hours -------------------------------------------

@dataclass
class SpaceHours:
    title: str             # "Church", "Church + Cloister", like the ticket columns
    exhibitions: list      # the current Exhibition objects of the set, for links
    hours: OpeningHoursView


@dataclass
class MuseumHours:
    museum: OpeningHoursView                               # rows with no exhibition links
    spaces: list[SpaceHours] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return self.museum.is_empty and not self.spaces


def build_museum_hours(rows: Iterable, exhibitions: Iterable, today) -> MuseumHours:
    """Split a museum's rows into the museum-wide hours and one block per set of spaces.

    `exhibitions` is the museum's full list; archived ones are dropped here, the
    same way the ticket grid does it. A row linked only to archived exhibitions
    is hidden (it isn't the whole museum's, and its space is gone).
    """
    current = sorted((e for e in exhibitions if not is_archived(e, today)), key=exhibition_sort_key)
    position = {e.id: i for i, e in enumerate(current)}

    museum_rows = []
    by_set: dict[frozenset, list] = {}
    for h in rows:
        if not h.exhibitions:
            museum_rows.append(h)
            continue
        ids = frozenset(e.id for e in h.exhibitions if e.id in position)
        if ids:
            by_set.setdefault(ids, []).append(h)

    def set_key(ids):
        # Same order as the exhibition list, single spaces before combinations.
        return (min(position[i] for i in ids), len(ids), sorted(position[i] for i in ids))

    spaces = [
        SpaceHours(
            title=set_title(ids, current),
            exhibitions=[e for e in current if e.id in ids],
            hours=build_opening_hours(by_set[ids]),
        )
        for ids in sorted(by_set, key=set_key)
    ]
    return MuseumHours(museum=build_opening_hours(museum_rows), spaces=spaces)


# --- One particular date (used by the trip planner) -------------------------

@dataclass
class DayOpening:
    state: str                                   # "open", "closed" or "unknown"
    rows: list = field(default_factory=list)     # the rows that apply, earliest first

    @property
    def text(self) -> str:
        if self.state == "unknown":
            return "Hours unknown"
        if self.state == "closed":
            return "Closed"
        return ", ".join(f"{h.start_time:%H:%M}–{h.end_time:%H:%M}" for h in self.rows)


def _applies_on(h, d: date, country: Optional[str]) -> bool:
    if not in_period(h, d):
        return False
    if getattr(h, "movable_holiday", None):
        return d == movable_date(h.movable_holiday, d.year, country)
    if h.holidays:
        return bool(public_holiday_name(country, d))
    if h.month is not None:
        return (d.month, d.day) == (h.month, h.day)
    if h.weekday is not None:
        return d.weekday() == h.weekday and matches_week_of_month(h.week_of_month, d)
    return True


def opening_on(rows: Iterable, d: date, country: Optional[str]) -> DayOpening:
    """A matching closed row wins, then special rows, then regular ones
    (seasonal before year-round). Nothing matching means unknown, not closed.

    `country` is the museum's two-letter code, which decides the holidays."""
    matching = [h for h in rows if _applies_on(h, d, country)]
    closed = [h for h in matching if h.is_closed]
    if closed:
        return DayOpening("closed", closed)
    special = [h for h in matching if h.is_special or not _is_weekly_schedule(h)]
    regular = [h for h in matching if h not in special]
    seasonal = [h for h in regular if period_of(h) != YEAR_ROUND]
    chosen = special or seasonal or regular
    return DayOpening("open" if chosen else "unknown", sorted(chosen, key=_start))
