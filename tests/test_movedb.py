"""`penlift move-db`: a SQLite library's database copied into Postgres. Needs a Postgres server to make a scratch
database in: PENLIFT_TEST_POSTGRES=postgres://user:password@host:5432/postgres (CI sets it)."""

import json
import os
import subprocess
import sys
import urllib.parse
import uuid
from pathlib import Path

import pytest

ADMIN = os.environ.get("PENLIFT_TEST_POSTGRES", "")
pytestmark = pytest.mark.skipif(not ADMIN, reason="PENLIFT_TEST_POSTGRES is not set")
ROOT = Path(__file__).resolve().parent.parent

MAKE = """
import serve
serve.setup()
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from notes.models import Folder, Note, UserSettings
from penlift_site.models import Instance, Quota
U = get_user_model()
U.objects.create_user("gone", "gone@example.com", "x").delete()  # ids with a gap, as a real database has
a = U.objects.create_user("alice@example.com", "alice@example.com", "alice's long password", is_staff=True)
b = U.objects.create_user("bob@example.com", "bob@example.com", "bob's long password")
for u in (a, b):
    EmailAddress.objects.create(user=u, email=u.email, primary=True, verified=True)
term = Folder.objects.create(id="term00000001", owner=a, name="Term 1", created=1)
algebra = Folder.objects.create(id="algebra00001", owner=a, name="Algebra", parent=term, created=2)
Note.objects.create(id="lecture00001", owner=a, name="Lecture", created=1, source="source.pdf", info={"pages": 3},
                    folder=algebra)
Note.objects.create(id="bobsnote0001", owner=b, name="Bob's", created=2, source="source.sdocx", info={})
UserSettings.objects.create(user=a, data={"favs": [1], "unsaved": "ask"})
Quota.objects.create(user=b, limit=123)
Instance.objects.update_or_create(pk=1, defaults={"signups_open": True, "notes_adopted": True})
"""

CHECK = """
import json
import serve
serve.setup()
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from notes.models import Folder, Note, UserSettings
from penlift_site.models import Instance, Quota
U = get_user_model()
a, b = U.objects.get(email="alice@example.com"), U.objects.get(email="bob@example.com")
lecture, bobs = Note.objects.get(pk="lecture00001"), Note.objects.get(pk="bobsnote0001")
algebra = Folder.objects.get(pk="algebra00001")
new = U.objects.create_user("carol@example.com", "carol@example.com", "x")  # ids continue past the copied ones
folder = Folder.objects.create(id="carol0000001", owner=new, name="New", created=3)
print(json.dumps({
    "alice_password": a.check_password("alice's long password"),
    "alice_staff": a.is_staff,
    "verified": sorted(e.email for e in EmailAddress.objects.filter(verified=True)),
    "owners": [lecture.owner_id == a.pk, bobs.owner_id == b.pk],
    "folder_path": [lecture.folder.name, lecture.folder.parent.name, algebra.owner_id == a.pk],
    "settings": UserSettings.objects.get(user=a).data,
    "quota": Quota.objects.get(user=b).limit,
    "instance": [Instance.get().signups_open, Instance.get().notes_adopted],
    "new_user_id_is_fresh": new.pk > max(a.pk, b.pk),
    "implicit_users": U.objects.filter(username="penlift").count(),
}))
"""


def run(code_or_args, data, database=None, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PENLIFT_")}
    env.update(PENLIFT_DATA=str(data), PYTHONPATH=str(ROOT / "src"))
    if database:
        env["PENLIFT_DATABASE_URL"] = database
    args = code_or_args if isinstance(code_or_args, list) else ["-c", code_or_args]
    return subprocess.run([sys.executable, *args], env=env, cwd=ROOT, capture_output=True, text=True, check=check)


@pytest.fixture
def scratch_database():
    import psycopg
    from psycopg import sql

    name = "penlift_move_" + uuid.uuid4().hex[:10]
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    u = urllib.parse.urlsplit(ADMIN)
    yield urllib.parse.urlunsplit(u._replace(path="/" + name))
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_move_sqlite_into_postgres(tmp_path, scratch_database):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    run(MAKE, old)
    moved = run([str(ROOT / "src" / "cli.py"), "move-db", str(old / "penlift.sqlite3")], new, scratch_database)
    assert "notes.Note" in moved.stdout and "Done." in moved.stdout
    result = json.loads(run(CHECK, new, scratch_database).stdout)
    assert result == {
        "alice_password": True,
        "alice_staff": True,
        "verified": ["alice@example.com", "bob@example.com"],
        "owners": [True, True],
        "folder_path": ["Algebra", "Term 1", True],
        "settings": {"favs": [1], "unsaved": "ask"},
        "quota": 123,
        "instance": [True, True],
        "new_user_id_is_fresh": True,
        "implicit_users": 1,
    }
    # a database with users in it is never overwritten
    again = run([str(ROOT / "src" / "cli.py"), "move-db", str(old / "penlift.sqlite3")], new, scratch_database, False)
    assert again.returncode != 0 and "already has users" in again.stderr
