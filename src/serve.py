"""penlift server: a library of notes plus the ink editor, as a Django app under waitress.

  penlift serve [--data DIR] [--host 127.0.0.1] [--port 8765]   library (upload, list, open, export)
  penlift edit note.sdocx                                        one file, no library
  penlift admin EMAIL                                            create an admin account (accounts on)

PENLIFT_ACCOUNTS       on: sign-up and login with email; the first admin takes over the notes already there
PENLIFT_PASSWORD       require HTTP Basic auth (any user name); ignored when accounts are on
PENLIFT_TRUSTED_PROXY  the reverse proxy's address, or * when only the proxy can reach the port; the app then
                       takes the client address, host and https scheme from the proxy's X-Forwarded-* headers
The database and the other settings are described in penlift_site/settings.py.
"""

import argparse
import contextlib
import getpass
import logging
import os
import sys
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ink as inkmod  # noqa: E402

_ready = False
log = logging.getLogger("penlift")


def setup():
    """Load Django, bring the database schema up to date and make sure the implicit user exists."""
    global _ready
    if _ready:
        return
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "penlift_site.settings")
    import django

    django.setup()
    from django.contrib.auth import get_user_model
    from django.core.management import call_command

    from penlift_site.middleware import IMPLICIT_USER

    call_command("migrate", interactive=False, verbosity=0)
    user, created = get_user_model().objects.get_or_create(username=IMPLICIT_USER)
    if created:
        user.set_unusable_password()
        user.save()
    _ready = True


def application(lib, password=None, *, accounts=False, test_username=None):
    """The Django WSGI app, handed this server's library, password and mode through the environ."""
    from django.core.wsgi import get_wsgi_application

    django_app = get_wsgi_application()

    def app(environ, start_response):
        environ["penlift.library"] = lib
        environ["penlift.password"] = password
        environ["penlift.accounts"] = accounts
        if test_username is not None:
            environ["penlift.test_username"] = test_username
        return django_app(environ, start_response)

    return app


def first_admin():
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(is_superuser=True, is_active=True).order_by("pk").first()


def hand_over(lib):
    """Accounts on: the first admin owns the notes from single-user mode. Safe to repeat on every start.

    Folders on disk without a database row are adopted only the first time. Later, such a folder belonged to a
    deleted user or note, so it moves to orphans/ where nobody can open it, rather than to the admin.
    """
    from django.contrib.auth import get_user_model
    from django.db import transaction

    from notes.models import Folder, Note, UserSettings
    from penlift_site.middleware import IMPLICIT_USER
    from penlift_site.models import Instance

    admin = first_admin()
    if admin is None:
        log.warning("accounts are on but there is no admin yet: create one with `penlift admin EMAIL`")
        return None
    implicit = get_user_model().objects.get(username=IMPLICIT_USER)
    with transaction.atomic():
        Note.objects.filter(owner=implicit).update(owner=admin)
        Folder.objects.filter(owner=implicit).update(owner=admin)
        if not UserSettings.objects.filter(user=admin).exists():
            UserSettings.objects.filter(user=implicit).update(user=admin)
    instance = Instance.get()
    if instance.notes_adopted:
        lib.set_aside_orphans()
    else:
        lib.adopt(admin.pk)
        instance.notes_adopted = True
        instance.save(update_fields=["notes_adopted"])
    return admin


def create_admin(email, password):
    """An admin account whose email counts as verified, so it can log in without a mail server."""
    setup()
    from allauth.account.models import EmailAddress
    from django.contrib.auth import get_user_model, password_validation
    from django.db import transaction

    email = email.strip().lower()  # allauth looks addresses up in lower case
    if "@" not in email:
        raise ValueError("not an email address")
    if EmailAddress.objects.filter(email__iexact=email).exists():
        raise ValueError("an account with that email exists already")
    user = get_user_model()(username=email[:150], email=email, is_staff=True, is_superuser=True)
    password_validation.validate_password(password, user)
    with transaction.atomic():
        user.set_password(password)
        user.save()
        EmailAddress.objects.create(user=user, email=email, primary=True, verified=True)
    return user


def make_server(
    data=None, single=None, password=None, host="127.0.0.1", port=8765, *, accounts=None, test_username=None
):
    import waitress

    setup()
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.contrib.auth.hashers import make_password

    import cache
    from library import MAX_UPLOAD, Library
    from penlift_site.middleware import IMPLICIT_USER
    from worker import cache_root

    if accounts is None:
        accounts = settings.ACCOUNTS
    if accounts and single:
        raise ValueError("`penlift edit` has no accounts")
    users = get_user_model().objects
    if test_username is not None:
        # Socket tests can exercise ownership without logging in.
        users.get_or_create(username=test_username, defaults={"password": make_password(None)})
    lib = Library(data, accounts=accounts)
    if single:
        lib.add_single(single)
    if data and accounts:
        hand_over(lib)
    elif data:
        lib.adopt(users.get(username=IMPLICIT_USER).pk)
    cache.start(str(cache_root()))
    proxy = {}
    if trusted := os.environ.get("PENLIFT_TRUSTED_PROXY"):
        proxy = {
            "trusted_proxy": trusted,
            "trusted_proxy_headers": "x-forwarded-for x-forwarded-host x-forwarded-proto",
            "clear_untrusted_proxy_headers": True,
        }
    return waitress.create_server(
        application(lib, password, accounts=accounts, test_username=test_username),
        host=host,
        port=port,
        threads=8,  # the editor fetches page ranges in parallel while a slow request (export, first search) runs
        max_request_body_size=MAX_UPLOAD,
        ident="penlift",
        **proxy,
    )


def bound_port(srv):
    return int(srv.effective_port)  # waitress reports it as a string


def stop(srv):
    srv.close()
    srv.task_dispatcher.shutdown()


def serve(host, port, open_browser, password=None, data=None, single=None):
    from django.conf import settings

    srv = make_server(data, single, password, host, port, accounts=settings.ACCOUNTS and not single)
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, bound_port(srv))  # noqa: S104 (only builds the URL)
    print("penlift at", url, flush=True)
    if not (settings.WEB_DIR / "dist" / "editor.js").exists():
        print("warning: the frontend is not built; run `npm ci && npm run build` first", flush=True)
    if settings.ACCOUNTS and not single:
        if password:
            print("warning: PENLIFT_PASSWORD is ignored while accounts are on", flush=True)
        if settings.DATABASES["default"]["ENGINE"].endswith("sqlite3"):
            print("note: accounts are on with SQLite; set PENLIFT_DATABASE_URL to use Postgres", flush=True)
    elif host not in ("127.0.0.1", "localhost", "::1") and not password:
        print(
            f"warning: listening on {host} without PENLIFT_PASSWORD; anyone who can reach it can read and change notes",
            flush=True,
        )
    if open_browser:
        webbrowser.open(url)
    with contextlib.suppress(KeyboardInterrupt):  # Ctrl+C, and docker stop (STOPSIGNAL SIGINT)
        srv.run()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", help="edit just this .sdocx / .ink.json (no library)")
    ap.add_argument("--data", default=None)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args(argv)
    pw = os.environ.get("PENLIFT_PASSWORD") or None
    if a.data:
        os.environ["PENLIFT_DATA"] = os.path.abspath(a.data)
    if a.src:
        os.environ["PENLIFT_ACCOUNTS"] = "off"  # one file on your own machine: no login
        path = a.src
        if path.endswith(".sdocx"):
            cand = inkmod.stem(path) + ".ink.json"
            path = cand if os.path.exists(cand) else inkmod.extract(path)
        serve(a.host, a.port, not a.no_open, pw, single=path)
    else:
        setup()
        from django.conf import settings

        serve(a.host, a.port, not a.no_open, pw, data=str(settings.DATA_DIR))


def admin_main(email, password_file=None):
    """`penlift admin EMAIL`: the password comes from the file, or is asked for twice."""
    if password_file:
        with open(password_file) as f:
            password = f.read().strip()
    else:
        password = getpass.getpass("Password: ")
        if getpass.getpass("Again: ") != password:
            sys.exit("the passwords differ")
    from django.core.exceptions import ValidationError

    try:
        user = create_admin(email, password)
    except ValidationError as exc:
        sys.exit("\n".join(exc.messages))
    except ValueError as exc:
        sys.exit(str(exc))
    from django.conf import settings

    from library import Library

    if settings.ACCOUNTS and hand_over(Library(str(settings.DATA_DIR), accounts=True)) == user:
        print(f"admin {user.email} created; it owns the notes already in {settings.DATA_DIR}")
    else:
        print(f"admin {user.email} created")


if __name__ == "__main__":
    main()
