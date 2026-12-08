"""Django settings, read from the environment.

PENLIFT_DATA           folder for the database and the secret key (default ~/.local/share/penlift)
PENLIFT_DATABASE_URL   postgres://user:password@host:5432/name; without it, SQLite in PENLIFT_DATA
PENLIFT_SECRET_KEY     signs sessions and tokens; without it, a key is generated once into PENLIFT_DATA
PENLIFT_ALLOWED_HOSTS  comma-separated host names the server answers to (default: any)
"""

import os
import secrets
import urllib.parse
from pathlib import Path


def default_data():
    return os.environ.get("PENLIFT_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "penlift"
    )


DATA_DIR = Path(default_data())
DATA_DIR.mkdir(parents=True, exist_ok=True)


def database(url):
    if not url:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": DATA_DIR / "penlift.sqlite3"}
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


DEBUG = False
SECRET_KEY = secret_key()
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("PENLIFT_ALLOWED_HOSTS", "*").split(",") if h.strip()]
DATABASES = {"default": database(os.environ.get("PENLIFT_DATABASE_URL"))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "notes"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "penlift_site.middleware.no_store",
    "penlift_site.middleware.basic_auth",
    "django.middleware.csrf.CsrfViewMiddleware",
    "penlift_site.middleware.implicit_user",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "penlift_site.urls"
APPEND_SLASH = False  # /n/<id> without the slash stays a 404, as the editor's relative URLs need the slash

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
