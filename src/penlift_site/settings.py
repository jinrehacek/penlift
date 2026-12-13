"""Django settings, read from the environment.

PENLIFT_DATA           folder for the database and the secret key (default ~/.local/share/penlift)
PENLIFT_DATABASE_URL   postgres://user:password@host:5432/name; without it, SQLite in PENLIFT_DATA
PENLIFT_SECRET_KEY     signs sessions and tokens; without it, a key is generated once into PENLIFT_DATA
PENLIFT_ALLOWED_HOSTS  comma-separated host names the server answers to (default: any)
PENLIFT_ACCOUNTS       on: people sign up and log in; off (default): one implicit user, no login
PENLIFT_SMTP_URL       smtp://user:password@host:587 (STARTTLS) or smtps://...:465; without it, mail goes to the log
PENLIFT_EMAIL_FROM     sender address for account mail
PENLIFT_SECURE_COOKIES on: session and CSRF cookies only over HTTPS (default: on when accounts are on)
PENLIFT_GOOGLE_CLIENT_ID, PENLIFT_GOOGLE_CLIENT_SECRET
                       an OAuth client from Google Cloud: adds "Continue with Google" to the login page
"""

import os
import secrets
import urllib.parse
from pathlib import Path


def default_data():
    return os.environ.get("PENLIFT_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "penlift"
    )


def flag(name, default=False):
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    if value in ("1", "on", "true", "yes"):
        return True
    if value in ("0", "off", "false", "no"):
        return False
    raise ValueError(f"{name} must be on or off")


DATA_DIR = Path(default_data())
DATA_DIR.mkdir(parents=True, exist_ok=True)
SRC_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = SRC_DIR.parent / "web"

# Read by `penlift serve`; the server hands the mode to each request, so tests can run both modes in one process.
ACCOUNTS = flag("PENLIFT_ACCOUNTS")


def database(url):
    if not url:
        # A transaction that reads and then writes can't wait for another writer in SQLite's default mode: it
        # fails at once with "database is locked". Taking the write lock at BEGIN makes it wait its turn instead,
        # which a folder of uploads arriving together needs.
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATA_DIR / "penlift.sqlite3",
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
        }
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("postgres", "postgresql"):
        raise ValueError("PENLIFT_DATABASE_URL must be a postgres:// URL")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": urllib.parse.unquote(u.path.lstrip("/")),
        "USER": urllib.parse.unquote(u.username or ""),
        "PASSWORD": urllib.parse.unquote(u.password or ""),
        "HOST": u.hostname or "",
        "PORT": str(u.port or ""),
        "CONN_HEALTH_CHECKS": True,
    }


def secret_key():
    if key := os.environ.get("PENLIFT_SECRET_KEY"):
        return key
    path = DATA_DIR / "secret_key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text().strip()
    key = secrets.token_urlsafe(50)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    return key


def mailer(url):
    """The mail backend from one URL; no URL means mail is printed to the log."""
    if not url:
        return {"BACKEND": "django.core.mail.backends.console.EmailBackend"}
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("smtp", "smtps"):
        raise ValueError("PENLIFT_SMTP_URL must be an smtp:// or smtps:// URL")
    return {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": u.hostname or "",
            "port": u.port or (465 if u.scheme == "smtps" else 587),
            "username": urllib.parse.unquote(u.username or ""),
            "password": urllib.parse.unquote(u.password or ""),
            "use_ssl": u.scheme == "smtps",
            "use_tls": u.scheme == "smtp",
            "timeout": 20,
        },
    }


DEBUG = False
SECRET_KEY = secret_key()
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("PENLIFT_ALLOWED_HOSTS", "*").split(",") if h.strip()]
DATABASES = {"default": database(os.environ.get("PENLIFT_DATABASE_URL"))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# The same apps in both modes, so one database works in either and the schema is always migrated.
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "allauth",
    "allauth.account",
    "allauth.headless",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
    "penlift_site",
    "notes",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "penlift_site.middleware.no_store",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "penlift_site.middleware.basic_auth",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "penlift_site.middleware.require_user",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "penlift_site.urls"
APPEND_SLASH = False  # /n/<id> without the slash stays a 404, as the editor's relative URLs need the slash
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [SRC_DIR / "penlift_site" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# The admin's own files, and the compiled frontend in web/dist (see package.json)
STATIC_URL = "/static/"
STATICFILES_DIRS = [WEB_DIR / "dist"] if (WEB_DIR / "dist").is_dir() else []
WHITENOISE_USE_FINDERS = True  # served straight from the apps and web/dist, no collectstatic step
WHITENOISE_MAX_AGE = 0

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
LOGIN_URL = "/login"
SECURE_COOKIES = flag("PENLIFT_SECURE_COOKIES", ACCOUNTS)
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_COOKIES
SESSION_COOKIE_SAMESITE = "Lax"
# A login lasts until the browser closes, unless the login form's "keep me logged in" box asks for a month.
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_AGE = 30 * 24 * 3600

# allauth: email and password only, verified by a code typed into the page. An emailed link would open the
# default browser, which on a phone does not share cookies with the installed app.
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ("browser",)
HEADLESS_FRONTEND_URLS = {
    "account_signup": "/signup",
    "account_confirm_email": "/verify",
    "account_reset_password": "/reset",
    "account_reset_password_from_key": "/reset",
    # Google sends people back to the login page with ?error= when a sign-in fails; it then shows why.
    "socialaccount_login_error": "/login",
    "socialaccount_signup": "/login",
}
ACCOUNT_ADAPTER = "penlift_site.adapter.AccountAdapter"
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*"]
ACCOUNT_USER_MODEL_USERNAME_FIELD = "username"
ACCOUNT_UNIQUE_EMAIL = True
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED = True
ACCOUNT_PASSWORD_RESET_BY_CODE_ENABLED = True
ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION = True
ACCOUNT_EMAIL_SUBJECT_PREFIX = "[Penlift] "
ACCOUNT_RATE_LIMITS = {
    "signup": "5/h/ip",
    "login": "30/m/ip",
    "login_failed": "10/m/ip,5/5m/key",
    "reset_password": "5/h/ip,3/h/key",
    "reauthenticate": "5/5m/user",  # also guards the password that deletes an account
}
# The client address is REMOTE_ADDR: behind a proxy, waitress already takes it from X-Forwarded-For
# (PENLIFT_TRUSTED_PROXY), so allauth must not read that header a second time.
ALLAUTH_TRUSTED_PROXY_COUNT = 0

# Sign in with Google, when the operator has set up an OAuth client. Google confirms the address, so these
# accounts need no emailed code. Someone who already has an account with that address is logged into it;
# allauth wipes its password first if the address was never confirmed, so whoever typed it in can't share it.
# Signups follow the same server switch as email signups.
GOOGLE_CLIENT_ID = os.environ.get("PENLIFT_GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("PENLIFT_GOOGLE_CLIENT_SECRET", "").strip()
SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APPS": [{"client_id": GOOGLE_CLIENT_ID, "secret": GOOGLE_CLIENT_SECRET}]
        if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET
        else [],
        "SCOPE": ["openid", "email"],
        "AUTH_PARAMS": {"prompt": "select_account"},
    }
}
SOCIALACCOUNT_ADAPTER = "penlift_site.adapter.SocialAccountAdapter"
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
SOCIALACCOUNT_STORE_TOKENS = False
# The address Google returns to is built from the request; behind an HTTPS proxy the request says http.
ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https" if SECURE_COOKIES else "http"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

MAILERS = {"default": mailer(os.environ.get("PENLIFT_SMTP_URL"))}
DEFAULT_FROM_EMAIL = os.environ.get("PENLIFT_EMAIL_FROM") or "Penlift <penlift@localhost>"
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# the views check upload size themselves, against the limit in library.MAX_UPLOAD
DATA_UPLOAD_MAX_MEMORY_SIZE = None
CSRF_FAILURE_VIEW = "penlift_site.views.csrf_failure"
USE_TZ = True
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {"django.request": {"level": "ERROR"}},  # not every 404 and 401, only crashes
}
