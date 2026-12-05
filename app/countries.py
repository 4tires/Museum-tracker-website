"""Countries as ISO 3166-1 alpha-2 codes ("PT").

Museum.country and User.resident_country always hold a country's code. Ticket
and PassPrice resident_country hold a code too, or "EU" for residents of any
member state. The list of countries comes from the pycountry package.
"""

import pycountry

# Update when a country joins or leaves.
EU_MEMBERS = frozenset({
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
})

# (code, label) for the select fields. Pages only ever show the code; the name
# is there so the right one can be found in the list.
COUNTRY_CHOICES = sorted(
    (c.alpha_2, f"{c.alpha_2} · {getattr(c, 'common_name', c.name)}") for c in pycountry.countries
)


def lives_in(required: str, resident: str) -> bool:
    """Does someone living in `resident` (a code) meet a `required` country or "EU"?"""
    required = (required or "").upper()
    if required == "EU":
        return resident in EU_MEMBERS
    return required == resident
