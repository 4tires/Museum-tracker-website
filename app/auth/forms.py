from datetime import date

from flask import request
from flask_security import RegisterFormV2
from flask_wtf import FlaskForm
from wtforms import BooleanField, DateField, SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, Length, ValidationError

from ..countries import COUNTRY_NAME_CHOICES
from ..municipalities import MunicipalityFields


def _not_in_the_future(form, field):
    if field.data and field.data > date.today():
        raise ValidationError("A birth date can't be in the future.")


class PersonFields(MunicipalityFields):
    """What a user says about themselves, at registration and when editing their account."""

    first_name = StringField("First name", validators=[DataRequired(), Length(max=50)])
    last_name = StringField("Last name", validators=[DataRequired(), Length(max=50)])
    birth_date = DateField("Birth date", validators=[DataRequired(), _not_in_the_future])
    is_student = BooleanField("Student")
    resident_country = SelectField("Country of residence", choices=COUNTRY_NAME_CHOICES, default="PT")


class ExtendedRegisterForm(PersonFields, RegisterFormV2):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fill_municipalities(submitted=request.method == "POST")

    def validate(self, **kwargs):
        ok = super().validate(**kwargs)
        return self.validate_municipality() and ok


class AccountForm(PersonFields, FlaskForm):
    submit = SubmitField("Save changes")

    def __init__(self, user, **kwargs):
        super().__init__(obj=user, **kwargs)
        self.fill_municipalities(user.resident_municipality, submitted=request.method == "POST")

    def validate(self, extra_validators=None):
        ok = super().validate(extra_validators)
        return self.validate_municipality() and ok
