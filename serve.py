"""Local ink editor: python3 serve.py note.sdocx|note.ink.json [--port 8765] [--no-open]

Serves editor.html on 127.0.0.1, page backgrounds as PNG, and saves/exports the ink file.
"""
import argparse
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import webbrowser

import pikepdf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ink as inkmod  # noqa: E402
import render  # noqa: E402
import snap as snapmod  # noqa: E402
import outline  # noqa: E402
import cli  # noqa: E402

DPIS = (144, 216, 300, 432, 600, 864)  # resolution tiers the editor may ask for


class State:
    def __init__(self, path):
        self.path = path
        self.ink = inkmod.load(path)
        self.bg = inkmod.background_path(path, self.ink)
        pdf = pikepdf.open(self.bg)
        self.sizes = [[float(v) for v in p.mediabox] for p in pdf.pages]
        key = hashlib.sha1(os.path.abspath(self.bg).encode()).hexdigest()[:12]
        self.cache = os.path.join(tempfile.gettempdir(), "sdocx-ink-" + key)
        os.makedirs(self.cache, exist_ok=True)
        self._lines = None
        self.locks = {}
        self.locks_guard = threading.Lock()

    def lines(self):
        if self._lines is None:
            self._lines = snapmod.text_lines(self.bg)
        return self._lines

    def page_png(self, i, dpi):
        out = os.path.join(self.cache, "t%d-%d.png" % (i, dpi))  # transparent background
        if not os.path.exists(out):
            with self.locks_guard:
                lock = self.locks.setdefault(out, threading.Lock())
            with lock:  # one render per image; different pages render in parallel
                if not os.path.exists(out):
                    subprocess.run(["pdftocairo", "-png", "-transp", "-r", str(dpi), "-singlefile", "-f", str(i + 1),
                                    "-l", str(i + 1), self.bg, out[:-4]], check=True)
        return out


def make_handler(st):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json"):
            if isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = self.path.split("?")[0]
            if p == "/":
                with open(os.path.join(HERE, "editor.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if p == "/ink":
                meta = {"name": os.path.basename(st.path), "sizes": st.sizes}
                return self.send(200, json.dumps({"meta": meta, "ink": st.ink}))
            if p == "/chapters":
                chs = outline.public(outline.cached(st.bg))
                for c in chs:
                    c["path"] = outline.path(outline.cached(st.bg)[c["index"]])
                return self.send(200, json.dumps(chs))
            if p == "/icon.svg":
                with open(os.path.join(HERE, "icon.svg"), "rb") as f:
                    return self.send(200, f.read(), "image/svg+xml")
            if p.startswith("/bg/") and p.endswith(".png"):
                q = dict(kv.split("=", 1) for kv in self.path.partition("?")[2].split("&") if "=" in kv)
                try:
                    i = int(p[4:-4])
                    dpi = int(q.get("dpi", DPIS[0]))
                    assert 0 <= i < len(st.sizes) and dpi in DPIS
                except (ValueError, AssertionError):
                    return self.send(404, "{}")
                with open(st.page_png(i, dpi), "rb") as f:
                    return self.send(200, f.read(), "image/png")
            self.send(404, "{}")

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(n)
            if self.path == "/ink":
                st.ink = json.loads(body)
                bak = st.path + ".orig"
                if not os.path.exists(bak):
                    os.replace(st.path, bak)  # keep the very first version once
                inkmod.save(st.ink, st.path)
                return self.send(200, json.dumps({"saved": st.path}))
            if self.path in ("/snap", "/unsnap"):
                st.ink = json.loads(body)  # the editor's current (possibly unsaved) state
                if self.path == "/snap":
                    st.ink, done, total = snapmod.snap(st.ink, st.bg)
                    msg = "snapped %d of %d highlights" % (done, total)
                else:
                    st.ink = snapmod.unsnap(st.ink)
                    msg = "restored hand-drawn highlights"
                return self.send(200, json.dumps({"ink": st.ink, "msg": msg}))
            if self.path == "/snapstroke":
                req = json.loads(body)
                pw, lines = st.lines()[req["page"]]
                snapped = snapmod.snap_stroke(req["stroke"], lines, st.ink["page_w"] / pw)
                return self.send(200, json.dumps({"stroke": snapped}))
            if self.path == "/export":
                req = json.loads(body or b"{}")
                if req.get("chapter") is not None:
                    ch = outline.cached(st.bg)[int(req["chapter"])]
                    out = cli.chapter_out(st.path, ch)
                    render.main(st.path, out, list(range(ch["page"], ch["end"])), ch)
                else:
                    out = inkmod.stem(st.path) + ".pdf"
                    render.main(st.path, out)
                return self.send(200, json.dumps({"pdf": out}))
            self.send(404, "{}")

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    path = a.src
    if path.endswith(".sdocx"):
        cand = inkmod.stem(path) + ".ink.json"
        path = cand if os.path.exists(cand) else inkmod.extract(path)
    st = State(path)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(st))
    url = "http://127.0.0.1:%d/" % a.port
    print("editing", path, "at", url, flush=True)
    if not a.no_open:
        webbrowser.open(url)
    srv.serve_forever()


if __name__ == "__main__":
    main()
