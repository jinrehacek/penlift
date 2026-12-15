"""The HTTP contract the editor, the library page and the service worker rely on.

Each test talks to a real server on a free port, through a client that keeps cookies and sends the CSRF
token the way the pages do.
"""

import base64
import gzip
import hashlib
import http.client
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import zipfile
from dataclasses import dataclass
from email.message import Message
from pathlib import Path

import cairo
import pikepdf
import pytest

import serve as server
import worker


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
def listen():
    running = []

    def start(srv):
        t = threading.Thread(target=srv.run, daemon=True)
        t.start()
        running.append(srv)
        return server.bound_port(srv)

    yield start
    for srv in reversed(running):
        server.stop(srv)


@pytest.fixture(params=["local", "remote"])
def start(request, tmp_path, monkeypatch, listen):
    alice = f"alice-{uuid.uuid4().hex}"  # a fresh owner per test: the database outlives each test's library
    monkeypatch.setenv("PENLIFT_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("PENLIFT_WORKER_URL", raising=False)
    monkeypatch.setenv("PENLIFT_WORKER_TOKEN", "test-token")

    def go(data=None, single=None, password=None, *, test_username=alice):
        if request.param == "remote":
            port = listen(worker.make_server(data, port=0)) if data else 0
            monkeypatch.setenv("PENLIFT_WORKER_URL", f"http://127.0.0.1:{port}")
        srv = server.make_server(
            data=data, single=single, password=password, host="127.0.0.1", port=0, test_username=test_username
        )
        c = Client(listen(srv), password)
        c.get("/")  # the pages are what hand out the CSRF cookie
        return c

    return go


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


@pytest.mark.parametrize("env,value", [("PENLIFT_SDOCX_MAX_BYTES", "1024"), ("PENLIFT_SDOCX_MAX_ENTRIES", "1")])
def test_upload_checks_archive_limits(start, tmp_path, monkeypatch, env, value):
    monkeypatch.setenv(env, value)
    lib = start(data=str(tmp_path / "data"))
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("pageIdInfo.dat", b" " * 2048)
        z.writestr("other", b"")
    assert lib.json("POST", "/api/upload", archive.getvalue()) == (400, {"error": "Samsung Notes archive too large"})
    assert lib.json("GET", "/api/notes") == (200, [])
    assert list((tmp_path / "data" / "notes").iterdir()) == []


def test_upload_imports_sdocx(lib, tmp_path):
    pdf = tmp_path / "one.pdf"
    make_pdf(str(pdf), pages=1)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("pageIdInfo.dat", b"")
        z.write(pdf, "media/one.pdf")
    status, body = lib.json("POST", "/api/upload", archive.getvalue())
    assert status == 200
    assert lib.get(f"/api/notes/{body['id']}/thumb.png").data.startswith(b"\x89PNG")


def test_timed_out_task_kills_process_group(start, tmp_path, monkeypatch):
    pid_file = tmp_path / "child.pid"
    task = tmp_path / "slow_task.py"
    task.write_text(
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        "time.sleep(15)\n"
    )
    monkeypatch.setattr(worker, "TASK", task)
    monkeypatch.setenv("PENLIFT_WORKER_WALL_SECONDS", "1")
    lib = start(data=str(tmp_path / "data"))
    t0 = time.monotonic()
    assert lib.json("POST", "/api/upload", b"x", headers={"X-Filename": "slow.pdf"}) == (
        503,
        {"error": "note processing failed"},
    )
    assert time.monotonic() - t0 < 8
    child_status = Path("/proc") / pid_file.read_text() / "stat"
    for _ in range(20):
        try:
            if child_status.read_text().rsplit(")", 1)[1].split()[0] == "Z":
                break
        except FileNotFoundError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("worker task left a running subprocess")
    assert lib.json("GET", "/api/notes") == (200, [])


def test_worker_rejects_missing_token_and_paths_outside_notes(listen, tmp_path, monkeypatch):
    monkeypatch.setenv("PENLIFT_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("PENLIFT_WORKER_TOKEN", "test-token")
    data = tmp_path / "data"
    notes = data / "notes"
    notes.mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    (notes / "out").symlink_to(other, target_is_directory=True)
    (notes / "inside").mkdir()
    (notes / "inside" / "note.bg.pdf").symlink_to(other / "note.bg.pdf")
    make_pdf(str(other / "note.bg.pdf"), pages=1)
    client = Client(listen(worker.make_server(data, port=0)))
    assert client.post("/task", {"op": "sizes", "note": "inside"}).status == 403
    for path in ("../../other", str(other), "out", "inside"):
        assert (
            client.post("/task", {"op": "sizes", "note": path}, headers={"X-Penlift-Worker-Token": "test-token"}).status
            == 400
        )


def test_abandoned_job_dirs_are_swept(tmp_path, monkeypatch):
    monkeypatch.setenv("PENLIFT_WORKER_WALL_SECONDS", "10")
    jobs = tmp_path / "jobs"
    old, fresh = jobs / ("a" * 32), jobs / ("b" * 32)
    for d in (old, fresh):
        d.mkdir(parents=True)
        (d / "page.png").write_bytes(b"x")
    os.utime(old, (time.time() - 60, time.time() - 60))
    worker.LocalWorker(tmp_path, tmp_path)._sweep(jobs)
    assert not old.exists()
    assert (fresh / "page.png").exists()  # a client may still be reading it


def test_landlock_restricts_files(tmp_path):
    note = tmp_path / "note"
    output = tmp_path / "output"
    note.mkdir()
    output.mkdir()
    (note / "file").write_text("inside")
    (tmp_path / "outside").write_text("outside")
    script = """
import sys
from pathlib import Path
from worker_sandbox import restrict
note, output = (Path(p) for p in sys.argv[1:])
if not restrict(note, output, {}):
    sys.exit(77)
assert (note / 'file').read_text() == 'inside'
(output / 'result').write_text('ok')
for path, mode in ((note.parent / 'outside', 'r'), (note / 'file', 'w')):
    try:
        path.open(mode).close()
    except PermissionError:
        continue
    raise AssertionError(path)
"""
    run = subprocess.run(
        [sys.executable, "-B", "-c", script, str(note), str(output)],
        env={**os.environ, "PYTHONPATH": str(worker.TASK.parent)},
        capture_output=True,
        check=False,
        text=True,
        timeout=5,
    )
    if run.returncode == 77:
        pytest.skip("Landlock unavailable")
    assert run.returncode == 0, run.stderr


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
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True
    assert lib.json("GET", f"/n/{note}/ink")[1]["ink"] == ink
    assert lib.json("GET", "/api/notes")[1][0]["id"] == note


def test_lazy_ink(lib, note):
    base = f"/n/{note}/ink"
    ink = lib.json("GET", base)[1]["ink"]
    stroke = {"id": "a", "tool": "pen", "color": "#001176", "width": 6.8, "pts": [[1, 20, 0.5], [3, 9, 0.5]]}
    ink["pages"][1].update(paper="#ffffff", strokes=[stroke] * 50, images=[{"file": "a.png"}])
    version = lib.json("POST", base, ink)[1]["version"]
    headers = {"If-Match": version}
    outline = lib.json("GET", base + "/outline")[1]
    assert outline["meta"] == lib.json("GET", base)[1]["meta"]
    assert outline["ink"]["pages"] == [{}, {"paper": "#ffffff"}]
    assert (outline["colors"], outline["tops"]) == ({"#001176": 50}, [[], [9] * 50])
    url = base + "/pages"
    r = lib.get(url + "?page=1", headers={**headers, "Accept-Encoding": "gzip"})
    assert json.loads(gzip.decompress(r.data)) == ink["pages"][1]
    for key in ("-1", "2", "x"):
        assert lib.get(url + "?page=" + key, headers=headers).status in (400, 404)
    for bad in ([], {}, {"2": {"strokes": []}}, {"0": {}}, {"-1": {}}, {"x": {}}):
        assert lib.post(url, {"pages": bad}, headers=headers).status == 400
    patch = {"pages": {"0": {"strokes": [stroke]}}, "snap": "lines"}
    assert lib.post(url, patch).status == 409
    status, saved = lib.json("POST", url, patch, headers)
    assert status == 200 and saved["version"] != version
    assert lib.get(url + "?page=1", headers=headers).status == 409
    assert lib.post(url, {"pages": {"1": {"strokes": []}}}, headers=headers).status == 409
    assert lib.json("GET", base)[1]["ink"] == {**ink, "pages": [patch["pages"]["0"], ink["pages"][1]], "snap": "lines"}
    assert lib.json("GET", base + "/outline")[1]["colors"] == {"#001176": 51}


def test_saving_over_a_newer_version_is_refused(lib, note):
    _, body = lib.json("GET", f"/n/{note}/ink")
    old, ink = body["meta"]["version"], body["ink"]
    ink["pages"][0]["strokes"].append({"tool": "pen", "color": "#000", "width": 5, "pts": [[1, 2, 0.5]]})
    status, saved = lib.json("POST", f"/n/{note}/ink", ink, {"If-Match": old})
    assert status == 200 and saved["version"] != old
    assert lib.json("GET", f"/n/{note}/ink")[1]["meta"]["version"] == saved["version"]
    # a second copy of the note, still at the old version (kept offline, or another device), can't overwrite it
    stale = {**ink, "pages": [{**ink["pages"][0], "strokes": []}, ink["pages"][1]]}
    status, refused = lib.json("POST", f"/n/{note}/ink", stale, {"If-Match": old})
    assert (status, refused) == (409, {"error": "the note changed elsewhere", "version": saved["version"]})
    assert lib.json("GET", f"/n/{note}/ink")[1]["ink"] == ink
    # saving over it on purpose names the version it replaces; a save without If-Match (older pages) still works
    assert lib.json("POST", f"/n/{note}/ink", stale, {"If-Match": saved["version"]})[0] == 200
    assert lib.json("POST", f"/n/{note}/ink", ink)[0] == 200


def test_agent_search_reads_a_few_new_notes_at_a_time(lib, tmp_path):
    make_pdf(str(tmp_path / "l.pdf"))
    for i in range(5):
        r = lib.post("/api/upload", (tmp_path / "l.pdf").read_bytes(), headers={"X-Filename": f"Lecture {i}.pdf"})
        assert r.status == 200
    status, first = lib.json("GET", "/api/agent/search?q=sit%20AMET")
    assert status == 200 and first["searched"] == 3 and len(first["skipped"]) == 2
    assert len(first["hits"]) == 3 * 80 and first["hits"][0]["name"] == "Lecture 0"
    _, second = lib.json("GET", "/api/agent/search?q=sit%20AMET")
    assert second["searched"] == 5 and second["skipped"] == [] and len(second["hits"]) == 400
    assert lib.json("GET", "/api/agent/search?q=")[0] == 400


def test_text_box_and_chapters(lib, note):
    status, box = lib.json("GET", f"/n/{note}/textbox")
    assert status == 200
    assert 0.05 < box["x0"] < 0.2 < 0.5 < box["x1"] < 1
    status, chapters = lib.json("GET", f"/n/{note}/chapters")
    assert status == 200
    assert [(c["title"], c["path"]) for c in chapters] == [("Chapter 1", "Chapter 1"), ("Chapter 2", "Chapter 2")]


def test_background_pdf_in_ranges(lib, note):
    url = f"/n/{note}/" + lib.json("GET", f"/n/{note}/ink")[1]["meta"]["bg"]
    assert url.startswith(f"/n/{note}/bg.pdf?v=")
    whole = lib.get(url)
    assert (whole.status, whole.headers["Content-Type"]) == (200, "application/pdf")
    assert whole.headers["Accept-Ranges"] == "bytes"
    assert whole.data.startswith(b"%PDF")
    with pikepdf.open(io.BytesIO(whole.data)) as pdf:
        assert pdf.is_linearized  # page 1 first, so PDF.js needs fewer ranges to show it
    size = len(whole.data)

    def ranged(spec):
        return lib.request("GET", url, headers={"Range": spec})

    r = ranged("bytes=0-99")
    assert (r.status, r.data, r.headers["Content-Range"]) == (206, whole.data[:100], f"bytes 0-99/{size}")
    r = ranged("bytes=-10")  # the last ten bytes
    assert (r.status, r.data) == (206, whole.data[-10:])
    r = ranged(f"bytes=100-{size + 1000}")  # an end past the file stops at the file
    assert (r.status, r.data) == (206, whole.data[100:])
    assert r.headers["Content-Length"] == str(size - 100)
    r = ranged(f"bytes={size}-")
    assert (r.status, r.headers["Content-Range"]) == (416, f"bytes */{size}")
    assert ranged("bytes=0-1,5-9").status == 200  # several ranges: the whole file
    assert ranged("pages=1").status == 200


def test_scans_get_a_lighter_viewing_copy(lib, note, tmp_path):
    from test_viewcopy import scan_pdf

    pdf = scan_pdf(str(tmp_path / "scan.pdf"))
    r = lib.post("/api/upload", Path(pdf).read_bytes(), headers={"X-Filename": "scan.pdf"})
    scan = json.loads(r.data)["id"]
    assert lib.json("GET", f"/n/{scan}/ink")[1]["meta"]["bg"].startswith("bg.pdf?v=")  # meanwhile: the original
    for _ in range(100):  # made in the background
        bg = lib.json("GET", f"/n/{scan}/ink")[1]["meta"]["bg"]
        if bg.startswith("view.pdf"):
            break
        time.sleep(0.1)
    assert bg.startswith("view.pdf?dpi=150&v=")
    view, original = lib.get(f"/n/{scan}/{bg}"), lib.get(f"/n/{scan}/bg.pdf")
    assert view.status == 200 and len(view.data) < len(original.data) / 2
    with pikepdf.open(io.BytesIO(view.data)) as a, pikepdf.open(io.BytesIO(original.data)) as b:
        assert [p.mediabox for p in a.pages] == [p.mediabox for p in b.pages]
    r = lib.request("GET", f"/n/{scan}/{bg}", headers={"Range": "bytes=0-99"})
    assert (r.status, r.data) == (206, view.data[:100])
    # a text PDF gets none
    lib.get(f"/n/{note}/ink")
    time.sleep(0.5)
    assert lib.json("GET", f"/n/{note}/ink")[1]["meta"]["bg"].startswith("bg.pdf?v=")
    assert lib.get(f"/n/{note}/view.pdf").status == 404
    assert lib.get(f"/n/{scan}/view.pdf?dpi=300").status == 404  # only the resolutions Settings offers
    # Settings picks the resolution, or the original
    lib.json("POST", "/api/settings", {"scanDpi": 200})
    for _ in range(100):
        bg = lib.json("GET", f"/n/{scan}/ink")[1]["meta"]["bg"]
        if bg.startswith("view.pdf"):
            break
        time.sleep(0.1)
    assert bg.startswith("view.pdf?dpi=200&v=")
    with pikepdf.open(io.BytesIO(lib.get(f"/n/{scan}/{bg}").data)) as pdf:
        assert int(next(iter(pdf.pages[0].get_images().values())).Width) == 1653
    lib.json("POST", "/api/settings", {"scanDpi": 0})
    assert lib.json("GET", f"/n/{scan}/ink")[1]["meta"]["bg"].startswith("bg.pdf?v=")


def test_find_text(lib, note):
    status, r = lib.json("GET", f"/n/{note}/find?q=" + urllib.parse.quote("IPSUM  dolor"))
    assert status == 200 and not r["more"]
    assert len(r["hits"]) == 80  # 40 lines on each of 2 pages
    hit = r["hits"][0]
    assert (hit["page"], hit["before"], hit["match"]) == (0, "lorem", "ipsum dolor")
    assert hit["after"].startswith("sit amet")
    [[x0, y0, x1, y1]] = hit["rects"]
    assert 72 < x0 < x1 < 300 and 70 < y0 < y1 < 100  # PDF points from the top left
    assert r["hits"][-1]["page"] == 1
    status, r = lib.json("GET", f"/n/{note}/find?q=e")
    assert (len(r["hits"]), r["more"]) == (500, True)
    assert lib.json("GET", f"/n/{note}/find?q=%20")[0] == 400
    assert lib.json("GET", f"/n/{note}/find?q=" + "x" * 201)[0] == 400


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


def test_export_and_download(lib, note, tmp_path):
    status, body = lib.json("POST", f"/n/{note}/export", {})
    assert status == 200
    assert (body["name"], body["url"], body["download"]) == ("Lecture.pdf", "exports/Lecture.pdf", True)
    assert Path(body["pdf"]).is_relative_to(tmp_path / "cache")
    assert not (tmp_path / "data" / "notes" / note / "exports").exists()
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


def test_folders_nest_and_hold_notes(lib, note, tmp_path):
    assert lib.json("GET", "/api/folders") == (200, [])
    status, body = lib.json("POST", "/api/folders", {"name": "  Term   1 "})
    assert status == 200
    term = body["id"]
    week = lib.json("POST", "/api/folders", {"name": "Week 1", "parent": term})[1]["id"]
    folders = {f["id"]: f for f in lib.json("GET", "/api/folders")[1]}
    assert (folders[term]["name"], folders[term]["parent"]) == ("Term 1", None)
    assert folders[week]["parent"] == term

    assert lib.json("GET", "/api/notes")[1][0]["folder"] is None
    assert lib.json("POST", f"/api/notes/{note}/move", {"folder": week}) == (200, {"ok": True})
    assert lib.json("GET", "/api/notes")[1][0]["folder"] == week
    assert "folder" not in json.loads((tmp_path / "data" / "notes" / note / "meta.json").read_text())

    pdf = tmp_path / "Second.pdf"
    make_pdf(str(pdf), pages=1)
    r = lib.post("/api/upload", pdf.read_bytes(), headers={"X-Filename": "Second.pdf", "X-Folder": term})
    second = json.loads(r.data)["id"]
    assert {n["id"]: n["folder"] for n in lib.json("GET", "/api/notes")[1]} == {note: week, second: term}

    assert lib.json("POST", f"/api/folders/{week}/rename", {"name": "Algebra"}) == (200, {"ok": True})
    # a folder can't go inside itself or its own subfolder
    assert lib.json("POST", f"/api/folders/{term}/move", {"parent": week})[0] == 400
    assert lib.json("POST", f"/api/folders/{term}/move", {"parent": term})[0] == 400
    assert lib.json("POST", f"/api/folders/{week}/move", {"parent": None}) == (200, {"ok": True})
    assert lib.json("POST", f"/api/folders/{week}/move", {"parent": term}) == (200, {"ok": True})

    # deleting a folder moves what it held into its parent; the notes stay
    assert lib.json("POST", f"/api/folders/{week}/delete") == (200, {"ok": True})
    assert {n["id"]: n["folder"] for n in lib.json("GET", "/api/notes")[1]} == {note: term, second: term}
    assert lib.json("POST", f"/api/folders/{term}/delete") == (200, {"ok": True})
    assert {n["id"]: n["folder"] for n in lib.json("GET", "/api/notes")[1]} == {note: None, second: None}
    assert lib.json("GET", "/api/folders") == (200, [])
    assert lib.json("POST", f"/api/folders/{term}/rename", {"name": "x"})[0] == 404


def test_folder_colors(start, tmp_path, lib):
    folder = lib.json("POST", "/api/folders", {"name": "Term"})[1]["id"]
    assert lib.json("GET", "/api/folders")[1][0]["color"] == ""
    assert lib.json("POST", f"/api/folders/{folder}/color", {"color": "teal"}) == (200, {"ok": True})
    assert lib.json("GET", "/api/folders")[1][0]["color"] == "teal"
    for bad in ("magenta", None, ["red"], "#ff0000"):
        assert lib.json("POST", f"/api/folders/{folder}/color", {"color": bad})[0] == 400, bad
    assert lib.json("POST", f"/api/folders/{folder}/color", {"color": ""}) == (200, {"ok": True})
    assert lib.json("GET", "/api/folders")[1][0]["color"] == ""
    bob = start(data=str(tmp_path / "data"), test_username=f"bob-{uuid.uuid4().hex}")
    assert bob.json("POST", f"/api/folders/{folder}/color", {"color": "red"})[0] == 404


def test_folders_are_per_user(start, tmp_path, lib, note):
    mine = lib.json("POST", "/api/folders", {"name": "Mine"})[1]["id"]
    bob = start(data=str(tmp_path / "data"), test_username=f"bob-{uuid.uuid4().hex}")
    assert bob.json("GET", "/api/folders") == (200, [])
    theirs = bob.json("POST", "/api/folders", {"name": "Bob's"})[1]["id"]
    for method, path, body in [
        ("POST", f"/api/folders/{mine}/rename", {"name": "Bob"}),
        ("POST", f"/api/folders/{mine}/move", {"parent": None}),
        ("POST", f"/api/folders/{mine}/delete", b""),
        ("POST", f"/api/folders/{theirs}/move", {"parent": mine}),
        ("POST", "/api/folders", {"name": "In alice's", "parent": mine}),
        ("POST", f"/api/notes/{note}/move", {"folder": theirs}),
    ]:
        assert bob.request(method, path, body).status == 404, path
    # alice can't file her note into bob's folder, nor upload into it
    assert lib.json("POST", f"/api/notes/{note}/move", {"folder": theirs})[0] == 404
    pdf = tmp_path / "x.pdf"
    make_pdf(str(pdf), pages=1)
    r = lib.post("/api/upload", pdf.read_bytes(), headers={"X-Filename": "x.pdf", "X-Folder": theirs})
    assert r.status == 404
    assert [f["name"] for f in lib.json("GET", "/api/folders")[1]] == ["Mine"]
    assert [n["folder"] for n in lib.json("GET", "/api/notes")[1]] == [None]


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
        ("GET", "/n/{}/ink/outline", None),
        ("GET", "/n/{}/ink/pages?page=0", None),
        ("POST", "/n/{}/ink/pages", {}),
        ("GET", "/n/{}/textbox", None),
        ("GET", "/n/{}/chapters", None),
        ("GET", "/n/{}/bg.pdf", None),
        ("GET", "/n/{}/view.pdf", None),
        ("GET", "/n/{}/find?q=lorem", None),
        ("GET", "/api/agent/notes/{}", None),
        ("GET", "/api/agent/notes/{}/pages/1.png", None),
        ("GET", "/api/agent/notes/{}/pages/1.txt", None),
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
    import library

    recorded = []
    export = library.Note.export

    def record_settings(note, chapter_index=None, marker_hides_paper=True):
        recorded.append(marker_hides_paper)  # the render itself runs in a worker subprocess
        return export(note, chapter_index, marker_hides_paper)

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
    monkeypatch.setattr(library.Note, "export", record_settings)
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


def test_concurrent_first_searches_extract_once(start, tmp_path, monkeypatch):
    """A slow typist sends a search per pause; while the text is still being read, the later ones wait for it."""
    import find
    import ink as inkmod

    pdf = str(tmp_path / "one.pdf")
    make_pdf(pdf, pages=1)
    c = start(single=inkmod.from_pdf(pdf, str(tmp_path / "one")))
    runs, real = [], find.extract

    def slow(*args, **kw):
        runs.append(1)
        time.sleep(0.5)
        return real(*args, **kw)

    monkeypatch.setattr(find, "extract", slow)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(c.json("GET", "/n/local/find?q=lorem"))) for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(runs) == 1
    assert [(status, len(r["hits"])) for status, r in results] == [(200, 40)] * 3


def test_behind_an_https_proxy(start, tmp_path, monkeypatch):
    """Caddy terminates TLS: the browser's Origin is https://, the hop to the app is plain HTTP."""
    proxied = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "notes.example", "Origin": "https://notes.example"}
    direct = start(data=str(tmp_path / "a"))
    assert direct.post("/api/settings", b"{}", headers=proxied).status == 403  # headers from anyone are ignored
    monkeypatch.setenv("PENLIFT_TRUSTED_PROXY", "*")
    c = start(data=str(tmp_path / "b"))
    assert c.post("/api/settings", b'{"a": 1}', headers=proxied).status == 200
    assert c.json("GET", "/api/settings") == (200, {"a": 1})


def red_png(folder):
    """A 20 x 10 opaque red PNG in folder, named the way an import names it."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGBA", (20, 10), (255, 0, 0, 255)).save(buf, "PNG")
    name = hashlib.sha256(buf.getvalue()).hexdigest()[:16] + ".png"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(buf.getvalue())
    return name


def pixel(pdf_bytes, x, y, tmp_path):
    """The RGB color at (x, y) PDF points from the top left of page 1, rendered at 72 dpi."""
    from PIL import Image

    (tmp_path / "export.pdf").write_bytes(pdf_bytes)
    subprocess.run(
        [
            "pdftocairo",
            "-png",
            "-r",
            "72",
            "-singlefile",
            "-f",
            "1",
            "-l",
            "1",
            tmp_path / "export.pdf",
            tmp_path / "page",
        ],
        check=True,
    )
    with Image.open(tmp_path / "page.png") as im:
        return im.convert("RGB").getpixel((x, y))


def test_placed_images_move_and_resize_in_the_export(lib, note, tmp_path):
    name = red_png(tmp_path / "data" / "notes" / note / "note.images")
    r = lib.get(f"/n/{note}/img/{name}")
    assert (r.status, r.headers["Content-Type"]) == (200, "image/png")
    assert r.headers["Cache-Control"] == "max-age=31536000, immutable"
    for bad in ("img/0123456789abcdef.png", "img/..%2Fmeta.json", "img/note.bg.pdf", f"img/{name[:-4]}"):
        assert lib.get(f"/n/{note}/{bad}").status == 404, bad

    ink = lib.json("GET", f"/n/{note}/ink")[1]["ink"]
    # the page is 595 pt wide and 1440 ink units: this box is 41-165 x 41-103 pt
    image = {"id": "a", "file": name, "bbox": [100, 100, 400, 250]}
    ink["pages"][0]["images"] = [image, {"id": "b", "file": "../../meta.json", "bbox": [0, 0, 50, 50]}]
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True
    body = lib.json("POST", f"/n/{note}/export", {})[1]
    pdf = lib.get(f"/n/{note}/{body['url']}").data
    assert pixel(pdf, 103, 72, tmp_path) == (255, 0, 0)

    image["bbox"] = [800, 1000, 1100, 1150]  # 330-454 x 413-475 pt
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True
    pdf = lib.get(f"/n/{note}/{lib.json('POST', f'/n/{note}/export', {})[1]['url']}").data
    assert pixel(pdf, 103, 72, tmp_path) != (255, 0, 0)
    assert pixel(pdf, 392, 444, tmp_path) == (255, 0, 0)

    image["bbox"] = [800, 1000, 1400, 1300]  # resized: 330-578 x 413-537 pt
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True
    pdf = lib.get(f"/n/{note}/{lib.json('POST', f'/n/{note}/export', {})[1]['url']}").data
    assert pixel(pdf, 550, 520, tmp_path) == (255, 0, 0)


def test_import_images_are_checked(tmp_path):
    folder = tmp_path / "note.images"
    name = red_png(folder)
    assert worker.images(tmp_path) == [folder / name]
    (folder / "evil.png").symlink_to(folder / name)
    with pytest.raises(worker.WorkerError):
        worker.images(tmp_path)


def test_cache_purge_keeps_recent_files(tmp_path):
    import cache

    old_dir = tmp_path / "notes" / "a" / "exports"
    fresh = tmp_path / "notes" / "b" / "t0-144.png"
    old_dir.mkdir(parents=True)
    fresh.parent.mkdir(parents=True)
    (old_dir / "Lecture.pdf").write_bytes(b"x")
    fresh.write_bytes(b"x")
    long_ago = time.time() - 7200
    for p in (old_dir / "Lecture.pdf", old_dir, old_dir.parent):
        os.utime(p, (long_ago, long_ago))
    assert cache.purge(str(tmp_path), 3600) == 1
    assert not (tmp_path / "notes" / "a").exists()
    assert fresh.exists()
    assert (tmp_path / "notes").is_dir()


def upload_pdf(client, tmp_path, name, pages):
    pdf = tmp_path / f"{name}.pdf"
    make_pdf(str(pdf), pages=pages)
    r = client.post("/api/upload", pdf.read_bytes(), headers={"X-Filename": f"{name}.pdf"})
    assert r.status == 200, r.data
    return json.loads(r.data)["id"]


def test_join_notes_keeps_ink_images_and_bookmarks(lib, note, tmp_path):
    other = upload_pdf(lib, tmp_path, "Other", 3)
    name = red_png(tmp_path / "data" / "notes" / note / "note.images")
    ink = lib.json("GET", f"/n/{note}/ink")[1]["ink"]
    stroke = {
        "id": "s1",
        "tool": "pen",
        "color": "#000000",
        "alpha": 1,
        "width": 4,
        "pts": [[10, 10, 0.5], [90, 90, 0.5]],
    }
    ink["pages"][1]["strokes"] = [stroke]
    ink["pages"][1]["images"] = [
        {"id": "i1", "file": name, "bbox": [100, 100, 400, 250]},
        {"id": "i2", "file": "../../meta.json", "bbox": [0, 0, 50, 50]},
    ]
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True
    folder = lib.json("POST", "/api/folders", {"name": "Joined"})[1]["id"]

    # the whole first note, then page 2 of the other, then the first note's page 2 again
    parts = [{"note": note}, {"note": other, "pages": [1]}, {"note": note, "pages": [1]}]
    status, body = lib.json("POST", "/api/compose", {"parts": parts, "name": "Both", "folder": folder})
    assert status == 200, body
    nid = body["id"]
    listed = {n["id"]: n for n in lib.json("GET", "/api/notes")[1]}
    assert (listed[nid]["name"], listed[nid]["folder"], listed[nid]["pages"]) == ("Both", folder, 4)
    assert listed[nid]["strokes"] == 2
    assert lib.get(f"/api/notes/{nid}/thumb.png").data.startswith(b"\x89PNG")

    joined = lib.json("GET", f"/n/{nid}/ink")[1]
    assert len(joined["meta"]["sizes"]) == 4
    pages = joined["ink"]["pages"]
    assert [len(p["strokes"]) for p in pages] == [0, 1, 0, 1]
    assert pages[1]["strokes"][0]["pts"] == stroke["pts"]
    assert pages[1]["strokes"][0]["id"] == "s1" and pages[3]["strokes"][0]["id"] != "s1"
    # the image came along; the one whose name points outside the image folder didn't
    assert [i["file"] for i in pages[1]["images"]] == [name]
    assert pages[1]["images"][0]["id"] != pages[3]["images"][0]["id"]
    assert lib.get(f"/n/{nid}/img/{name}").status == 200
    assert sorted(os.listdir(tmp_path / "data" / "notes" / nid)) == [
        "meta.json",
        "note.bg.pdf",
        "note.images",
        "note.ink.json",
        "thumb.png",
    ]

    chapters = lib.json("GET", f"/n/{nid}/chapters")[1]
    assert [(c["path"], c["page"]) for c in chapters] == [
        ("Lecture", 0),
        ("Lecture / Chapter 1", 0),
        ("Lecture / Chapter 2", 1),
        ("Other", 2),
        ("Other / Chapter 2", 2),
        ("Lecture", 3),
        ("Lecture / Chapter 2", 3),
    ]
    # the copied image counts against the quota with the background and the ink
    import library

    d = tmp_path / "data" / "notes" / nid
    files = [d / "note.bg.pdf", d / "note.ink.json", d / "note.images" / name]
    assert library.Library(str(tmp_path / "data")).note_bytes(nid, listed[nid]["source"]) == sum(
        f.stat().st_size for f in files
    )
    # the originals are untouched
    assert lib.json("GET", f"/n/{note}/ink")[1]["ink"] == ink
    assert len(lib.json("GET", f"/n/{other}/ink")[1]["meta"]["sizes"]) == 3


def test_take_pages_out_of_a_note(lib, note):
    status, body = lib.json("POST", "/api/compose", {"parts": [{"note": note, "pages": [1]}], "name": ""})
    assert status == 200, body
    nid = body["id"]
    listed = {n["id"]: n for n in lib.json("GET", "/api/notes")[1]}
    assert (listed[nid]["name"], listed[nid]["pages"], listed[nid]["folder"]) == ("Lecture", 1, None)
    assert [(c["title"], c["page"]) for c in lib.json("GET", f"/n/{nid}/chapters")[1]] == [("Chapter 2", 0)]


def test_compose_refuses_bad_parts_and_other_users_notes(start, tmp_path, lib, note):
    for parts in ([], [{"note": note, "pages": []}], [{"note": note, "pages": [2]}], [{"note": note, "pages": ["0"]}]):
        assert lib.json("POST", "/api/compose", {"parts": parts})[0] == 400, parts
    assert lib.json("POST", "/api/compose", {"parts": [{"note": "ffffffffffff"}]})[0] == 404
    bob = start(data=str(tmp_path / "data"), test_username=f"bob-{uuid.uuid4().hex}")
    assert bob.json("POST", "/api/compose", {"parts": [{"note": note}]})[0] == 404
    theirs = bob.json("POST", "/api/folders", {"name": "Bob's"})[1]["id"]
    assert lib.json("POST", "/api/compose", {"parts": [{"note": note}], "folder": theirs})[0] == 404
    assert [n["id"] for n in lib.json("GET", "/api/notes")[1]] == [note]
    assert sorted(os.listdir(tmp_path / "data" / "notes")) == [note]


def test_composed_bookmarks_follow_the_new_page_order(lib, tmp_path):
    # A on page 1; B on page 2 with B1 on page 3 under it; C on page 4
    pdf = tmp_path / "Book.pdf"
    make_pdf(str(pdf), pages=4)
    with pikepdf.open(pdf, allow_overwriting_input=True) as doc:
        with doc.open_outline() as ol:
            b = pikepdf.OutlineItem("B", 1)
            b.children.append(pikepdf.OutlineItem("B1", 2))
            ol.root[:] = [pikepdf.OutlineItem("A", 0), b, pikepdf.OutlineItem("C", 3)]
        doc.save(pdf)
    r = lib.post("/api/upload", pdf.read_bytes(), headers={"X-Filename": "Book.pdf"})
    book = json.loads(r.data)["id"]

    def chapters(pages):
        body = lib.json("POST", "/api/compose", {"parts": [{"note": book, "pages": pages}]})[1]
        return [(c["path"], c["page"], c["end"]) for c in lib.json("GET", f"/n/{body['id']}/chapters")[1]]

    # B's page is left out: B1 moves up a level instead of landing under A
    assert chapters([0, 2]) == [("A", 0, 1), ("B1", 1, 2)]
    # reordered pages: the bookmarks follow, so each chapter still covers its own pages
    assert chapters([3, 0, 1, 2]) == [("C", 0, 1), ("A", 1, 2), ("B", 2, 4), ("B / B1", 3, 4)]
    # B1 before its parent: it can't nest under a bookmark that comes after it
    assert chapters([2, 1]) == [("B1", 0, 1), ("B", 1, 2)]


def test_repeated_pages_keep_their_bookmarks(lib, note):
    body = lib.json("POST", "/api/compose", {"parts": [{"note": note, "pages": [0, 1, 0, 1]}]})[1]
    chapters = lib.json("GET", f"/n/{body['id']}/chapters")[1]
    assert [(c["title"], c["page"], c["end"]) for c in chapters] == [
        ("Chapter 1", 0, 1),
        ("Chapter 2", 1, 2),
        ("Chapter 1", 2, 3),
        ("Chapter 2", 3, 4),
    ]


def test_joining_notes_with_different_snap_settings_restores_the_highlights(lib, note, tmp_path):
    other = upload_pdf(lib, tmp_path, "Other", 1)
    ink = lib.json("GET", f"/n/{note}/ink")[1]["ink"]
    drawn = {"width": 30, "pts": [[10, 10, 0.5], [200, 14, 0.5]]}
    band = {"id": "h", "tool": "highlighter", "color": "#ffff00", "alpha": 0.5, "width": 20}
    ink["pages"][0]["strokes"] = [{**band, "pts": [[10, 12, 0.5], [200, 12, 0.5]], "snapped_from": drawn}]
    ink["snap"] = "lines"
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True

    alone = lib.json("POST", "/api/compose", {"parts": [{"note": note}]})[1]["id"]
    kept = lib.json("GET", f"/n/{alone}/ink")[1]["ink"]
    assert kept["snap"] == "lines" and "snapped_from" in kept["pages"][0]["strokes"][0]

    mixed = lib.json("POST", "/api/compose", {"parts": [{"note": note}, {"note": other}]})[1]["id"]
    joined = lib.json("GET", f"/n/{mixed}/ink")[1]["ink"]
    assert "snap" not in joined
    assert joined["pages"][0]["strokes"] == [{**band, **drawn}]


def test_compose_caps_the_ink_it_builds(lib, note, monkeypatch):
    import library

    ink = lib.json("GET", f"/n/{note}/ink")[1]["ink"]
    stroke = {"id": "s", "tool": "pen", "color": "#000000", "alpha": 1, "width": 4, "pts": [[1, 1, 0.5]] * 500}
    ink["pages"][0]["strokes"] = [stroke]
    assert lib.json("POST", f"/n/{note}/ink", ink)[1]["saved"] is True
    monkeypatch.setattr(library, "COMPOSE_INK_BYTES", 50_000)
    assert lib.json("POST", "/api/compose", {"parts": [{"note": note, "pages": [0] * 3}]})[0] == 200
    assert lib.json("POST", "/api/compose", {"parts": [{"note": note, "pages": [0] * 20}]})[0] == 400


def test_editor_resumes_with_only_nearby_ink(lib, tmp_path):
    """Requires the frontend build, Playwright and its Chromium browser."""
    playwright = pytest.importorskip("playwright.sync_api")
    nid = upload_pdf(lib, tmp_path, "Book", 40)
    base = f"/n/{nid}/"
    ink = lib.json("GET", base + "ink")[1]["ink"]
    for i, page in enumerate(ink["pages"]):
        page["strokes"] = [
            {"id": f"s{i}", "tool": "pen", "color": "#001176", "width": 6, "alpha": 1, "pts": [[1, 2, 1], [3, 4, 1]]}
        ]
    assert lib.post(base + "ink", ink).status == 200
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        for start_page in (0, 20, 39):
            tab = browser.new_page(viewport={"width": 1200, "height": 800})
            tab.set_default_timeout(8000)
            requests = []
            tab.on(
                "request",
                lambda r, requests=requests: requests.append(r.url.split(base)[-1]) if base in r.url else None,
            )
            tab.add_init_script(
                f'localStorage.setItem("pos:" + location.pathname, JSON.stringify({{page:{start_page},fy:0.1}}))'
            )
            tab.goto(f"http://127.0.0.1:{lib.port}{base}")
            tab.wait_for_selector(f"#p{start_page + 1} .ink path", state="attached")
            tab.wait_for_load_state("networkidle")
            box = tab.locator(f"#p{start_page + 1}").bounding_box()
            assert box["y"] <= 200 < box["y"] + box["height"]
            loaded = [int(url.split("=")[1]) for url in requests if url.startswith("ink/pages?")]
            assert loaded[0] == start_page and "ink" not in requests
            assert len(set(loaded)) == len(loaded) and all(abs(i - start_page) <= 2 for i in loaded)
            assert tab.locator(".ink path").count() == len(loaded)
            tab.evaluate("document.getElementById('p10').scrollIntoView()")
            tab.wait_for_selector("#p10 .ink path", state="attached")
            if start_page == 39:
                tab.locator("#setbtn").click()
                tab.get_by_text("Keep offline", exact=True).click()
                tab.wait_for_function("document.querySelector('#status').textContent.includes('opens without')")
                tab.locator('[data-tool="pen"]').click()
                tab.mouse.click(600, 400)
                with tab.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/ink/pages")) as save:
                    tab.keyboard.press("Control+s")
                assert save.value.ok and list(save.value.request.post_data_json["pages"]) == ["9"]
                pages = lib.json("GET", base + "ink")[1]["ink"]["pages"]
                assert len(pages[9]["strokes"]) == 2 and pages[0] == ink["pages"][0]
                tab.wait_for_function("document.querySelector('#status').textContent === 'saved'")
                tab.context.set_offline(True)
                tab.reload()
                tab.wait_for_selector("#p40 .ink path", state="attached")
                tab.evaluate("document.getElementById('p10').scrollIntoView()")
                tab.wait_for_function("document.querySelectorAll('#p10 .ink path').length === 2")
            tab.close()
        browser.close()


LANDSCAPE = (842, 595)


def make_book(path, pages, wide=(), needle=None, chapters=()):
    """A text PDF with the pages in `wide` landscape, "needle" written on page `needle`, and bookmarks at
    (title, page, y) with y as a fraction from the top of the page."""
    surface = cairo.PDFSurface(path, 595, 842)
    ctx = cairo.Context(surface)
    ctx.select_font_face("Sans")
    ctx.set_font_size(11)
    for i in range(pages):
        w, h = LANDSCAPE if i in wide else (595, 842)
        surface.set_size(w, h)
        for row in range(30):
            ctx.move_to(72, 90 + row * 16)
            ctx.show_text("needle in the text" if i == needle and row == 10 else f"page {i + 1} line {row}")
        surface.show_page()
    surface.finish()
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        with pdf.open_outline() as outline:
            for title, page, y in chapters:
                h = float(pdf.pages[page].mediabox[3])
                outline.root.append(pikepdf.OutlineItem(title, page, "XYZ", top=h * (1 - y)))
        pdf.save(path)


def upload_book(client, tmp_path, name, pages, **kw):
    pdf = tmp_path / f"{name}.pdf"
    make_book(str(pdf), pages, **kw)
    r = client.post("/api/upload", pdf.read_bytes(), headers={"X-Filename": f"{name}.pdf"})
    assert r.status == 200, r.data
    return json.loads(r.data)["id"]


def open_two_pages(browser, port, base, page, viewport=(1400, 900)):
    """A tab on the note with two pages side by side switched on and the reading place at `page` (from 0)."""
    tab = browser.new_page(viewport={"width": viewport[0], "height": viewport[1]}, color_scheme="dark")
    tab.set_default_timeout(8000)
    requests = []
    tab.on("request", lambda r: requests.append(r.url.split(base)[-1]) if base in r.url else None)
    tab.add_init_script(
        'localStorage.setItem("spread:" + location.pathname, "1");'
        f'localStorage.setItem("pos:" + location.pathname, JSON.stringify({{page:{page},fy:0.1}}))'
    )
    tab.goto(f"http://127.0.0.1:{port}{base}")
    return tab, requests


def boxes(tab, *nums):
    return [tab.locator(f"#p{n}").bounding_box() for n in nums]


def at_top(tab, num):
    """Page `num` (from 1) holds the reading line, a little below the toolbar."""
    box = tab.locator(f"#p{num}").bounding_box()
    return box["y"] <= 200 < box["y"] + box["height"]


def test_two_pages_open_lazily_save_one_page_and_work_offline(lib, tmp_path):
    """Requires the frontend build, Playwright and its Chromium browser."""
    playwright = pytest.importorskip("playwright.sync_api")
    nid = upload_book(lib, tmp_path, "Book", 41, wide={6})
    base = f"/n/{nid}/"
    ink = lib.json("GET", base + "ink")[1]["ink"]
    for i, page in enumerate(ink["pages"]):
        page["strokes"] = [
            {"id": f"s{i}", "tool": "pen", "color": "#001176", "width": 6, "alpha": 1, "pts": [[1, 2, 1], [3, 4, 1]]}
        ]
    assert lib.post(base + "ink", ink).status == 200
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        for start in (0, 20, 40):
            tab, requests = open_two_pages(browser, lib.port, base, start)
            tab.wait_for_selector(f"#p{start + 1} .ink path", state="attached")
            tab.wait_for_load_state("networkidle")
            assert tab.evaluate("document.body.classList.contains('spread')")
            assert tab.locator("#zlabel").text_content() == "Fit page"  # 100% would cut the pair off
            assert at_top(tab, start + 1)
            loaded = [int(url.split("=")[1]) for url in requests if url.startswith("ink/pages?")]
            assert loaded[0] == start and "ink" not in requests
            assert len(set(loaded)) == len(loaded) and all(abs(i - start) <= 6 for i in loaded)
            assert tab.locator(".ink path").count() == len(loaded)
            # page 1 alone on the right like a cover, then 2 and 3 side by side; 41 pages end on a full pair
            p1, p2, p3, p40, p41 = boxes(tab, 1, 2, 3, 40, 41)
            assert p2["y"] == p3["y"] and p2["x"] < p3["x"] and p1["x"] == p3["x"] and p1["y"] < p2["y"]
            assert p40["y"] == p41["y"] and p40["x"] < p41["x"]
            # a landscape page beside a portrait one: as wide, less tall, its own shape, tops in line
            p6, p7 = boxes(tab, 6, 7)
            assert p6["y"] == p7["y"] and p6["width"] == p7["width"] and p7["height"] < p6["height"]
            assert p7["width"] / p7["height"] == pytest.approx(842 / 595, rel=0.01)
            if start == 40:
                tab.locator("#setbtn").click()
                tab.get_by_text("Keep offline", exact=True).click()
                tab.wait_for_function("document.querySelector('#status').textContent.includes('opens without')")
                tab.locator("#jump").fill("21")
                tab.locator("#jump").press("Enter")
                tab.wait_for_selector("#p21 .ink path", state="attached")
                right, left = boxes(tab, 21, 20)
                assert right["x"] > left["x"] and right["y"] == left["y"]  # page 21 is a right-hand page
                tab.locator('[data-tool="pen"]').click()
                tab.mouse.click(right["x"] + right["width"] / 2, right["y"] + right["height"] / 4)
                with tab.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/ink/pages")) as save:
                    tab.keyboard.press("Control+s")
                assert save.value.ok and list(save.value.request.post_data_json["pages"]) == ["20"]
                pages = lib.json("GET", base + "ink")[1]["ink"]["pages"]
                assert pages[:20] == ink["pages"][:20] and pages[21:] == ink["pages"][21:]
                drawn = pages[20]["strokes"][1]["pts"][0]
                page_w = ink["page_w"]
                assert drawn[0] == pytest.approx(page_w / 2, abs=2)
                assert drawn[1] == pytest.approx(page_w * 842 / 595 / 4, abs=2)
                tab.wait_for_function("document.querySelector('#status').textContent === 'saved'")
                tab.context.set_offline(True)
                tab.reload()  # the init script puts the reading place back on page 41
                tab.wait_for_selector("#p41 .ink path", state="attached")
                assert tab.evaluate("document.body.classList.contains('spread')") and at_top(tab, 41)
                tab.locator("#jump").fill("21")
                tab.locator("#jump").press("Enter")
                tab.wait_for_function("document.querySelectorAll('#p21 .ink path').length === 2")
            tab.close()
        browser.close()


def test_two_pages_turn_jump_and_switch_back(lib, tmp_path):
    """Requires the frontend build, Playwright and its Chromium browser."""
    playwright = pytest.importorskip("playwright.sync_api")
    chapters = [("Start", 0, 0), ("Left", 19, 0), ("Right half", 20, 0.5), ("Next", 21, 0)]
    nid = upload_book(lib, tmp_path, "Turns", 40, needle=30, chapters=chapters)
    base = f"/n/{nid}/"
    cur = "document.querySelector('#toc .row.cur .t')?.textContent"
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        tab, _ = open_two_pages(browser, lib.port, base, 0)
        tab.wait_for_selector("#p1 canvas.bg[width]:not([width='0'])", state="attached")
        tab.wait_for_function("document.querySelector('#toc .row')")
        # a pinch on a right-hand page keeps the point under the fingers, while it scales and once it lands
        point = """(at) => {
          const r = document.getElementById('p1').getBoundingClientRect();
          const x = r.left + 0.4 * r.width, y = r.top + 0.3 * r.height;
          return at ? [x - at[0], y - at[1]] : [x, y];
        }"""
        at = tab.evaluate(point, None)
        during = tab.evaluate(
            f"""(at) => {{
              window.dispatchEvent(new WheelEvent('wheel', {{ctrlKey: true, deltaY: -40, clientX: at[0], clientY: at[1],
                bubbles: true, cancelable: true}}));
              return ({point})(at);
            }}""",
            at,
        )
        tab.wait_for_function("!document.getElementById('pages').classList.contains('pinching')")
        after = tab.evaluate(point, at)
        assert all(abs(d) < 2 for d in during + after), (during, after)
        assert tab.locator("#zlabel").text_content() == "100%"  # 1.49 times fit page lands within 6% of 100%
        tab.locator("#zlabel").click()
        tab.locator("#zmenu button", has_text="Fit page").click()
        # an even count ends with the last page alone on the left
        p38, p39, p40 = boxes(tab, 38, 39, 40)
        assert p38["y"] == p39["y"] and p40["y"] > p39["y"] and p40["x"] == p38["x"]
        # a page turn moves a whole pair
        for page in (2, 4):
            tab.keyboard.press("ArrowRight")
            tab.wait_for_function(f"document.getElementById('jump').value === '{page}'")
            assert at_top(tab, page)
        tab.keyboard.press("ArrowLeft")
        tab.wait_for_function("document.getElementById('jump').value === '2'")
        # chapters: a heading halfway down a right-hand page is reached, and the next one after it
        for title, num in (("Left", 20), ("Right half", 21), ("Next", 22)):
            tab.keyboard.press("]")
            tab.wait_for_function(f"{cur} === {json.dumps(title)}")
            assert at_top(tab, num)
        tab.keyboard.press("[")
        tab.wait_for_function(f"{cur} === 'Right half'")
        # zoomed in past the pair: jumps and search hits bring the right-hand page into view sideways
        tab.locator("#zlabel").click()
        tab.locator("#zmenu button", has_text="300%").click()
        width = tab.viewport_size["width"]
        for jump in ("31", "30", "31"):
            tab.locator("#jump").fill(jump)
            tab.locator("#jump").press("Enter")
            box = tab.locator(f"#p{jump}").bounding_box()
            assert box["x"] < width / 2 < box["x"] + box["width"] and at_top(tab, int(jump))
        tab.locator("#jump").fill("1")
        tab.locator("#jump").press("Enter")
        tab.keyboard.press("Control+f")
        tab.locator("#findq").fill("needle")
        tab.wait_for_function("document.getElementById('findcount').textContent === '1 / 1'")
        hit = tab.locator("#p31 g.find rect").bounding_box()
        assert hit["x"] >= 0 and hit["x"] + hit["width"] <= width and 0 <= hit["y"] <= tab.viewport_size["height"]
        tab.keyboard.press("Escape")
        # back to one page at a time, on the same page, at the zoom the pair opened with
        tab.locator("#zlabel").click()
        tab.locator("#zmenu button", has_text="Fit page").click()
        tab.locator("#jump").fill("27")  # the right-hand page of 26 and 27: the pair is read from 26
        tab.locator("#jump").press("Enter")
        tab.wait_for_function("document.getElementById('jump').value === '26'")  # updated a frame after the scroll
        assert at_top(tab, 27)
        tab.locator("#setbtn").click()
        tab.locator("#zmenu button", has_text="Two pages side by side").click()
        assert not tab.evaluate("document.body.classList.contains('spread')")
        assert tab.evaluate("localStorage.getItem('spread:' + location.pathname)") is None
        assert at_top(tab, 26) and tab.locator("#zlabel").text_content() == "100%"
        p26, p27 = boxes(tab, 26, 27)
        assert p27["y"] > p26["y"] + p26["height"] and p26["x"] == p27["x"]
        tab.close()

        # a phone keeps the setting but shows one page; a wider window brings the pair back at the same place
        tab, _ = open_two_pages(browser, lib.port, base, 30, viewport=(390, 844))
        tab.wait_for_selector("#p31 canvas.bg[width]:not([width='0'])", state="attached")
        assert not tab.evaluate("document.body.classList.contains('spread')") and at_top(tab, 31)
        tab.set_viewport_size({"width": 1400, "height": 900})
        tab.wait_for_function("document.body.classList.contains('spread')")
        assert at_top(tab, 31)
        tab.set_viewport_size({"width": 700, "height": 900})
        tab.wait_for_function("!document.body.classList.contains('spread')")
        assert at_top(tab, 31)
        browser.close()
