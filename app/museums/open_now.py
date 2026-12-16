"""Whether a museum is open right now: "Open now · closes 18:00".

Opening hours are in the museum's local time, so "now" has to be too. The zone
comes from the country. A country that isn't listed here (or has several zones)
gets no status at all, which is better than a wrong one.
"""

from dataclasses import dataclass
from datetime import datetime, time
from typing import Optional
from zoneinfo import ZoneInfo

from .hours import opening_on

TIMEZONES = {
    "PT": "Europe/Lisbon", "ES": "Europe/Madrid", "FR": "Europe/Paris", "IT": "Europe/Rome",
    "DE": "Europe/Berlin", "NL": "Europe/Amsterdam", "BE": "Europe/Brussels", "LU": "Europe/Luxembourg",
    "GB": "Europe/London", "IE": "Europe/Dublin", "IS": "Atlantic/Reykjavik",
    "CH": "Europe/Zurich", "AT": "Europe/Vienna", "DK": "Europe/Copenhagen", "SE": "Europe/Stockholm",
    "NO": "Europe/Oslo", "FI": "Europe/Helsinki", "EE": "Europe/Tallinn", "LV": "Europe/Riga",
    "LT": "Europe/Vilnius", "PL": "Europe/Warsaw", "CZ": "Europe/Prague", "SK": "Europe/Bratislava",
    "HU": "Europe/Budapest", "SI": "Europe/Ljubljana", "HR": "Europe/Zagreb", "RS": "Europe/Belgrade",
    "BA": "Europe/Sarajevo", "ME": "Europe/Podgorica", "MK": "Europe/Skopje", "AL": "Europe/Tirane",
    "GR": "Europe/Athens", "BG": "Europe/Sofia", "RO": "Europe/Bucharest", "MD": "Europe/Chisinau",
    "UA": "Europe/Kyiv", "TR": "Europe/Istanbul", "CY": "Asia/Nicosia", "MT": "Europe/Malta",
    "MC": "Europe/Monaco", "AD": "Europe/Andorra", "SM": "Europe/San_Marino", "VA": "Europe/Vatican",
    "MA": "Africa/Casablanca", "EG": "Africa/Cairo", "JP": "Asia/Tokyo", "KR": "Asia/Seoul",
}


@dataclass
class OpenStatus:
    kind: str        # "open" or "closed", also the CSS class
    headline: str    # "Open now"
    detail: str      # "closes 18:00", or ""


def timezone_of(museum) -> Optional[ZoneInfo]:
    name = TIMEZONES.get(museum.country)
    if name is None:
        return None
    if museum.longitude is not None:
        if museum.country == "PT" and museum.longitude < -20:
            name = "Atlantic/Azores"
        elif museum.country == "ES" and museum.longitude < -12:
            name = "Atlantic/Canary"
    return ZoneInfo(name)


def open_status(museum, now_utc: datetime) -> Optional[OpenStatus]:
    """None when we can't tell: unknown timezone, or no hours listed for today.

    Only the museum-wide rows count (those not linked to an exhibition); a space
    with its own hours doesn't decide whether the museum is open."""
    zone = timezone_of(museum)
    if zone is None:
        return None
    local = now_utc.astimezone(zone)
    rows = [h for h in museum.opening_hours if not h.exhibitions]
    opening = opening_on(rows, local.date(), museum.country)
    if opening.state == "unknown":
        return None
    if opening.state == "closed":
        return OpenStatus("closed", "Closed today", "")

    now = local.time().replace(second=0, microsecond=0, tzinfo=None)
    for h in opening.rows:                      # earliest first; two rows = a lunch break
        if now < h.start_time:
            return OpenStatus("closed", "Closed now", f"opens {h.start_time:%H:%M}")
        closes_at_midnight = h.end_time == time(0)
        if now < h.end_time or closes_at_midnight:
            closes = f"closes {h.end_time:%H:%M}"
            if h.last_entry and now > h.last_entry:
                return OpenStatus("closed", "No more entries today", closes)
            if h.last_entry:
                closes += f" (last entry {h.last_entry:%H:%M})"
            return OpenStatus("open", "Open now", closes)
    return OpenStatus("closed", "Closed now", f"closed at {opening.rows[-1].end_time:%H:%M}")
