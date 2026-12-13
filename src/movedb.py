"""Move a library's database from SQLite to the configured database (Postgres, through PENLIFT_DATABASE_URL).

`penlift serve` keeps its database in penlift.sqlite3 in the data folder. The hosted setup (compose.yaml) uses
Postgres. `penlift move-db FILE` copies everything from FILE into the configured database: users with their email
addresses and Google links, notes and who owns them, folders, settings, quotas and the server settings. Logins
(sessions) don't move, so everyone logs in again. The note files themselves stay where they are: copy the data
folder first.

The target must be empty, apart from what a fresh start creates. FILE isn't changed: a copy of it is brought up to
the current schema and read.
"""

import contextlib
import os
import shutil
import tempfile

# Not data a user made: Django rebuilds content types and permissions on migrate, logins end with the move.
SKIP = ["contenttypes", "auth.permission", "sessions", "admin.logentry"]


class NotEmpty(Exception):
    pass


def _counts(models, alias):
    return {m._meta.label: m._default_manager.using(alias).count() for m in models}


def move(sqlite_file):
    """Copies sqlite_file's data into the default database; returns rows copied per model."""
    import serve

    serve.setup()  # the target: migrated, with the implicit user
    from django.apps import apps
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.db import connections, transaction

    from notes.models import Folder, Note
    from penlift_site.middleware import IMPLICIT_USER

    users = get_user_model().objects
    if users.exclude(username=IMPLICIT_USER).exists() or Note.objects.exists() or Folder.objects.exists():
        raise NotEmpty("the target database already has users or notes")
    with tempfile.TemporaryDirectory() as tmp:
        source = os.path.join(tmp, "source.sqlite3")
        shutil.copyfile(sqlite_file, source)
        connections.settings["source"] = connections.configure_settings(
            {
                "default": connections.settings["default"],
                "source": {"ENGINE": "django.db.backends.sqlite3", "NAME": source},
            }
        )["source"]
        try:
            call_command("migrate", database="source", interactive=False, verbosity=0)
            dump = os.path.join(tmp, "data.json")
            with open(dump, "w") as f:
                call_command(
                    "dumpdata",
                    database="source",
                    natural_foreign=True,
                    exclude=SKIP,
                    stdout=f,
                    verbosity=0,
                )
            models = [
                m
                for m in apps.get_models()
                if m._meta.app_label not in ("contenttypes", "sessions", "admin") and m._meta.label != "auth.Permission"
            ]
            expected = _counts(models, "source")
            with transaction.atomic():
                # the target's own implicit user would clash with the source's by name; the source's takes its place
                users.filter(username=IMPLICIT_USER).delete()
                call_command("loaddata", dump, verbosity=0)  # also resets Postgres sequences past the copied ids
            copied = _counts(models, "default")
        finally:
            with contextlib.suppress(Exception):
                connections["source"].close()
            del connections.settings["source"]
    missing = {label: (n, copied[label]) for label, n in expected.items() if copied[label] < n}
    if missing:
        raise RuntimeError(f"rows missing after the move: {missing}")
    return {label: n for label, n in copied.items() if n}
