"""Municipalities of residence.

Resident tickets and pass prices name a municipality ("Lisbon"), and a user
qualifies when theirs is the same place. So users pick theirs from the names the
site already uses, and can type another one if it isn't listed. They can also say
they'd rather not share it: that is stored as "" and matches no resident ticket.
"""

import unicodedata

from wtforms import SelectField, StringField
from wtforms.fields import SelectChoice
from wtforms.validators import Length

from .countries import NOT_SHARED_LABEL
from .extensions import db

OTHER = "__other__"
NOT_SHARED = "__not_shared__"   # the dropdown's value; what is stored is ""

# Other names for the same place, folded -> the name the site uses.
ALIASES = {"lisboa": "lisbon", "oporto": "porto"}


def place_key(name) -> str:
    """Equal for two spellings of one municipality: "Lisboa", "LISBON", "Lisbon "."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()
    return ALIASES.get(text, text)


def known_municipalities() -> list[str]:
    from .models import Museum, PassPrice, Ticket

    found = {}
    # Ticket and pass rules first: their spelling is the one that wins.
    for column in (Ticket.resident_municipality, PassPrice.resident_municipality, Museum.city):
        for name in db.session.execute(db.select(column).distinct()).scalars():
            if name and name.strip():
                found.setdefault(place_key(name), name.strip())
    return sorted(found.values(), key=place_key)


class MunicipalityFields:
    """The dropdown and its "other" box, for the register and account forms.
    After validate_municipality(), resident_municipality.data is the name to store."""

    resident_municipality = SelectField("Municipality of residence", validate_choice=False)
    municipality_other = StringField("Which municipality?", validators=[Length(max=50)])

    def fill_municipalities(self, current=None, submitted=False):
        names = known_municipalities()
        by_key = {place_key(n): n for n in names}
        if current is not None and not submitted:
            if not current:
                self.resident_municipality.data = NOT_SHARED
            elif place_key(current) in by_key:
                self.resident_municipality.data = by_key[place_key(current)]
            else:
                self.resident_municipality.data = OTHER
                self.municipality_other.data = current
        self.resident_municipality.choices = [
            SelectChoice("", "Choose…"), *(SelectChoice(n, n) for n in names),
            SelectChoice(OTHER, "Other (not listed)"), SelectChoice(NOT_SHARED, NOT_SHARED_LABEL)]

    def validate_municipality(self) -> bool:
        field = self.resident_municipality
        by_key = {place_key(n): n for n in known_municipalities()}
        chosen = field.data or ""
        if chosen == NOT_SHARED:
            field.data = ""
            return True
        if chosen == OTHER:
            chosen = (self.municipality_other.data or "").strip()
            if not chosen:
                self.municipality_other.errors = [*self.municipality_other.errors, "Type your municipality."]
                return False
        elif place_key(chosen) not in by_key:
            field.errors = [*field.errors, "Choose your municipality, or pick “Other”."]
            return False
        if len(chosen) > 50:
            return False
        field.data = by_key.get(place_key(chosen), chosen)
        return True
