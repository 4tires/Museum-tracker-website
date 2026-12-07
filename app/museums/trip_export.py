"""A trip as a calendar file (.ics, RFC 5545). No Flask in here.

    trip_to_ics(view, now) -> the file's text

Times are written without a time zone ("floating"), so a 10:00 visit shows as
10:00 in the calendar whichever zone the phone is in.
"""

from datetime import datetime, time, timedelta, timezone


def _escape(text: str) -> str:
    for old, new in (("\\", "\\\\"), (";", "\\;"), (",", "\\,"), ("\r\n", "\\n"), ("\n", "\\n")):
        text = text.replace(old, new)
    return text


def _fold(line: str) -> str:
    """Lines may be at most 75 bytes; longer ones continue after a space."""
    parts, current, size = [], "", 0
    for char in line:
        width = len(char.encode("utf-8"))
        if size + width > 75:
            parts.append(current)
            current, size = " ", 1
        current += char
        size += width
    parts.append(current)
    return "\r\n".join(parts)


def _moment(day, minutes: int) -> str:
    return f"{datetime.combine(day, time()) + timedelta(minutes=minutes):%Y%m%dT%H%M%S}"


def trip_to_ics(view, now: datetime) -> str:
    """One event per timed visit and per break. `view` is a TripView."""
    stamp = f"{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Museum Tracker//Trip planner//EN",
             "CALSCALE:GREGORIAN"]

    def event(uid, day, start, end, summary, location="", description=""):
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@museum-tracker", f"DTSTAMP:{stamp}",
                      f"DTSTART:{_moment(day, start)}", f"DTEND:{_moment(day, end)}",
                      f"SUMMARY:{_escape(summary)}"])
        if location:
            lines.append(f"LOCATION:{_escape(location)}")
        if description:
            lines.append(f"DESCRIPTION:{_escape(description)}")
        lines.append("END:VEVENT")

    for day in view.itinerary:
        iso = day.date.isoformat()
        for r in day.museums:
            if r.entry is None:
                continue
            details = [f"Ticket: {r.current_text}" + (f" ({r.plan.cost_text})" if r.plan else "")]
            details.extend(r.time_notes + r.notes)
            event(f"{iso}-museum-{r.museum.id}", day.date, r.entry, r.exit, r.museum.name,
                  r.museum.address or r.museum.city, "\n".join(details))
        for i, b in enumerate(day.breaks):
            event(f"{iso}-break-{i}", day.date, b.start, b.end, b.name or "Break")

    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
