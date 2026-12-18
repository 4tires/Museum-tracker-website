"""The `museum` URL converter: /museums/louvre-paris in, museum id out (and back).

Views keep taking `museum_id` as an int, and every `url_for("museums.museum",
museum_id=7)` keeps working: the converter turns the id into the slug when it
builds the address. An old numeric address (/museums/7) still opens the page.
"""

from flask import g
from werkzeug.routing import BaseConverter, ValidationError

from app.extensions import db
from app.models import Museum


class MuseumConverter(BaseConverter):
    regex = r"[a-z0-9-]+"

    def to_python(self, value):
        if value.isascii() and value.isdigit():            # an old numeric address
            return int(value) if len(value) <= 9 else _no()
        found = db.session.scalar(db.select(Museum.id).where(Museum.slug == value))
        return found if found is not None else _no()

    def to_url(self, value):
        try:
            return _slugs().get(int(value), str(int(value)))
        except RuntimeError:                               # no app context: fall back to the id
            return str(int(value))


def _no():
    raise ValidationError()


def _slugs():
    """id -> slug for every museum, loaded once per request."""
    if "museum_slugs" not in g:
        g.museum_slugs = dict(db.session.execute(
            db.select(Museum.id, Museum.slug).where(Museum.slug.is_not(None))).all())
    return g.museum_slugs
