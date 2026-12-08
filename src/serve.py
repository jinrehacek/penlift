"""penlift server: a library of notes plus the ink editor, as a Django app under waitress.

  penlift serve [--data DIR] [--host 127.0.0.1] [--port 8765]   library (upload, list, open, export)
  penlift edit note.sdocx                                        one file, no library

PENLIFT_PASSWORD       require HTTP Basic auth (any user name)
PENLIFT_TRUSTED_PROXY  the reverse proxy's address, or * when only the proxy can reach the port; the app then
                       takes the client address, host and https scheme from the proxy's X-Forwarded-* headers
The database and the other settings are described in penlift_site/settings.py.
"""

import argparse
import contextlib
import os
import sys
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ink as inkmod  # noqa: E402

_ready = False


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


def application(lib, password=None, *, test_username=None):
    """The Django WSGI app, handed this server's library and password through the environ."""
    from django.core.wsgi import get_wsgi_application

    django_app = get_wsgi_application()

    def app(environ, start_response):
        environ["penlift.library"] = lib
        environ["penlift.password"] = password
        if test_username is not None:
            environ["penlift.test_username"] = test_username
        return django_app(environ, start_response)

    return app


def make_server(data=None, single=None, password=None, host="127.0.0.1", port=8765, *, test_username=None):
    import waitress

    setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.hashers import make_password

    from library import MAX_UPLOAD, Library
    from penlift_site.middleware import IMPLICIT_USER

    users = get_user_model().objects
    if test_username is not None:
        # Socket tests can exercise ownership before account authentication exists.
        users.get_or_create(username=test_username, defaults={"password": make_password(None)})
    lib = Library(data)
    if single:
        lib.add_single(single)
    if data:
        lib.adopt(users.get(username=IMPLICIT_USER).pk)
    proxy = {}
    if trusted := os.environ.get("PENLIFT_TRUSTED_PROXY"):
        proxy = {
            "trusted_proxy": trusted,
            "trusted_proxy_headers": "x-forwarded-for x-forwarded-host x-forwarded-proto",
            "clear_untrusted_proxy_headers": True,
        }
    return waitress.create_server(
        application(lib, password, test_username=test_username),
        host=host,
        port=port,
        threads=8,  # page images render in parallel while the editor scrolls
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
    srv = make_server(data, single, password, host, port)
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, bound_port(srv))  # noqa: S104 (only builds the URL)
    print("penlift at", url, flush=True)
    if host not in ("127.0.0.1", "localhost", "::1") and not password:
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
        path = a.src
        if path.endswith(".sdocx"):
            cand = inkmod.stem(path) + ".ink.json"
            path = cand if os.path.exists(cand) else inkmod.extract(path)
        serve(a.host, a.port, not a.no_open, pw, single=path)
    else:
        setup()
        from django.conf import settings

        serve(a.host, a.port, not a.no_open, pw, data=str(settings.DATA_DIR))


if __name__ == "__main__":
    main()
