"""Editing a museum's tickets (admin page).
Everything that decides what a submitted form means lives here, with no Flask
and no database access, so it can be tested on its own. tickets_admin.py only
loads the rows, calls these functions and saves the result.
The modal is always a table of rows. Adding means one or more rows, and 
editing/duplicating means exactly one pre-filled row. Validation goes through 
one function that takes a row dict plus the shared settings.
"""
import json
import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Optional
from werkzeug.datastructures import MultiDict
from ..models import DurationUnit, EntryPolicy, Validity
from ..museums.exhibitions import exhibition_sort_key, is_archived
from ..museums.hours import ORDINALS, WEEKDAYS, rule_text
from ..museums.periods import FULL_MONTHS, period_of, period_sort_key, period_text
from ..museums.tickets import (
_duration_text, _enum_value, _price_text, _time_window, audience_text,
)

CENT = Decimal("0.01")
MAX_PRICE = Decimal("999999.99")          # Numeric(8, 2)
SEASON_KEY = re.compile(r"^seasons-(\d+)-")

# --- Reading the form --------------------------------------------------------
class _Reader:
    """Typed access to form fields; problems are appended to `errors`."""
    def __init__(self, form, errors: list):
        self.form = form
        self.errors = errors

    def text(self, name: str, default: str = "") -> str:
        return (self.form.get(name) or default).strip()

    def integer(self, name: str, label: str, low=None, high=None) -> Optional[int]:
        raw = self.text(name)
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            value = None
        if value is None or (low is not None and value < low) or (high is not None and value > high):
            if low is not None and high is not None:
                bounds = f" from {low} to {high}"
            elif low is not None:
                bounds = f" of at least {low}"
            else:
                bounds = ""
            self.errors.append(f"{label} must be a whole number{bounds}.")
            return None
        return value

    def clock(self, name: str, label: str) -> Optional[time]:
        raw = self.text(name)
        if not raw:
            return None
        try:
            return time.fromisoformat(raw)
        except ValueError:
            self.errors.append(f"{label} must be a valid time.")
            return None

def _number(raw: str, label: str, errors: list) -> Optional[Decimal]:
    """A decimal number. A comma works as the decimal separator ("2,8")."""
    try:
        value = Decimal(raw.strip().replace(",", "."))
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite():
        errors.append(f"{label} must be a number, like 12.50.")
        return None
    return value

def parse_money(raw: str, label: str, errors: list, *, signed: bool = False) -> Optional[Decimal]:
    """A price with at most two decimals. `signed` allows a negative amount."""
    value = _number(raw, label, errors)
    if value is None:
        return None
    if abs(value) > MAX_PRICE:
        errors.append(f"{label} is too large.")
    elif value != value.quantize(CENT):
        errors.append(f"{label} can have at most two decimals.")
    elif value < 0 and not signed:
        errors.append(f"{label} can't be negative.")
    else:
        return value
    return None

def _season_text(period: tuple) -> str:
    return period_text(*period) or "All year"

@dataclass(frozen=True)
class Season:
    """One price, optionally limited to a yearly period."""
    price: Decimal
    month_from: Optional[int] = None
    day_from: Optional[int] = None
    month_to: Optional[int] = None
    day_to: Optional[int] = None

    @property
    def period(self) -> tuple:
        return (self.month_from, self.day_from, self.month_to, self.day_to)

def _read_periods(form, errors: list) -> list[tuple]:
    """Reads season periods (month_from, day_from, month_to, day_to) without prices."""
    indexes = sorted({int(m.group(1)) for key in form if (m := SEASON_KEY.match(key))})
    filled = [
        i for i in indexes
        if any((form.get(f"seasons-{i}-{name}") or "").strip() for name in ("month_from", "day_from", "month_to", "day_to"))
    ]
    if not filled:
        return [(None, None, None, None)]  # Default to "All year"
        
    periods = []
    for n, i in enumerate(filled, start=1):
        problems = []
        r = _Reader(form, problems)
        mf = r.integer(f"seasons-{i}-month_from", "First month", 1, 12)
        mt = r.integer(f"seasons-{i}-month_to", "Last month", 1, 12)
        df = r.integer(f"seasons-{i}-day_from", "First day", 1, 31)
        dt = r.integer(f"seasons-{i}-day_to", "Last day", 1, 31)
        
        if (mf is None) != (mt is None):
            problems.append("A season needs a first and a last month.")
        elif mf is not None and mf > mt:
            problems.append("A season can't cross 1 January: enter two periods (for example Sep–Dec and Jan–Aug).")
        if (df is None) != (dt is None):
            problems.append("Enter both season days, or neither.")
        if mf is None and df is not None:
            problems.append("Season days need a first and a last month.")
        if mf and df and df > monthrange(2024, mf)[1]:
            problems.append("The first day doesn't exist in that month.")
        if mt and dt and dt > monthrange(2024, mt)[1]:
            problems.append("The last day doesn't exist in that month.")
        if mf and mf == mt and df and dt and df > dt:
            problems.append("The season ends before it starts.")
            
        where = f"Season {n}: " if len(filled) > 1 else ""
        errors.extend(where + p for p in problems)
        if not problems:
            periods.append((mf, df, mt, dt))
    return periods

def _parse_int(raw, label, low, errors):
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = int(raw)
    except ValueError:
        errors.append(f"{label} must be a whole number.")
        return None
    if low is not None and value < low:
        errors.append(f"{label} must be at least {low}.")
        return None
    return value

def parse_ticket_row(row: dict, shared: dict, *, pass_ids: set) -> tuple[dict, list[str]]:
    """Validates a single ticket row against the shared settings."""
    errors = []
    label = str(row.get("label") or "").strip()
    if not label:
        errors.append("Enter a ticket label.")
    elif len(label) > 100:
        errors.append("The label can have at most 100 characters.")
        
    raw_price = str(row.get("price") or "").strip()
    price = None
    if not raw_price:
        errors.append("Enter a price.")
    else:
        price = parse_money(raw_price, "Price", errors)
        
    pass_id = None
    raw_pass = row.get("pass_id")
    if raw_pass is not None and str(raw_pass).strip() != "":
        try:
            pass_id = int(raw_pass)
            if pass_id not in pass_ids:
                errors.append("That museum pass doesn't exist.")
        except ValueError:
            errors.append("Museum pass must be a whole number.")
            
    min_age = _parse_int(row.get("min_age"), "Minimum age", 0, errors)
    max_age = _parse_int(row.get("max_age"), "Maximum age", 0, errors)
    if min_age is not None and max_age is not None and min_age > max_age:
        errors.append("The minimum age can't be higher than the maximum age.")
        
    country = str(row.get("resident_country") or "").upper() or None
    if country and not re.fullmatch(r"[A-Z]{2}", country):
        errors.append("Resident country must be a two-letter code, like PT.")
        
    municipality = str(row.get("resident_municipality") or "").strip() or None
    if municipality and len(municipality) > 100:
        errors.append("The municipality can have at most 100 characters.")
        
    is_student = bool(row.get("is_student"))
    
    if errors:
        return {}, errors
        
    values = {
        "label": label, "currency": shared["currency"], "notes": shared["notes"],
        "pass_id": pass_id, "entry_policy": shared["entry_policy"], "validity": shared["validity"],
        "validity_value": shared["validity_value"], "validity_unit": shared["validity_unit"],
        "resident_country": country, "resident_municipality": municipality,
        "min_age": min_age, "max_age": max_age, "is_student": is_student,
        "weekday": shared["weekday"], "week_of_month": shared["week_of_month"],
        "month": shared["month"], "day": shared["day"], "holidays": shared["holidays"],
        "start_time": shared["start_time"], "end_time": shared["end_time"],
        "price": price,
    }
    return values, []

def _enum(cls, raw: str, label: str, errors: list):
    try:
        return cls(raw)
    except ValueError:
        errors.append(f"Select a valid {label}.")
        return None

# --- Describing a ticket (the table and the preview) --------------------------
@dataclass
class RowView:
    id: Optional[int]
    label: str
    price: str
    audience: str
    when: str
    terms: str
    exhibitions: str
    archived: int
    notes: str
    unlisted: bool

def _when_text(t) -> str:
    has_rule = t.weekday is not None or t.month is not None or bool(t.holidays)
    return " · ".join(p for p in (rule_text(t) if has_rule else "", _time_window(t)) if p)

def _terms_text(t) -> str:
    parts = []
    validity = _enum_value(t.validity) or "single_entry"
    if validity == "same_day":
        parts.append("Same day")
    elif validity == "period":
        parts.append("Valid " + _duration_text(t.validity_value or 1, _enum_value(t.validity_unit) or "days"))
    policy = _enum_value(t.entry_policy) or "anytime"
    if policy == "recommended":
        parts.append("Booking recommended")
    elif policy == "timed_slot":
        parts.append("Timed slot")
    return " · ".join(parts)

def row_view(t, linked, all_exhibitions, today: date) -> RowView:
    current_all = [e for e in all_exhibitions if not is_archived(e, today)]
    current = [e for e in linked if not is_archived(e, today)]
    if not current:
        names = ""
    elif len(current_all) > 1 and {e.id for e in current} == {e.id for e in current_all}:
        names = "All exhibitions"
    else:
        names = ", ".join(e.name for e in sorted(current, key=exhibition_sort_key))
    return RowView(
        id=getattr(t, "id", None), label=t.label, price=_price_text(t),
        audience=audience_text(t), when=_when_text(t), terms=_terms_text(t),
        exhibitions=names, archived=len(linked) - len(current), notes=t.notes or "",
        unlisted=not current,
    )

@dataclass
class Group:
    key: str
    title: str
    rows: list[RowView]

def build_table(tickets, exhibitions, today: date) -> list[Group]:
    ordered = sorted(
        tickets, key=lambda t: (period_sort_key(period_of(t)), t.label.casefold(), t.price)
    )
    groups: dict[tuple, Group] = {}
    for t in ordered:
        period = period_of(t)
        group = groups.setdefault(period, Group(f"g{len(groups)}", _season_text(period), []))
        group.rows.append(row_view(t, t.exhibitions, exhibitions, today))
    return list(groups.values())

def form_values(t) -> dict:
    def s(value):
        return "" if value is None else str(value)
    kind = ("weekday" if t.weekday is not None else "date" if t.month is not None
             else "holidays" if t.holidays else "always")
    return {
        "label": t.label, "currency": t.currency or "EUR", "pass_id": s(t.pass_id),
        "notes": t.notes or "",
        "entry_policy": _enum_value(t.entry_policy) or "anytime",
        "validity": _enum_value(t.validity) or "single_entry",
        "validity_value": s(t.validity_value), "validity_unit": _enum_value(t.validity_unit) or "",
        "min_age": s(t.min_age), "max_age": s(t.max_age),
        "resident_country": t.resident_country or "",
        "resident_municipality": t.resident_municipality or "",
        "is_student": bool(t.is_student),
        "schedule_kind": kind, "weekday": s(t.weekday), "week_of_month": s(t.week_of_month),
        "month": s(t.month), "day": s(t.day),
        "start_time": f"{t.start_time:%H:%M}" if t.start_time else "",
        "end_time": f"{t.end_time:%H:%M}" if t.end_time else "",
        "exhibition_ids": [e.id for e in t.exhibitions],
        "season": {
            "price": f"{t.price:.2f}", "month_from": s(t.month_from), "day_from": s(t.day_from),
            "month_to": s(t.month_to), "day_to": s(t.day_to),
        },
    }

def tickets_context(museum, passes, today: date) -> dict:
    exhibitions = sorted(museum.exhibitions, key=exhibition_sort_key)
    groups = build_table(museum.tickets, exhibitions, today)
    return dict(
        tickets_groups=groups,
        tickets_count=len(museum.tickets),
        tickets_unlisted=sum(row.unlisted for g in groups for row in g.rows),
        tickets_data={
            "tickets": {t.id: form_values(t) for t in museum.tickets},
            "defaultExhibitions": [e.id for e in exhibitions if not is_archived(e, today)],
        },
        ticket_passes=passes,
        ticket_exhibitions=[
            SimpleNamespace(id=e.id, name=e.name, archived=is_archived(e, today)) for e in exhibitions
        ],
        ticket_weekdays=WEEKDAYS,
        ticket_ordinals=ORDINALS,
        ticket_months=FULL_MONTHS,
    )

# --- Adding and editing tickets ---------------------------------------------
@dataclass
class PlannedRow:
    status: str
    values: dict
    target: Optional[object]
    view: RowView

    @property
    def season(self) -> str:
        v = self.values
        return _season_text((v["month_from"], v["day_from"], v["month_to"], v["day_to"]))

@dataclass
class Plan:
    rows: list[PlannedRow] = field(default_factory=list)
    exhibitions: list = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def can_save(self) -> bool:
        return bool(self.rows) and not self.errors

def plan_tickets(form, *, museum_id, tickets, exhibitions, passes, today: date, editing_id: Optional[int] = None) -> Plan:
    """Turn the form into the rows to create/update. Saves nothing."""
    errors = []
    pass_by_id = {p.id: p for p in passes}
    
    r = _Reader(form, errors)
    currency = r.text("currency", "EUR").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        errors.append("Currency must be a three-letter code, like EUR.")
        
    entry_policy = _enum(EntryPolicy, r.text("entry_policy", "anytime"), "entry policy", errors)
    validity = _enum(Validity, r.text("validity", "single_entry"), "validity", errors)
    validity_value = validity_unit = None
    if validity is Validity.period:
        validity_value = r.integer("validity_value", "Validity duration", 1)
        unit = r.text("validity_unit")
        validity_unit = DurationUnit(unit) if unit in {u.value for u in DurationUnit} else None
        if validity_value is None or validity_unit is None:
            errors.append("A ticket valid for a period needs a duration and a unit.")
            
    kind = r.text("schedule_kind", "always")
    weekday = week_of_month = month = day = None
    holidays = False
    if kind == "weekday":
        if r.text("weekday"):
            weekday = r.integer("weekday", "Weekday", 0, 6)
        else:
            errors.append("Pick a weekday.")
        week_of_month = r.integer("week_of_month", "Week of the month", -1, 5)
        if week_of_month == 0:
            errors.append("Week of the month must be 1–5 or 'last'.")
    elif kind == "date":
        month = r.integer("month", "Month", 1, 12)
        day = r.integer("day", "Day", 1, 31)
        if not r.text("month") or not r.text("day"):
            errors.append("Pick a month and a day.")
        elif month and day and day > monthrange(2024, month)[1]:
            errors.append("That month doesn't have that many days.")
    elif kind == "holidays":
        holidays = True
    elif kind != "always":
        errors.append("Select a valid schedule.")
        
    start_time = r.clock("start_time", "Start time")
    end_time = r.clock("end_time", "End time")
    if start_time and end_time and start_time >= end_time:
        errors.append("The start time must be before the end time.")
        
    exhibition_ids = []
    for raw in form.getlist("exhibition_ids"):
        try:
            exhibition_ids.append(int(raw))
        except ValueError:
            errors.append("Invalid exhibition selection.")
            
    periods = _read_periods(form, errors)
    
    if errors:
        return Plan(errors=errors)
        
    by_id = {e.id: e for e in exhibitions}
    wanted = list(dict.fromkeys(exhibition_ids))
    plan_exhibitions = [by_id[i] for i in wanted if i in by_id]
    if len(plan_exhibitions) != len(wanted):
        return Plan(errors=["Choose exhibitions of this museum only."])
        
    raw_rows = form.get("ticket_rows", "[]")
    try:
        ticket_rows = json.loads(raw_rows)
    except (TypeError, ValueError):
        return Plan(errors=["The ticket rows could not be read. Please try again."])
        
    if not isinstance(ticket_rows, list) or not ticket_rows:
        return Plan(errors=["Add at least one ticket."])
    if len(ticket_rows) > 100:
        return Plan(errors=["You can create at most 100 tickets at once."])
        
    target = None
    if editing_id is not None:
        target = next((t for t in tickets if t.id == editing_id), None)
        if target is None:
            return Plan(errors=["That ticket no longer exists. Reload the page."])
        if len(ticket_rows) != 1:
            return Plan(errors=["Editing changes exactly one ticket."])
            
    shared = {
        "currency": currency, "notes": r.text("notes") or None,
        "entry_policy": entry_policy, "validity": validity,
        "validity_value": validity_value, "validity_unit": validity_unit,
        "weekday": weekday, "week_of_month": week_of_month, "month": month, "day": day,
        "holidays": holidays, "start_time": start_time, "end_time": end_time,
    }
    
    plan = Plan(exhibitions=plan_exhibitions)
    seen = set()
    
    taken = {
        (t.label, period_of(t)) for t in tickets if target is None or t.id != target.id
    }
    
    for index, item in enumerate(ticket_rows, start=1):
        if not isinstance(item, dict):
            plan.errors.append(f"Ticket {index}: invalid ticket row.")
            continue
            
        row_values, row_errors = parse_ticket_row(item, shared, pass_ids=set(pass_by_id))
        prefix = f"Ticket {index}"
        label = str(item.get("label") or "").strip()
        if label:
            prefix += f' ("{label[:100]}")'
            
        if row_errors:
            plan.errors.extend(f"{prefix}: {error}" for error in row_errors)
            continue
            
        for period in periods:
            mf, df, mt, dt = period
            key = (row_values["label"], period)
            if key in taken:
                plan.errors.append(f'{prefix}: "{row_values["label"]}" already exists for {_season_text(period).lower()}.')
                continue
            if key in seen:
                plan.errors.append(f'{prefix}: "{row_values["label"]}" is duplicated in this batch for {_season_text(period).lower()}.')
                continue
            seen.add(key)
            taken.add(key)
            
            values = {**row_values, "month_from": mf, "day_from": df, "month_to": mt, "day_to": dt}
            shown = SimpleNamespace(**values, museum_pass=pass_by_id.get(values["pass_id"]))
            plan.rows.append(PlannedRow(
                "update" if target is not None else "new", values, target,
                row_view(shown, plan.exhibitions, exhibitions, today),
            ))
            
    if plan.rows and plan.rows[0].view.unlisted:
        plan.warnings.append("No current exhibition is selected, so visitors won't see this ticket on the museum page.")
        
    if plan.errors:
        plan.rows.clear()
        
    return plan

# --- Changing several tickets at once ---------------------------------------
PRICE_MODES = {"set", "percent", "add"}
EXHIBITION_MODES = {"add", "remove", "replace"}

@dataclass
class PriceChange:
    ticket: object
    label: str
    season: str
    old: Decimal
    new: Decimal

def plan_price_change(tickets, mode: str, raw: str) -> tuple[list[PriceChange], list[str]]:
    """New prices for the selected tickets. Saves nothing; changes nothing if any would be invalid."""
    errors: list[str] = []
    if mode not in PRICE_MODES:
        return [], ["Choose how to change the price."]
    if not tickets:
        return [], ["Select at least one ticket."]
    if not raw.strip():
        return [], ["Enter an amount."]
    if mode == "percent":
        amount = _number(raw, "The percentage", errors)
        if amount is not None and amount <= -100:
            errors.append("The percentage must be above -100.")
    else:
        amount = parse_money(raw, "The amount", errors, signed=(mode == "add"))
    if errors:
        return [], errors
    changes = []
    for t in tickets:
        if mode == "set":
            new = amount
        elif mode == "percent":
            new = (t.price * (100 + amount) / 100).quantize(CENT, ROUND_HALF_UP)
        else:
            new = (t.price + amount).quantize(CENT, ROUND_HALF_UP)
        name = f'"{t.label}" ({_season_text(period_of(t)).lower()})'
        if new < 0:
            errors.append(f"{name} would cost less than zero.")
        elif new > MAX_PRICE:
            errors.append(f"{name} would cost too much.")
        elif new != t.price:
            changes.append(PriceChange(t, t.label, _season_text(period_of(t)), t.price, new))
    if not errors and not changes:
        errors.append("No price would change.")
    return changes, errors

# Groups of fields the bulk editor can change. A group is applied only when it is ticked;
# everything else on each ticket (including its price) stays as it is.
# group -> form field names (what parse_ticket_row reads)
BULK_FORM_FIELDS = {
    "label": ("label",),
    "pass": ("pass_id",),
    "currency": ("currency",),
    "notes": ("notes",),
    "entry": ("entry_policy",),
    "validity": ("validity", "validity_value", "validity_unit"),
    "audience": ("min_age", "max_age", "resident_country", "resident_municipality", "is_student"),
    "schedule": ("schedule_kind", "weekday", "week_of_month", "month", "day", "start_time", "end_time"),
    "period": ("month_from", "day_from", "month_to", "day_to"),
}

# group -> Ticket columns it writes
BULK_COLUMNS = {
    "label": ("label",),
    "pass": ("pass_id",),
    "currency": ("currency",),
    "notes": ("notes",),
    "entry": ("entry_policy",),
    "validity": ("validity", "validity_value", "validity_unit"),
    "audience": ("min_age", "max_age", "resident_country", "resident_municipality", "is_student"),
    "schedule": ("weekday", "week_of_month", "month", "day", "holidays", "start_time", "end_time"),
    "period": ("month_from", "day_from", "month_to", "day_to"),
}

@dataclass
class TicketEdit:
    ticket: object
    label: str
    season: str
    changes: list            # (what, old text, new text)
    values: dict             # the columns to write

def _ticket_form(t) -> MultiDict:
    """A stored ticket as a submitted form, so it goes through the same checks as a typed one."""
    base = MultiDict()
    for key, value in form_values(t).items():
        if key == "exhibition_ids":
            for i in value:
                base.add(key, str(i))
        elif key == "season":
            for name, v in value.items():
                base[f"seasons-0-{name}"] = v
        elif key == "is_student":
            base[key] = "1" if value else ""
        else:
            base[key] = value
    return base

def plan_bulk_edit(form, selected, *, tickets, exhibitions, passes, today: date) -> tuple[list[TicketEdit], list[str]]:
    """Change the ticked field groups on the selected tickets. Saves nothing; all or nothing."""
    groups = [g for g in BULK_FORM_FIELDS if g in form.getlist("bulk_groups")]
    if not groups:
        return [], ["Tick what you want to change."]
    pass_by_id = {p.id: p for p in passes}
    problems: dict[str, list[str]] = {}
    planned = []                                   # (ticket, all column values)
    
    for t in selected:
        base = _ticket_form(t)
        for group in groups:
            for name in BULK_FORM_FIELDS[group]:
                target = f"seasons-0-{name}" if group == "period" else name
                if name == "is_student":
                    base[target] = "1" if form.get("set_is_student") else ""
                else:
                    base[target] = form.get(f"set_{name}", "")
        
        # Parse shared settings from the base form
        shared_errors = []
        r = _Reader(base, shared_errors)
        currency = r.text("currency", "EUR").upper()
        entry_policy = _enum(EntryPolicy, r.text("entry_policy", "anytime"), "entry policy", shared_errors)
        validity = _enum(Validity, r.text("validity", "single_entry"), "validity", shared_errors)
        validity_value = validity_unit = None
        if validity is Validity.period:
            validity_value = r.integer("validity_value", "Validity duration", 1)
            unit = r.text("validity_unit")
            validity_unit = DurationUnit(unit) if unit in {u.value for u in DurationUnit} else None
            
        kind = r.text("schedule_kind", "always")
        weekday = week_of_month = month = day = None
        holidays = False
        if kind == "weekday":
            weekday = r.integer("weekday", "Weekday", 0, 6)
            week_of_month = r.integer("week_of_month", "Week of the month", -1, 5)
        elif kind == "date":
            month = r.integer("month", "Month", 1, 12)
            day = r.integer("day", "Day", 1, 31)
        elif kind == "holidays":
            holidays = True
            
        start_time = r.clock("start_time", "Start time")
        end_time = r.clock("end_time", "End time")
        
        shared = {
            "currency": currency, "notes": r.text("notes") or None,
            "entry_policy": entry_policy, "validity": validity,
            "validity_value": validity_value, "validity_unit": validity_unit,
            "weekday": weekday, "week_of_month": week_of_month, "month": month, "day": day,
            "holidays": holidays, "start_time": start_time, "end_time": end_time,
        }
        
        # Construct the row dict
        row = {
            "label": base.get("label", ""),
            "price": f"{t.price:.2f}", 
            "pass_id": base.get("pass_id", ""),
            "min_age": base.get("min_age", ""),
            "max_age": base.get("max_age", ""),
            "resident_country": base.get("resident_country", ""),
            "resident_municipality": base.get("resident_municipality", ""),
            "is_student": base.get("is_student", ""),
        }
        
        row_values, row_errors = parse_ticket_row(row, shared, pass_ids=set(pass_by_id))
        errors = shared_errors + row_errors
        
        label = f'"{t.label}" ({_season_text(period_of(t)).lower()})'
        for error in errors:
            problems.setdefault(error, []).append(label)
        if errors:
            continue
            
        # Extract period
        mf = r.integer("seasons-0-month_from", "First month", 1, 12)
        mt = r.integer("seasons-0-month_to", "Last month", 1, 12)
        df = r.integer("seasons-0-day_from", "First day", 1, 31)
        dt = r.integer("seasons-0-day_to", "Last day", 1, 31)
        
        planned.append((t, {
            **row_values, "month_from": mf, "day_from": df, "month_to": mt, "day_to": dt,
        }))

    errors = []
    for message, names in problems.items():
        if len(names) == len(selected):
            errors.append(message)
        else:
            more = "…" if len(names) > 3 else ""
            errors.append(f"{message} ({', '.join(names[:3])}{more})")
    if errors:
        return [], errors

    selected_ids = {t.id for t in selected}
    taken = {(t.label, period_of(t)) for t in tickets if t.id not in selected_ids}
    for t, values in planned:
        period = (values["month_from"], values["day_from"], values["month_to"], values["day_to"])
        if (values["label"], period) in taken:
            message = f'"{values["label"]}" would already exist for {_season_text(period).lower()}.'
            if message not in errors:
                errors.append(message)
        taken.add((values["label"], period))
    if errors:
        return [], errors

    edits = []
    for t, values in planned:
        columns = [c for g in groups for c in BULK_COLUMNS[g]]
        new = {c: values[c] for c in columns}
        if all(getattr(t, c) == new[c] for c in columns):
            continue
        shown = SimpleNamespace(**values, museum_pass=pass_by_id.get(values["pass_id"]))
        before = row_view(t, t.exhibitions, exhibitions, today)
        after = row_view(shown, t.exhibitions, exhibitions, today)
        changes = []
        old_season = _season_text(period_of(t))
        new_season = _season_text((values["month_from"], values["day_from"], values["month_to"], values["day_to"]))
        if old_season != new_season:
            changes.append(("Season", old_season, new_season))
        for what, attr in (("Ticket", "label"), ("Price", "price"), ("Who", "audience"),
                           ("When", "when"), ("Terms", "terms"), ("Notes", "notes")):
            old, now = getattr(before, attr), getattr(after, attr)
            if old != now:
                changes.append((what, old or "—", now or "—"))
        edits.append(TicketEdit(t, t.label, old_season, changes, new))
    if not edits:
        return [], ["Nothing would change."]
    return edits, []

def change_exhibitions(tickets, mode: str, exhibitions: list) -> int:
    """Add, remove or replace linked exhibitions. Returns how many tickets changed."""
    changed = 0
    for t in tickets:
        current = list(t.exhibitions)
        if mode == "add":
            new = current + [e for e in exhibitions if e not in current]
        elif mode == "remove":
            new = [e for e in current if e not in exhibitions]
        else:
            new = list(exhibitions)
        if {e.id for e in new} != {e.id for e in current}:
            t.exhibitions = new
            changed += 1
    return changed