"""The HTTP contract the editor, the library page and the service worker rely on.

Each test talks to a real server on a free port, through a client that keeps cookies and sends the CSRF
token the way the pages do.
"""

import base64
import http.client
import json
import os
import re
import threading
import urllib.parse
import uuid
from dataclasses import dataclass
from email.message import Message

import cairo
import pikepdf
import pytest

import serve as server


def make_pdf(path, pages=2):
    """A text PDF with a bookmark per page, so text lines, the text box and chapters all have data."""
    surface = cairo.PDFSurface(path, 595, 842)
    ctx = cairo.Context(surface)
    ctx.select_font_face("Sans")
    ctx.set_font_size(11)
    for _ in range(pages):
        for row in range(40):
            ctx.move_to(72, 90 + row * 16)
            ctx.show_text("lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod")
        surface.show_page()
    surface.finish()
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        with pdf.open_outline() as outline:
            for i in range(pages):
                outline.root.append(pikepdf.OutlineItem(f"Chapter {i + 1}", i))
        pdf.save(path)


@dataclass
class Response:
    status: int
    headers: Message
    data: bytes


class Client:
    def __init__(self, port, password=None):
        self.port, self.cookies = port, {}
        self.auth = "Basic " + base64.b64encode(f"me:{password}".encode()).decode() if password else None

    def request(self, method, path, body=None, headers=None):
        h = dict(headers or {})
        if self.auth:
            h["Authorization"] = self.auth
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if method != "GET" and "csrftoken" in self.cookies and "X-CSRFToken" not in h:
            h["X-CSRFToken"] = self.cookies["csrftoken"]
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        conn.request(method, path, body=body, headers=h)
        raw = conn.getresponse()
        r = Response(raw.status, raw.headers, raw.read())
        for v in r.headers.get_all("Set-Cookie") or []:
            k, _, rest = v.partition("=")
            self.cookies[k.strip()] = rest.split(";")[0]
        conn.close()
        return r

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=b"", **kw):
        return self.request("POST", path, body, **kw)

    def json(self, method, path, body=b"", headers=None):
        r = self.request(method, path, body, headers)
        assert r.headers["Content-Type"] == "application/json", (r.status, r.data[:200])
        return r.status, json.loads(r.data)


@pytest.fixture
def start(tmp_path):
    running = []
    alice = f"alice-{uuid.uuid4().hex}"

    def go(data=None, single=None, password=None, *, test_username=alice):
        srv = server.make_server(
            data=data, single=single, password=password, host="127.0.0.1", port=0, test_username=test_username
        )
        t = threading.Thread(target=srv.run, daemon=True)
        t.start()
        running.append(srv)
        c = Client(server.bound_port(srv), password)
        c.get("/")  # the pages are what hand out the CSRF cookie
        return c

    yield go
    for srv in running:
        server.stop(srv)


@pytest.fixture
def lib(start, tmp_path):
    return start(data=str(tmp_path / "data"))


@pytest.fixture
def note(lib, tmp_path):
    pdf = tmp_path / "Lecture_241201_101010 (1).pdf"
    make_pdf(str(pdf))
    r = lib.post("/api/upload", pdf.read_bytes(), headers={"X-Filename": urllib.parse.quote(pdf.name)})
    assert r.status == 200, r.data
    return json.loads(r.data)["id"]


def test_static_files(lib):
    r = lib.get("/")
    assert (r.status, r.headers["Content-Type"]) == (200, "text/html; charset=utf-8")
    assert r.headers["Cache-Control"] == "no-store"
    assert b"<html" in r.data.lower()
    r = lib.get("/icon.svg")
    assert (r.status, r.headers["Content-Type"]) == (200, "image/svg+xml")
    for name in ("icon-192.png", "icon-512.png", "icon-maskable.png"):
        r = lib.get("/" + name)
        assert (r.status, r.headers["Content-Type"]) == (200, "image/png")
        assert r.headers.get_all("Cache-Control") == ["max-age=604800"]
    r = lib.get("/manifest.webmanifest")
    assert (r.status, r.headers["Content-Type"]) == (200, "application/manifest+json")
    r = lib.get("/sw.js")
    assert (r.status, r.headers["Content-Type"]) == (200, "text/javascript")
    assert r.headers["Service-Worker-Allowed"] == "/"


def test_unknown_paths_are_json_404(lib):
    for path in ("/nope", "/api/nope", "/n/", "/n/x", "/n/missing/", "/n/missing/ink", "/n/../etc/"):
        r = lib.get(path)
        assert r.status == 404, path
        assert r.headers["Content-Type"] == "application/json"
    assert lib.json("POST", "/n/missing/ink", b"{}")[0] == 404
    assert lib.json("POST", "/api/notes/missing/rename", {"name": "x"})[0] == 404


def test_upload_lists_and_names_the_note(lib, note):
    status, notes = lib.json("GET", "/api/notes")
    assert status == 200
    (n,) = notes
    assert n["id"] == note
    assert n["name"] == "Lecture"  # Samsung's timestamp and the browser's " (1)" are dropped
    assert (n["pages"], n["strokes"], n["source"]) == (2, 0, "source.pdf")
    assert isinstance(n["created"], float) and isinstance(n["modified"], float)


def test_upload_rejects_other_files(lib):
    status, body = lib.json("POST", "/api/upload", b"hello")  # default name upload.sdocx, not a zip
    assert (status, body) == (400, {"error": "not a Samsung Notes file"})
    status, body = lib.json("POST", "/api/upload", b"hello", headers={"X-Filename": "notes.txt"})
    assert (status, body) == (400, {"error": "only .sdocx and .pdf files"})
    assert lib.json("GET", "/api/notes") == (200, [])


def test_thumbnail(lib, note):
    r = lib.get(f"/api/notes/{note}/thumb.png")
    assert (r.status, r.headers["Content-Type"]) == (200, "image/png")
    assert r.headers.get_all("Cache-Control") == ["private, max-age=86400"]
    assert r.data.startswith(b"\x89PNG")
    assert lib.get("/api/notes/missing/thumb.png").status == 404


def test_editor_page_and_ink(lib, note):
    r = lib.get(f"/n/{note}/")
    assert (r.status, r.headers["Content-Type"]) == (200, "text/html; charset=utf-8")
    status, body = lib.json("GET", f"/n/{note}/ink")
    assert status == 200
    assert body["meta"]["name"] == "Lecture"
    assert body["meta"]["library"] is True
    assert body["meta"]["sizes"] == [[0.0, 0.0, 595.0, 842.0]] * 2
    assert len(body["ink"]["pages"]) == 2

    ink = body["ink"]
    ink["pages"][0]["strokes"].append({"tool": "pen", "color": "#001176", "width": 6.8, "pts": [[1, 2, 0.5]]})
    assert lib.json("POST", f"/n/{note}/ink", ink) == (200, {"saved": True})
    assert lib.json("GET", f"/n/{note}/ink")[1]["ink"] == ink
    assert lib.json("GET", "/api/notes")[1][0]["id"] == note


def test_text_box_and_chapters(lib, note):
    status, box = lib.json("GET", f"/n/{note}/textbox")
    assert status == 200
    assert 0.05 < box["x0"] < 0.2 < 0.5 < box["x1"] < 1
    status, chapters = lib.json("GET", f"/n/{note}/chapters")
    assert status == 200
    assert [(c["title"], c["path"]) for c in chapters] == [("Chapter 1", "Chapter 1"), ("Chapter 2", "Chapter 2")]


def test_page_images(lib, note):
    r = lib.get(f"/n/{note}/bg/1.png?dpi=144")
    assert (r.status, r.headers["Content-Type"]) == (200, "image/png")
    assert r.headers["Cache-Control"] == "no-store"
    assert r.data.startswith(b"\x89PNG")
    assert lib.get(f"/n/{note}/bg/0.png").status == 200  # the lowest tier by default
    for bad in ("bg/2.png", "bg/0.png?dpi=100", "bg/0.png?dpi=x", "bg/-1.png"):
        assert lib.get(f"/n/{note}/{bad}").status == 404, bad


def test_snapping(lib, note):
    ink = lib.json("GET", f"/n/{note}/ink")[1]["ink"]
    stroke = {
        "tool": "highlighter",
        "color": "#ffff00",
        "width": 20,
        "alpha": 0.4,
        "pts": [[100, 130, 1], [400, 131, 1]],
    }
    ink["pages"][0]["strokes"].append(stroke)
    status, body = lib.json("POST", f"/n/{note}/snap?mode=lines", ink)
    assert status == 200
    assert body["msg"].startswith("snapped ")
    assert len(body["ink"]["pages"]) == 2
    status, body = lib.json("POST", f"/n/{note}/unsnap", body["ink"])
    assert (status, body["msg"]) == (200, "restored hand-drawn highlights")
    status, body = lib.json("POST", f"/n/{note}/snapstroke", {"page": 0, "stroke": stroke, "mode": "smart"})
    assert status == 200
    assert "strokes" in body
    assert lib.json("POST", f"/n/{note}/snap", b"not json") == (400, {"error": "bad request"})


def test_export_and_download(lib, note):
    status, body = lib.json("POST", f"/n/{note}/export", {})
    assert status == 200
    assert (body["name"], body["url"], body["download"]) == ("Lecture.pdf", "exports/Lecture.pdf", True)
    r = lib.get(f"/n/{note}/exports/Lecture.pdf")
    assert (r.status, r.headers["Content-Type"]) == (200, "application/pdf")
    assert r.headers["Content-Disposition"] == "attachment; filename*=UTF-8''Lecture.pdf"
    assert r.data.startswith(b"%PDF")

    status, body = lib.json("POST", f"/n/{note}/export", {"chapter": 1})
    assert body["name"] == "Lecture - Chapter 2.pdf"
    assert body["url"] == "exports/Lecture%20-%20Chapter%202.pdf"
    assert lib.get(f"/n/{note}/" + body["url"]).status == 200

    assert lib.get(f"/n/{note}/exports/missing.pdf").status == 404
    for evil in ("..%2Fmeta.pdf", "..%2F..%2Fsource.pdf", "%2E%2E%2Fsource.pdf"):
        assert lib.get(f"/n/{note}/exports/{evil}").status == 404, evil


def test_rename_and_trash(lib, note, tmp_path):
    assert lib.json("POST", f"/api/notes/{note}/rename", {"name": "  Algebra  "}) == (200, {"ok": True})
    assert lib.json("GET", "/api/notes")[1][0]["name"] == "Algebra"
    assert lib.json("GET", f"/n/{note}/ink")[1]["meta"]["name"] == "Algebra"
    meta = tmp_path / "data" / "notes" / note / "meta.json"
    assert json.loads(meta.read_text())["name"] == "Algebra"
    assert lib.json("POST", f"/api/notes/{note}/delete") == (200, {"ok": True})
    assert lib.json("GET", "/api/notes") == (200, [])
    assert lib.get(f"/n/{note}/").status == 404
    assert (tmp_path / "data" / "trash" / note / "meta.json").exists()  # moved, never removed


def test_settings(lib):
    assert lib.json("GET", "/api/settings") == (200, {})
    s = {"favorites": [{"tool": "pen", "color": "#123456"}], "markerHidesPaper": False}
    assert lib.json("POST", "/api/settings", s) == (200, {"ok": True})
    assert lib.json("GET", "/api/settings") == (200, s)


def test_note_routes_hide_other_users_notes(start, tmp_path, lib, note):
    data = tmp_path / "data"
    ink = lib.json("GET", f"/n/{note}/ink")[1]["ink"]
    export = lib.json("POST", f"/n/{note}/export", {})[1]["url"]
    bob = start(data=str(data), test_username=f"bob-{uuid.uuid4().hex}")
    assert bob.json("GET", "/api/notes") == (200, [])

    note_dir = data / "notes" / note
    before = {p: p.read_bytes() for p in note_dir.rglob("*") if p.is_file()}
    routes = [
        ("GET", "/n/{}/", None),
        ("GET", "/n/{}/ink", None),
        ("GET", "/n/{}/textbox", None),
        ("GET", "/n/{}/chapters", None),
        ("GET", "/n/{}/bg/0.png", None),
        ("GET", "/n/{}/" + export, None),
        ("GET", "/api/notes/{}/thumb.png", None),
        ("POST", "/n/{}/ink", {**ink, "pages": []}),
        ("POST", "/n/{}/snap", ink),
        ("POST", "/n/{}/unsnap", ink),
        ("POST", "/n/{}/snapstroke", {"page": 0, "stroke": {}}),
        ("POST", "/n/{}/export", {"chapter": 0}),
        ("POST", "/api/notes/{}/rename", {"name": "Bob"}),
        ("POST", "/api/notes/{}/delete", b""),
    ]
    for method, path, body in routes:
        denied = bob.request(method, path.format(note), body)
        missing = bob.request(method, path.format("ffffffffffff"), body)
        assert denied.status == missing.status == 404, path
        assert denied.data == missing.data, path

    assert {p: p.read_bytes() for p in note_dir.rglob("*") if p.is_file()} == before
    assert lib.json("GET", "/api/notes")[1][0]["name"] == "Lecture"
    assert lib.get(f"/n/{note}/" + export).status == 200
    assert not (data / "trash" / note).exists()


def test_settings_are_per_user(start, tmp_path, lib, note, monkeypatch):
    import render

    recorded = []
    render_main = render.main

    def record_settings(*args, **kwargs):
        recorded.append(kwargs["marker_hides_paper"])
        return render_main(*args, **kwargs)

    bob = start(data=str(tmp_path / "data"), test_username=f"bob-{uuid.uuid4().hex}")
    favorites = {"favorites": [{"tool": "pen", "color": "#123456"}], "markerHidesPaper": False}
    assert lib.json("POST", "/api/settings", favorites) == (200, {"ok": True})
    assert bob.json("GET", "/api/settings") == (200, {})
    assert bob.json("POST", "/api/settings", {"markerHidesPaper": True}) == (200, {"ok": True})
    assert lib.json("GET", "/api/settings") == (200, favorites)

    pdf = tmp_path / "Bob.pdf"
    make_pdf(str(pdf), pages=1)
    status, uploaded = bob.json("POST", "/api/upload", pdf.read_bytes(), headers={"X-Filename": pdf.name})
    assert status == 200
    assert [n["id"] for n in lib.json("GET", "/api/notes")[1]] == [note]
    assert [n["id"] for n in bob.json("GET", "/api/notes")[1]] == [uploaded["id"]]
    monkeypatch.setattr(render, "main", record_settings)
    assert lib.post(f"/n/{note}/export").status == 200
    assert bob.post(f"/n/{uploaded['id']}/export").status == 200
    assert recorded == [False, True]


def test_adopts_existing_library_once(start, tmp_path, monkeypatch):
    import ink as inkmod

    server.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.hashers import make_password

    from notes.models import Note, UserSettings
    from penlift_site import middleware

    username = f"implicit-{uuid.uuid4().hex}"
    implicit = get_user_model().objects.create(username=username, password=make_password(None))
    monkeypatch.setattr(middleware, "IMPLICIT_USER", username)

    data = tmp_path / "data"
    nid = uuid.uuid4().hex[:12]
    d = data / "notes" / nid
    d.mkdir(parents=True)
    pdf = d / "source.pdf"
    make_pdf(str(pdf), pages=1)
    inkmod.from_pdf(str(pdf), str(d / "note"))
    meta = {"id": nid, "name": "Old note", "created": 123.0, "source": pdf.name, "info": {"pages": 1, "strokes": 0}}
    (d / "meta.json").write_text(json.dumps(meta))
    for bad_meta, add_ink in ((json.dumps(meta), False), ("{", True), ("[]", True)):
        partial = data / "notes" / uuid.uuid4().hex[:12]
        partial.mkdir()
        (partial / "meta.json").write_text(bad_meta)
        if add_ink:
            (partial / "note.ink.json").write_bytes((d / "note.ink.json").read_bytes())
    settings = {"favorites": [{"tool": "pen", "color": "#123456"}]}
    (data / "settings.json").write_text(json.dumps(settings))

    first = start(data=str(data), test_username=None)
    status, notes = first.json("GET", "/api/notes")
    assert status == 200
    (note,) = notes
    assert {key: note[key] for key in meta} == meta
    assert first.json("GET", "/api/settings") == (200, settings)

    (d / "meta.json").write_text(json.dumps({**meta, "name": "Changed on disk"}))
    (data / "settings.json").write_text("{}")
    restarted = start(data=str(data), test_username=None)
    assert restarted.json("GET", "/api/notes") == (200, notes)
    assert restarted.json("GET", f"/n/{nid}/ink")[1]["meta"]["name"] == "Old note"
    assert restarted.json("GET", "/api/settings") == (200, settings)

    assert Note.objects.get(pk=nid).owner_id == implicit.pk
    assert UserSettings.objects.filter(user_id=implicit.pk).count() == 1


def test_password(start, tmp_path):
    c = start(data=str(tmp_path / "data"), password="s3cret")
    assert c.get("/").status == 200
    for client in (Client(c.port), Client(c.port, "wrong")):
        r = client.get("/api/notes")
        assert r.status == 401
        assert r.headers["WWW-Authenticate"] == 'Basic realm="penlift"'
        assert client.post("/api/settings", b"{}").status == 401


def test_writes_need_the_csrf_token(lib):
    """A page on another site can make the browser post here, cookies and Basic auth included."""
    r = lib.request("POST", "/api/settings", b'{"x": 1}', headers={"X-CSRFToken": "forged"})
    stranger = Client(lib.port)
    r2 = stranger.post("/api/settings", b'{"x": 1}', headers={"Content-Type": "text/plain"})
    assert (r.status, r2.status) == (403, 403)
    assert json.loads(r.data) == {"error": "cross-site request refused"}
    assert lib.json("GET", "/api/settings") == (200, {})


def test_single_note_mode(start, tmp_path):
    pdf = str(tmp_path / "one.pdf")
    make_pdf(pdf, pages=1)
    import ink as inkmod

    path = inkmod.from_pdf(pdf, str(tmp_path / "one"))
    c = start(single=path)
    r = c.get("/")
    assert (r.status, r.headers["Location"]) == (302, "/n/local/")
    assert c.get("/api/notes").status == 404
    status, body = c.json("GET", "/n/local/ink")
    assert (body["meta"]["name"], body["meta"]["library"]) == ("one", False)
    status, body = c.json("POST", "/n/local/export", {})
    assert (status, body["name"], body["download"]) == (200, "one.pdf", False)
    assert os.path.exists(body["pdf"])
    assert c.json("POST", "/api/upload", b"x")[0] == 404
    assert re.fullmatch(r"/n/local/", r.headers["Location"])


def test_behind_an_https_proxy(start, tmp_path, monkeypatch):
    """Caddy terminates TLS: the browser's Origin is https://, the hop to the app is plain HTTP."""
    proxied = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "notes.example", "Origin": "https://notes.example"}
    direct = start(data=str(tmp_path / "a"))
    assert direct.post("/api/settings", b"{}", headers=proxied).status == 403  # headers from anyone are ignored
    monkeypatch.setenv("PENLIFT_TRUSTED_PROXY", "*")
    c = start(data=str(tmp_path / "b"))
    assert c.post("/api/settings", b'{"a": 1}', headers=proxied).status == 200
    assert c.json("GET", "/api/settings") == (200, {"a": 1})
