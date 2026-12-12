"""One-off library exports through both local and remote workers."""

import io
import json
import zipfile

import pikepdf

from test_accounts import accounts, settings_override, sign_up  # noqa: F401
from test_server import lib, listen, start, upload_pdf  # noqa: F401


def test_download_order_and_cleanup(lib, tmp_path):  # noqa: F811
    first = upload_pdf(lib, tmp_path, "First", 1)
    second = upload_pdf(lib, tmp_path, "Second", 2)
    before = lib.json("GET", "/api/notes")
    notes = tmp_path / "data" / "notes"
    originals = {p: p.read_bytes() for p in notes.rglob("*") if p.is_file()}
    parts = [{"note": second}, {"note": first}]
    response = lib.post("/api/compose", {"name": "Study", "parts": parts, "download": True})
    assert response.status == 200
    assert response.headers.get_filename() == "Study.pdf"
    assert response.headers["Content-Type"] == "application/pdf"
    with pikepdf.open(io.BytesIO(response.data)) as pdf, pdf.open_outline() as outline:
        assert len(pdf.pages) == 3
        assert [entry.title for entry in outline.root] == ["Second", "First"]
        for entry, page in zip(outline.root, (0, 2), strict=True):
            dest = entry.destination
            assert isinstance(dest, pikepdf.Array)
            assert pdf.pages.index(dest[0]) == page
    assert lib.json("GET", "/api/notes") == before
    assert {p.name for p in notes.iterdir()} == {first, second}
    assert {p: p.read_bytes() for p in notes.rglob("*") if p.is_file()} == originals


def test_download_rejects_another_owner(lib, start, tmp_path):  # noqa: F811
    private = upload_pdf(lib, tmp_path, "Private", 1)
    other = start(data=str(tmp_path / "data"), test_username="other-reader")
    response = other.post("/api/compose", {"parts": [{"note": private}], "download": True})
    assert response.status == 404


def test_archive_is_private(accounts, tmp_path):  # noqa: F811
    alice, bob = accounts(), accounts()
    assert alice.get("/privacy").status == 200
    assert alice.get("/api/account/archive").status == 401
    email = sign_up(alice)
    sign_up(bob)
    mine = upload_pdf(alice, tmp_path, "Mine", 1)
    theirs = upload_pdf(bob, tmp_path, "Theirs", 1)
    alice.post("/api/settings", {"clearEnds": True})
    response = alice.get("/api/account/archive")
    assert response.status == 200
    assert response.headers["Cache-Control"] == "no-store"
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        manifest = json.loads(archive.read("library.json"))
        assert manifest["email"] == email
        assert manifest["settings"]["clearEnds"]
        assert [n["id"] for n in manifest["notes"]] == [mine]
        assert archive.read(f"notes/{mine}/source.pdf") == (tmp_path / "Mine.pdf").read_bytes()
        assert archive.read(f"notes/{mine}/note.ink.json")
        assert all(theirs not in path for path in archive.namelist())


def test_no_account_archive_in_single_user_mode(lib):  # noqa: F811
    assert lib.get("/api/account/archive").status == 404


def test_download_ignores_quota(accounts, tmp_path):  # noqa: F811
    from django.contrib.auth import get_user_model

    from penlift_site.models import Quota

    c = accounts()
    email = sign_up(c)
    note = upload_pdf(c, tmp_path, "Full", 2)
    Quota.objects.filter(user=get_user_model().objects.get(email=email)).update(limit=1)
    response = c.post("/api/compose", {"name": "Out", "parts": [{"note": note}], "download": True})
    assert response.status == 200
    with pikepdf.open(io.BytesIO(response.data)) as pdf:
        assert len(pdf.pages) == 2
    assert c.post("/api/compose", {"name": "Kept", "parts": [{"note": note}]}).status == 413
