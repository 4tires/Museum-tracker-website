import os

from dotenv import load_dotenv

load_dotenv()

basedir = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + os.path.join(basedir, "museums.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SECURITY_PASSWORD_SALT = os.environ.get("SECURITY_PASSWORD_SALT", "dev-only-salt")
    SECURITY_PASSWORD_HASH = "argon2"
    # Walking times between museums (museums/walking.py); without a key the planner keeps its default.
    OPENROUTESERVICE_API_KEY = os.environ.get("OPENROUTESERVICE_API_KEY")
    SECURITY_REGISTERABLE = True
    SECURITY_USERNAME_ENABLE = False
    SECURITY_USERNAME_REQUIRED = False
    SECURITY_SEND_REGISTER_EMAIL = False
    # SECURITY_CONFIRMABLE = True
    SECURITY_CHANGEABLE = True
    SECURITY_POST_CHANGE_VIEW = "/me"
    # "Forgot your password?" needs a way to send email, so it is on only when
    # MAIL_SERVER is set in .env.
    MAIL_SERVER = os.environ.get("MAIL_SERVER")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER")
    SECURITY_EMAIL_SENDER = MAIL_DEFAULT_SENDER
    SECURITY_RECOVERABLE = bool(MAIL_SERVER)
    SECURITY_SEND_PASSWORD_CHANGE_EMAIL = bool(MAIL_SERVER)