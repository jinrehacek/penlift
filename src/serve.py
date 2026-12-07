"""penlift server: a library of notes plus the ink editor.

  penlift serve [--data DIR] [--host 127.0.0.1] [--port 8765]   library (upload, list, open, export)
  penlift edit note.sdocx                                        one file, no library

Library layout (DIR, default ~/.local/share/penlift):
  notes/<id>/meta.json     {"id", "name", "created", "source"}
  notes/<id>/source.sdocx  (or source.pdf) as uploaded
  notes/<id>/note.ink.json, note.bg.pdf, thumb.png, exports/
  trash/<id>/              deleted notes are moved here, never removed
  settings.json            editor settings shared by all notes (favorite pens, layout, marker look)

Set PENLIFT_PASSWORD to require HTTP Basic auth (any user name).
"""

import argparse
import base64
import hashlib
import hmac
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser

import pikepdf

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(os.path.dirname(HERE), "web")
sys.path.insert(0, HERE)
import ink as inkmod  # noqa: E402
import outline  # noqa: E402
import render  # noqa: E402
import snap as snapmod  # noqa: E402

DPIS = (144, 216, 300, 432, 600, 864)  # resolution tiers the editor may ask for
MAX_UPLOAD = 300 * 1024 * 1024
NOTE_URL = re.compile(r"^/n/([A-Za-z0-9_-]+)/(.*)$")


class Note:
    """One ink file plus its background PDF; caches page images and text lines."""

    def __init__(self, nid, path, name, export_dir, library):
        self.id, self.path, self.name, self.library = nid, path, name, library
        self.export_dir = export_dir
        self.ink = inkmod.load(path)
        self.bg = inkmod.background_path(path, self.ink)
        pdf = pikepdf.open(self.bg)
        self.sizes = [[float(v) for v in p.mediabox] for p in pdf.pages]
        st = os.stat(self.bg)  # a rebuilt background gets a fresh cache, not old page images
        key = hashlib.sha1(
            f"{os.path.abspath(self.bg)}|{st.st_mtime_ns}|{st.st_size}".encode(), usedforsecurity=False
        ).hexdigest()[:12]
        self.cache = os.path.join(tempfile.gettempdir(), "penlift-" + key)
        os.makedirs(self.cache, exist_ok=True)
        self._lines = None
        self.locks = {}
        self.guard = threading.Lock()

    def lines(self):
        if self._lines is None:
            self._lines = snapmod.text_lines(self.bg)
        return self._lines

    def page_png(self, i, dpi):
        out = os.path.join(self.cache, "t%d-%d.png" % (i, dpi))  # transparent background
        if not os.path.exists(out):
            with self.guard:
                lock = self.locks.setdefault(out, threading.Lock())
            with lock:  # one render per image; different pages render in parallel
                if not os.path.exists(out):
                    subprocess.run(
                        [
                            "pdftocairo",
                            "-png",
                            "-transp",
                            "-r",
                            str(dpi),
                            "-singlefile",
                            "-f",
                            str(i + 1),
                            "-l",
                            str(i + 1),
                            self.bg,
                            out[:-4],
                        ],
                        check=True,
                    )
        return out

    def save(self, ink):
        self.ink = ink
        bak = self.path + ".orig"
        if not os.path.exists(bak):
            shutil.copyfile(self.path, bak)  # keep the very first version once
        inkmod.save(ink, self.path)

    def export(self, chapter_index=None, marker_hides_paper=True):
        os.makedirs(self.export_dir, exist_ok=True)
        base = os.path.join(self.export_dir, safe_name(self.name))
        if chapter_index is None:
            out = base + ".pdf"
            render.main(self.path, out, marker_hides_paper=marker_hides_paper)
        else:
            ch = outline.cached(self.bg)[int(chapter_index)]
            parts = outline.path(ch).split(" / ")[-2:]
            out = base + " - " + " - ".join(safe_name(p) for p in parts) + ".pdf"
            render.main(self.path, out, list(range(ch["page"], ch["end"])), ch, marker_hides_paper)
        return out


def safe_name(s):
    keep = "".join(ch if ch.isalnum() or ch in " -_.,()" else " " for ch in s)
    return " ".join(keep.split())[:80] or "note"


class Library:
    def __init__(self, data=None, single=None):
        self.data = data
        self.single = single  # id of the only note in `edit` mode
        self.notes = {}
        self.lock = threading.Lock()
        if data:
            os.makedirs(os.path.join(data, "notes"), exist_ok=True)

    # --- notes ---
    def root(self):
        if self.data is None:
            raise RuntimeError("single-note mode has no library folder")
        return self.data

    def note_dir(self, nid):
        return os.path.join(self.root(), "notes", nid)

    def meta(self, nid):
        with open(os.path.join(self.note_dir(nid), "meta.json")) as f:
            return json.load(f)

    def get(self, nid):
        with self.lock:
            if nid not in self.notes:
                if (
                    self.data is None
                    or not re.fullmatch(r"[A-Za-z0-9_-]+", nid)
                    or not os.path.isdir(self.note_dir(nid))
                ):
                    return None
                d = self.note_dir(nid)
                self.notes[nid] = Note(
                    nid, os.path.join(d, "note.ink.json"), self.meta(nid)["name"], os.path.join(d, "exports"), True
                )
            return self.notes[nid]

    def add_single(self, path):
        nid = "local"
        name = os.path.basename(inkmod.stem(path))
        self.notes[nid] = Note(nid, path, name, os.path.dirname(os.path.abspath(path)), False)
        self.single = nid
        return nid

    def listing(self):
        out = []
        for nid in os.listdir(os.path.join(self.root(), "notes")):
            try:
                m = self.meta(nid)
                d = self.note_dir(nid)
                ink_path = os.path.join(d, "note.ink.json")
                st = os.stat(ink_path)
                info = m.get("info") or {}
                out.append({**m, "modified": st.st_mtime, **info})
            except (OSError, ValueError):
                continue
        out.sort(key=lambda m: -m["modified"])
        return out

    def upload(self, filename, data):
        ext = os.path.splitext(filename)[1].lower()
        if ext not in (".sdocx", ".pdf"):
            raise ValueError("only .sdocx and .pdf files")
        nid = uuid.uuid4().hex[:12]
        d = self.note_dir(nid)
        os.makedirs(d)
        try:
            src = os.path.join(d, "source" + ext)
            with open(src, "wb") as f:
                f.write(data)
            base = os.path.join(d, "note")
            path = inkmod.extract(src, base + ".ink.json") if ext == ".sdocx" else inkmod.from_pdf(src, base)
            ink = inkmod.load(path)
            info = {"pages": len(ink["pages"]), "strokes": sum(len(p["strokes"]) for p in ink["pages"])}
            first = os.path.join(d, "thumb.pdf")  # page 1 with its ink: handwritten notes have a blank background
            render.main(path, first, [0])
            subprocess.run(
                ["pdftocairo", "-png", "-singlefile", "-scale-to", "360", first, os.path.join(d, "thumb")], check=True
            )
            os.remove(first)
            name = os.path.splitext(os.path.basename(filename))[0]
            name = re.sub(r"_\d{6}_\d{6}( \(\d+\))?$", "", name)  # Samsung's export timestamp, browser " (1)"
            meta = {"id": nid, "name": name, "created": time.time(), "source": os.path.basename(src), "info": info}
            with open(os.path.join(d, "meta.json"), "w") as f:
                json.dump(meta, f)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return nid

    def rename(self, nid, name):
        m = self.meta(nid)
        m["name"] = name.strip()[:200] or m["name"]
        with open(os.path.join(self.note_dir(nid), "meta.json"), "w") as f:
            json.dump(m, f)
        if nid in self.notes:
            self.notes[nid].name = m["name"]

    def trash(self, nid):
        os.makedirs(os.path.join(self.root(), "trash"), exist_ok=True)
        with self.lock:
            self.notes.pop(nid, None)
            shutil.move(self.note_dir(nid), os.path.join(self.root(), "trash", nid))

    # --- settings (favorite pens etc.) ---
    def settings_path(self):
        base = self.data or os.path.join(os.path.expanduser("~"), ".config", "penlift")
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "settings.json")

    def settings(self):
        try:
            with open(self.settings_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_settings(self, s):
        p = self.settings_path()
        with open(p + ".tmp", "w") as f:
            json.dump(s, f)
        os.replace(p + ".tmp", p)


def read_file(name):
    with open(os.path.join(WEB_DIR, name), "rb") as f:
        return f.read()


def make_handler(lib, password=None):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def send(self, code, body, ctype="application/json", extra=None):
            if isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def json(self, obj, code=200):
            self.send(code, json.dumps(obj))

        def authorized(self):
            if not password:
                return True
            h = self.headers.get("Authorization", "")
            if h.startswith("Basic "):
                try:
                    _, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                    if hmac.compare_digest(pw, password):
                        return True
                except ValueError:
                    pass
            self.send(401, "{}", extra={"WWW-Authenticate": 'Basic realm="penlift"'})
            return False

        def route(self):
            u = urllib.parse.urlsplit(self.path)
            return u.path, dict(urllib.parse.parse_qsl(u.query))

        # ---------------- GET ----------------
        def do_GET(self):
            if not self.authorized():
                return
            p, q = self.route()
            if p == "/icon.svg":
                return self.send(200, read_file("icon.svg"), "image/svg+xml")
            if p in ("/icon-192.png", "/icon-512.png", "/icon-maskable.png"):
                return self.send(200, read_file(p[1:]), "image/png", {"Cache-Control": "max-age=604800"})
            if p == "/manifest.webmanifest":
                return self.send(200, read_file("manifest.webmanifest"), "application/manifest+json")
            if p == "/sw.js":
                return self.send(200, read_file("sw.js"), "text/javascript", {"Service-Worker-Allowed": "/"})
            if p == "/":
                if lib.single:
                    return self.send(302, "", extra={"Location": f"/n/{lib.single}/"})
                return self.send(200, read_file("library.html"), "text/html; charset=utf-8")
            if p == "/api/notes" and lib.data:
                return self.json(lib.listing())
            if p == "/api/settings":
                return self.json(lib.settings())
            m = re.match(r"^/api/notes/([A-Za-z0-9_-]+)/thumb\.png$", p)
            if m and lib.data:
                try:
                    with open(os.path.join(lib.note_dir(m.group(1)), "thumb.png"), "rb") as f:
                        return self.send(200, f.read(), "image/png", {"Cache-Control": "max-age=86400"})
                except OSError:
                    return self.json({}, 404)
            m = NOTE_URL.match(p)
            if not m:
                return self.json({}, 404)
            note = lib.get(m.group(1))
            if note is None:
                return self.json({"error": "no such note"}, 404)
            rest = m.group(2)
            if rest == "":
                return self.send(200, read_file("editor.html"), "text/html; charset=utf-8")
            if rest == "ink":
                meta = {"name": note.name, "sizes": note.sizes, "library": note.library}
                return self.json({"meta": meta, "ink": note.ink})
            if rest == "textbox":
                # the text column as fractions of the page width: median over pages of the outermost words
                x0s, x1s = [], []
                for pw, lines in note.lines():
                    ws = [w for words in lines for w in words]
                    if len(ws) >= 20:
                        x0s.append(min(w[0] for w in ws) / pw)
                        x1s.append(max(w[2] for w in ws) / pw)
                if not x0s:
                    return self.json({"x0": 0, "x1": 1})
                x0s.sort()
                x1s.sort()
                return self.json({"x0": x0s[len(x0s) // 2], "x1": x1s[len(x1s) // 2]})
            if rest == "chapters":
                chs = outline.cached(note.bg)
                pub = outline.public(chs)
                for c in pub:
                    c["path"] = outline.path(chs[c["index"]])
                return self.json(pub)
            mm = re.fullmatch(r"bg/(\d+)\.png", rest)
            if mm:
                i = int(mm.group(1))
                try:
                    dpi = int(q.get("dpi", DPIS[0]))
                except ValueError:
                    dpi = -1
                if not (0 <= i < len(note.sizes) and dpi in DPIS):
                    return self.json({}, 404)
                with open(note.page_png(i, dpi), "rb") as f:
                    return self.send(200, f.read(), "image/png")
            mm = re.fullmatch(r"exports/([^/]+\.pdf)", rest)
            if mm:
                name = urllib.parse.unquote(mm.group(1))
                base = os.path.realpath(note.export_dir)
                path = os.path.realpath(os.path.join(base, name))
                # only files directly inside the export folder: no ../, no subfolders, no symlinks out
                if not path.startswith(base + os.sep) or os.path.dirname(path) != base or not os.path.isfile(path):
                    return self.json({}, 404)
                with open(path, "rb") as f:
                    cd = "attachment; filename*=UTF-8''" + urllib.parse.quote(name)
                    return self.send(200, f.read(), "application/pdf", {"Content-Disposition": cd})
            self.json({}, 404)

        # ---------------- POST ----------------
        def do_POST(self):
            if not self.authorized():
                return
            n = int(self.headers.get("Content-Length", 0))
            if n > MAX_UPLOAD:
                return self.json({"error": "file too large"}, 413)
            body = self.rfile.read(n)
            p, q = self.route()
            try:
                return self.post(p, q, body)
            except ValueError as e:
                return self.json({"error": str(e)}, 400)

        def post(self, p, q, body):
            if p == "/api/settings":
                lib.save_settings(json.loads(body))
                return self.json({"ok": True})
            if lib.data:
                if p == "/api/upload":
                    name = urllib.parse.unquote(self.headers.get("X-Filename", "upload.sdocx"))
                    return self.json({"id": lib.upload(os.path.basename(name), body)})
                m = re.fullmatch(r"/api/notes/([A-Za-z0-9_-]+)/(rename|delete)", p)
                if m and lib.get(m.group(1)):
                    if m.group(2) == "rename":
                        lib.rename(m.group(1), json.loads(body)["name"])
                    else:
                        lib.trash(m.group(1))
                    return self.json({"ok": True})
            m = NOTE_URL.match(p)
            note = lib.get(m.group(1)) if m else None
            if m is None or note is None:
                return self.json({}, 404)
            rest = m.group(2)
            if rest == "ink":
                note.save(json.loads(body))
                return self.json({"saved": True})
            if rest in ("snap", "unsnap"):
                ink = json.loads(body)  # the editor's current (possibly unsaved) state
                if rest == "snap":
                    ink, done, total = snapmod.snap(ink, note.bg, q.get("mode", "lines"))
                    msg = "snapped %d of %d highlights" % (done, total)
                else:
                    ink = snapmod.unsnap(ink)
                    msg = "restored hand-drawn highlights"
                return self.json({"ink": ink, "msg": msg})
            if rest == "snapstroke":
                req = json.loads(body)
                pw, lines = note.lines()[req["page"]]
                k = note.ink["page_w"] / pw
                one = snapmod.snap_stroke(req["stroke"], lines, k)
                parts = (
                    [one]
                    if one
                    else (
                        snapmod.smart_snap_stroke(req["stroke"], lines, k, snapmod.body_height(lines, k))
                        if req.get("mode") == "smart"
                        else None
                    )
                )
                return self.json({"strokes": parts})
            if rest == "export":
                req = json.loads(body or b"{}")
                out = note.export(req.get("chapter"), lib.settings().get("markerHidesPaper", True))
                url = "exports/" + urllib.parse.quote(os.path.basename(out))
                return self.json({"pdf": out, "name": os.path.basename(out), "url": url, "download": note.library})
            return self.json({}, 404)

    return H


def serve(lib, host, port, open_browser, password=None):
    srv = http.server.ThreadingHTTPServer((host, port), make_handler(lib, password))
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, port)  # noqa: S104 (only builds the URL)
    print("penlift at", url, flush=True)
    if host not in ("127.0.0.1", "localhost", "::1") and not password:
        print(
            f"warning: listening on {host} without PENLIFT_PASSWORD; anyone who can reach it can read and change notes",
            flush=True,
        )
    if open_browser:
        webbrowser.open(url)
    srv.serve_forever()


def default_data():
    return os.environ.get("PENLIFT_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "penlift"
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?", help="edit just this .sdocx / .ink.json (no library)")
    ap.add_argument("--data", default=None)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args(argv)
    pw = os.environ.get("PENLIFT_PASSWORD") or None
    if a.src:
        path = a.src
        if path.endswith(".sdocx"):
            cand = inkmod.stem(path) + ".ink.json"
            path = cand if os.path.exists(cand) else inkmod.extract(path)
        lib = Library()
        lib.add_single(path)
    else:
        lib = Library(a.data or default_data())
    serve(lib, a.host, a.port, not a.no_open, pw)


if __name__ == "__main__":
    main()
