"""Server for the render benchmark: the bench page, pdfjs-dist, PDFs with HTTP range requests, and Penlift's page
images passed through from upstream, all on one origin and behind one emulated network.

The network is a fixed delay per request (one round trip before the first byte) and a bandwidth cap that all
responses share. It counts the bytes it writes per path, so aborted requests count for what they actually sent.
"""

import contextlib
import http.client
import http.server
import io
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parent
PDFJS = ROOT.parents[1] / "node_modules" / "pdfjs-dist"
RANGE = re.compile(r"bytes=(\d*)-(\d*)$")
CHUNK = 1 << 14
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
NETWORKS = {  # name: (round trip seconds, bytes per second; 0 = unlimited)
    "local": (0, 0),
    "lan": (0.02, 100e6 / 8),  # home Wi-Fi to a server nearby
    "remote": (0.06, 20e6 / 8),  # a tablet reaching a hosted server
}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    docs: ClassVar[dict[str, Path]] = {}
    index: bytes | None = None  # an optional start page at /
    upstream: str | None = None  # Penlift, for /n/ paths
    network, rtt, rate = "local", 0.0, 0.0
    sent: ClassVar[dict[str, int]] = {}
    log: ClassVar[list] = []  # (path, Range header, bytes written)
    lock = threading.Lock()
    pace = threading.Lock()
    free_at = 0.0  # when the shared link is free again

    def log_message(self, *args):
        pass

    def handle(self):
        with contextlib.suppress(ConnectionResetError, BrokenPipeError):  # PDF.js aborts requests it no longer needs
            super().handle()

    def resolve(self, path):
        if path == "/page.html":
            return ROOT / "page.html"
        if path == "/page.js":
            return ROOT / "page.js"
        if path.startswith("/pdfjs/"):
            p = (PDFJS / path[len("/pdfjs/") :]).resolve()
            return p if p.is_relative_to(PDFJS) else None
        if path.startswith("/doc/"):
            return self.docs.get(path[len("/doc/") :])
        return None

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/stats":
            with self.lock:
                body = json.dumps({"sent": self.sent, "log": self.log}).encode()
            return self.reply(200, "application/json", body)
        if path.startswith("/network/") and path[9:] in NETWORKS:
            network_set(path[9:])
            return self.reply(200, "text/plain", path[9:].encode())
        if path == "/network":
            return self.reply(200, "text/plain", Handler.network.encode())
        if path == "/stats/reset":
            with self.lock:
                self.sent.clear()
                self.log.clear()
            return self.reply(200, "text/plain", b"ok")
        # only documents travel the emulated network; app code (page, PDF.js) is cached by the installed app
        self.shaped = path.startswith(("/doc/", "/n/"))
        if self.rtt and self.shaped:
            time.sleep(self.rtt)
        if path == "/" and self.index is not None:
            return self.reply(200, "text/html; charset=utf-8", self.index)
        if path.startswith("/n/") and self.upstream:
            return self.proxy(path)
        f = self.resolve(path)
        if f is None and self.upstream:  # the rest of Penlift, so its editor works through this server too
            return self.proxy(path)
        if f is None or not f.is_file():
            return self.reply(404, "text/plain", b"not found")
        size = f.stat().st_size
        start, end, status = 0, size - 1, 200
        m = RANGE.match(self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
            else:
                start = max(0, size - int(m[2]))
            status = 206
        headers = {
            "Content-Type": mimetypes.guess_type(f.name)[0] or "application/octet-stream",
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
        }
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        with f.open("rb") as fh:
            fh.seek(start)
            self.send(path, status, headers, end - start + 1, fh)

    def proxy(self, path):
        u = urllib.parse.urlsplit(self.upstream)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=300)
        try:
            conn.request("GET", self.path)
            r = conn.getresponse()
            headers = {k: v for k, v in r.getheaders() if k.lower() in ("content-type", "cache-control", "set-cookie")}
            length = r.getheader("Content-Length")
            if length is None:  # chunked: Django streams its pages
                body = r.read()
                return self.send(path, r.status, headers, len(body), io.BytesIO(body))
            self.send(path, r.status, headers, int(length), r)
        finally:
            conn.close()

    def send(self, path, status, headers, length, src):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(length))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        left = length
        try:
            while left:
                chunk = src.read(min(left, CHUNK))
                if not chunk:
                    break
                self.throttle(len(chunk))
                self.wfile.write(chunk)
                left -= len(chunk)
                with self.lock:
                    self.sent[path] = self.sent.get(path, 0) + len(chunk)
        finally:
            with self.lock:
                self.log.append((path, self.headers.get("Range"), length - left))

    def throttle(self, n):
        if not (self.rate and self.shaped):
            return
        with Handler.pace:
            start = max(time.monotonic(), Handler.free_at)
            Handler.free_at = start + n / self.rate
            wait = Handler.free_at - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def reply(self, status, ctype, body):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)


def start(docs, port=0, index=None, upstream=None, network="local", host="127.0.0.1"):
    """Serve in a background thread. docs maps a name to a file path; returns the server."""
    Handler.docs = {name: Path(p) for name, p in docs.items()}
    Handler.index, Handler.upstream = index, upstream
    network_set(network)
    server = http.server.ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def network_set(name):
    Handler.network = name
    Handler.rtt, Handler.rate = NETWORKS[name]


if __name__ == "__main__":
    # by hand, e.g. for Zen: python bench/render/rangeserve.py 8790 book=/path/book.pdf
    port = int(sys.argv[1])
    srv = start(dict(a.split("=", 1) for a in sys.argv[2:]), port)
    print(f"http://127.0.0.1:{port}/page.html?mode=pdfjs&pdf=/doc/<name>", file=sys.stderr)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        os._exit(0)
