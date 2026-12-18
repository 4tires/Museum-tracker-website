"""Countries as ISO 3166-1 alpha-2 codes ("PT").

Museum.country and User.resident_country always hold a country's code. Ticket
and PassPrice resident_country hold a code too, or "EU" for residents of any
member state. The list of countries comes from the pycountry package.

Visitors always see the country's name, never the code: pages use the
`country_name` filter. Only the admin shows codes.
"""

import pycountry
from wtforms.fields import SelectChoice

# Update when a country joins or leaves.
EU_MEMBERS = frozenset({
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
})


def country_name(code: str) -> str:
    """"PT" -> "Portugal". An unknown code is returned as it is."""
    country = pycountry.countries.get(alpha_2=(code or "").upper())
    if country is None:
        return code or ""
    return getattr(country, "common_name", country.name)


# (code, label) for the admin select fields: the code, with the name so the right
# one can be found in the list.
COUNTRY_CHOICES = [
    SelectChoice(code, label)
    for code, label in sorted((c.alpha_2, f"{c.alpha_2} · {country_name(c.alpha_2)}") for c in pycountry.countries)
]

# (code, name) for the fields visitors see, in name order.
COUNTRY_NAME_CHOICES = [
    SelectChoice(code, name)
    for code, name in sorted(
        ((c.alpha_2, country_name(c.alpha_2)) for c in pycountry.countries),
        key=lambda choice: choice[1],
    )
]


def lives_in(required: str, resident: str) -> bool:
    """Does someone living in `resident` (a code) meet a `required` country or "EU"?"""
    required = (required or "").upper()
    if required == "EU":
        return resident in EU_MEMBERS
    return required == resident
