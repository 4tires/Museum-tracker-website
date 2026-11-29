"""Flask-Admin glue: the tickets editor on the Museum edit page."""
from datetime import date
from flask import flash, jsonify, render_template, request
from flask_admin import expose
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import abort
from .. import models
from .tickets_edit import (
EXHIBITION_MODES, change_exhibitions, plan_bulk_copy, plan_bulk_edit, plan_price_change,
plan_tickets,
tickets_context,
)

class MuseumTicketsMixin:
    def render(self, template, **kwargs):
        if template == self.edit_template and kwargs.get("model") is not None:
            kwargs.update(tickets_context(kwargs["model"], self._passes(), date.today()))
        return super().render(template, **kwargs)

    def _passes(self):
        return self.session.query(models.MuseumPass).order_by(models.MuseumPass.name).all()

    @staticmethod
    def _reply(saved=False, **context):
        context.setdefault("errors", [])
        return jsonify(saved=saved, html=render_template("admin/museum/_tickets_preview.html", **context))

    @expose("/<int:museum_id>/tickets/", methods=["POST"])
    def tickets_view(self, museum_id):
        if not self.can_edit:
            abort(403)
        museum = self.session.get(models.Museum, museum_id) or abort(404)
        action = request.form.get("action")
        
        if action in ("preview", "save"):
            return self._save_ticket(museum, commit=(action == "save"))
            
        # The other actions work on the ticked rows.
        wanted = set(request.form.getlist("selected", type=int))
        selected = [t for t in museum.tickets if t.id in wanted]
        if not selected:
            return self._reply(errors=["Select at least one ticket first."])
            
        if action in ("bulk_price_preview", "bulk_price"):
            return self._change_prices(selected, commit=(action == "bulk_price"))
        if action in ("bulk_edit_preview", "bulk_edit"):
            return self._edit_tickets(museum, selected, commit=(action == "bulk_edit"))
        if action in ("bulk_copy_preview", "bulk_copy"):
            return self._copy_tickets(museum, selected, commit=(action == "bulk_copy"))
        if action == "bulk_exhibitions":
            return self._change_exhibitions(museum, selected)
        if action == "delete":
            for ticket in selected:
                self.session.delete(ticket)
            self.session.commit()
            flash(f"Deleted {len(selected)} ticket{'s' if len(selected) != 1 else ''}.")
            return self._reply(saved=True)
        abort(400)

    # --- add / edit tickets --------------------------------------------------
    def _save_ticket(self, museum, commit: bool):
        plan = plan_tickets(
            request.form, museum_id=museum.id, tickets=museum.tickets,
            exhibitions=museum.exhibitions, passes=self._passes(), today=date.today(),
            editing_id=request.form.get("ticket_id", type=int),
        )
        if commit and plan.can_save:
            for row in plan.rows:
                if row.target is not None:
                    ticket = row.target
                    for key, value in row.values.items():
                        setattr(ticket, key, value)
                else:
                    ticket = models.Ticket(museum_id=museum.id, **row.values)
                    self.session.add(ticket)
                ticket.exhibitions = list(plan.exhibitions)
            try:
                self.session.commit()
            except IntegrityError as error:
                self.session.rollback()
                plan.errors.append(f"The database rejected the ticket: {error.orig}")
            else:
                labels = {row.values["label"] for row in plan.rows}
                if len(labels) == 1:
                    label = labels.pop()
                    flash(f'Saved "{label}".' if len(plan.rows) == 1 else
                          f'Saved "{label}" with {len(plan.rows)} prices.')
                else:
                    flash(f"Created {len(labels)} tickets ({len(plan.rows)} seasonal prices).")
                return self._reply(saved=True)
        return self._reply(plan_rows=plan.rows, errors=plan.errors, warnings=plan.warnings)

    # --- several tickets at once ---------------------------------------------
    def _change_prices(self, selected, commit: bool):
        changes, errors = plan_price_change(
            selected, request.form.get("price_mode", ""), request.form.get("price_amount", "")
        )
        if commit and not errors:
            for change in changes:
                change.ticket.price = change.new
            self.session.commit()
            flash(f"Changed the price of {len(changes)} ticket{'s' if len(changes) != 1 else ''}.")
            return self._reply(saved=True)
        return self._reply(price_changes=changes, errors=errors)

    def _edit_tickets(self, museum, selected, commit: bool):
        edits, errors = plan_bulk_edit(
            request.form, selected, tickets=museum.tickets, exhibitions=museum.exhibitions,
            passes=self._passes(), today=date.today(),
        )
        if commit and not errors:
            for edit in edits:
                for key, value in edit.values.items():
                    setattr(edit.ticket, key, value)
                if edit.exhibitions is not None:
                    edit.ticket.exhibitions = list(edit.exhibitions)
            try:
                self.session.commit()
            except IntegrityError as error:
                self.session.rollback()
                errors.append(f"The database rejected the change: {error.orig}")
            else:
                flash(f"Changed {len(edits)} ticket{'s' if len(edits) != 1 else ''}.")
                return self._reply(saved=True)
        return self._reply(ticket_edits=edits, errors=errors)

    def _copy_tickets(self, museum, selected, commit: bool):
        copies, errors, warnings = plan_bulk_copy(
            request.form, selected, tickets=museum.tickets, exhibitions=museum.exhibitions,
            passes=self._passes(), today=date.today(),
        )
        if commit and not errors:
            for copy in copies:
                ticket = models.Ticket(museum_id=museum.id, **copy.values)
                ticket.exhibitions = list(copy.exhibitions)
                self.session.add(ticket)
            try:
                self.session.commit()
            except IntegrityError as error:
                self.session.rollback()
                errors.append(f"The database rejected the copies: {error.orig}")
            else:
                flash(f"Created {len(copies)} cop{'y' if len(copies) == 1 else 'ies'}.")
                return self._reply(saved=True)
        return self._reply(ticket_copies=copies, errors=errors, warnings=warnings)

    def _change_exhibitions(self, museum, selected):
        mode = request.form.get("exhibition_mode", "")
        wanted = set(request.form.getlist("bulk_exhibition_ids", type=int))
        chosen = [e for e in museum.exhibitions if e.id in wanted]
        if mode not in EXHIBITION_MODES:
            return self._reply(errors=["Choose what to do with the exhibitions."])
        if not chosen or len(chosen) != len(wanted):
            return self._reply(errors=["Pick at least one exhibition of this museum."])
        changed = change_exhibitions(selected, mode, chosen)
        self.session.commit()
        flash(f"Updated the exhibitions of {changed} ticket{'s' if changed != 1 else ''}.")
        return self._reply(saved=True)