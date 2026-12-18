"""Flask-Admin glue: the exhibitions panel on the Museum edit page.

Lists the museum's exhibitions (with links to their full edit form) and has a
short form to add one without leaving the page. Use it as a mixin before
ModelView, like MuseumHoursMixin.
"""

from datetime import date

from flask import flash, redirect, request
from flask_admin import expose
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import abort

from ..extensions import db
from .. import models
from .exhibitions_edit import exhibitions_context, parse_new_exhibition


class MuseumExhibitionsMixin:
    def render(self, template, **kwargs):
        if template == self.edit_template and kwargs.get("model") is not None:
            kwargs.update(exhibitions_context(kwargs["model"], date.today()))
        return super().render(template, **kwargs)

    @expose("/<int:museum_id>/exhibitions/", methods=["POST"])
    def exhibitions_view(self, museum_id):
        if not self.can_edit:
            abort(403)
        museum = db.session.get(models.Museum, museum_id) or abort(404)
        back = self.get_url(".edit_view", id=museum.id, url=request.form.get("return_url") or None)

        values, errors = parse_new_exhibition(request.form, museum.exhibitions)
        if errors:
            for error in errors:
                flash(error, "error")
            return redirect(back + "#exhibitions-panel")

        db.session.add(models.Exhibition(museum_id=museum.id, **values))
        try:
            db.session.commit()
        except IntegrityError as error:
            db.session.rollback()
            flash(f"The database rejected the exhibition: {error.orig}", "error")
        else:
            flash(f'Added "{values["name"]}".')
        return redirect(back + "#exhibitions-panel")
