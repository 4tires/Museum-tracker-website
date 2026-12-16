"""Exhibitions on the Museum edit page: the default permanent exhibition and
the quick-add form.

Same idea as hours_edit.py: nothing here talks to the database. The caller
passes the museum's exhibitions in and gets back column values plus a list of
errors. The checks mirror the constraints on Exhibition in models.py (and
ExhibitionForm in __init__.py), so the admin sees a message instead of an
IntegrityError.
"""

from datetime import date
from typing import Optional

from ..museums.exhibitions import exhibition_sort_key, is_archived

# Every new museum starts with this one: tickets and space hours are linked to
# exhibitions, so a museum without any can't show a ticket.
DEFAULT_PERMANENT_NAME = "Permanent exhibition"
NAME_MAX = 200   # Exhibition.name is String(200)


def _date(raw, label: str, errors: list) -> Optional[date]:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)      # <input type="date"> sends YYYY-MM-DD
    except ValueError:
        errors.append(f"{label} must be a valid date.")
        return None


def parse_new_exhibition(form, existing) -> tuple[dict, list[str]]:
    """Quick-add form -> (Exhibition column values, errors).

    `existing` is the museum's exhibitions (for the unique name per museum).
    """
    errors: list[str] = []
    name = (form.get("name") or "").strip()
    name_en = (form.get("name_en") or "").strip()
    if len(name_en) > NAME_MAX:
        errors.append(f"The English name can have at most {NAME_MAX} characters.")
    if not name:
        errors.append("Enter a name for the exhibition.")
    elif len(name) > NAME_MAX:
        errors.append(f"The name can have at most {NAME_MAX} characters.")
    elif name.casefold() in {e.name.casefold() for e in existing}:
        errors.append(f'This museum already has an exhibition called "{name}".')

    is_permanent = bool(form.get("is_permanent"))
    start = _date(form.get("start_date"), "Start date", errors)
    end = _date(form.get("end_date"), "End date", errors)
    if is_permanent and end:
        errors.append("A permanent exhibition can't have an end date.")
    if start and end and start > end:
        errors.append("The end date can't be before the start date.")

    if errors:
        return {}, errors
    return dict(
        name=name,
        name_en=name_en or None,
        is_permanent=is_permanent,
        start_date=start,
        end_date=end,
        short_description=(form.get("short_description") or "").strip() or None,
    ), []


def _dates(e) -> str:
    if not (e.start_date or e.end_date):
        return ""
    start = e.start_date.strftime("%d/%m/%Y") if e.start_date else "…"
    end = e.end_date.strftime("%d/%m/%Y") if e.end_date else "…"
    return f"{start} – {end}"


def exhibitions_context(museum, today: date) -> dict:
    """Template variables for the panel (prefixed so they can't clash with the edit page's)."""
    rows = []
    for e in sorted(museum.exhibitions, key=exhibition_sort_key):
        if e.is_permanent:
            status = "Permanent"
        else:
            status = "Ended" if is_archived(e, today) else "Temporary"
        rows.append(dict(id=e.id, name=e.name, status=status, dates=_dates(e),
                         tickets=len(e.tickets)))
    return dict(exhibitions_rows=rows)
