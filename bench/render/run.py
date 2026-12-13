"""Compare Poppler page images with PDF.js range requests on the same documents and the same page layout.

    uv run --with playwright==1.64.0 --with psutil python bench/render/run.py OUT name=book.pdf ...

Starts a throwaway Penlift server (its own data and cache folders), imports each PDF, then opens bench/render/page.html
in fresh headless Chromium and Firefox per run, for each arm:
    png-cold   Poppler images, page image cache emptied first (the first reader of a page)
    png-warm   Poppler images already rendered (every later reader)
    pdfjs      PDF.js on Penlift's note.bg.pdf, as imported
    pdfjs-lin  the same PDF linearized (--linearize)
Each run measures the first readable page, then jumps to pages at 25, 50, 75 and 97 % of the document. It reports
browser and server CPU seconds, the browser's peak memory (PSS over its process tree) and the bytes the page fetched.
"""

import argparse
import contextlib
import glob
import http.cookiejar
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pikepdf
import psutil
import rangeserve

REPO = Path(__file__).resolve().parents[2]
JUMPS = (0.25, 0.5, 0.75, 0.97)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


JAR = http.cookiejar.CookieJar()
OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(JAR))


def get_json(url, data=None, headers=None):
    headers = dict(headers or {})
    if data is not None:  # Django wants the CSRF cookie echoed back in a header
        if not any(c.name == "csrftoken" for c in JAR):
            OPENER.open(url.rsplit("/api/", 1)[0] + "/", timeout=30).read()
        headers["X-CSRFToken"] = next(c.value for c in JAR if c.name == "csrftoken")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with OPENER.open(req, timeout=600) as r:
        return json.load(r)


class Penlift:
    """A Penlift server in a scratch folder, accounts off."""

    def __init__(self, work, port=0):
        self.data, self.cache = work / "data", work / "cache"
        self.port = port or free_port()
        self.url = f"http://127.0.0.1:{self.port}/"
        env = {**os.environ, "PENLIFT_CACHE": str(self.cache)}
        self.proc = subprocess.Popen(
            [
                str(REPO / ".venv" / "bin" / "python"),
                str(REPO / "src" / "cli.py"),
                "serve",
                "--data",
                str(self.data),
                "--port",
                str(self.port),
                "--no-open",
            ],
            cwd=REPO,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=open(work / "penlift.log", "w"),  # noqa: SIM115
        )
        for _ in range(300):
            with contextlib.suppress(OSError):
                urllib.request.urlopen(self.url + "api/notes", timeout=2)
                return
            time.sleep(0.1)
        raise RuntimeError("penlift did not start; see penlift.log")

    def upload(self, path):
        with open(path, "rb") as f:
            body = f.read()
        nid = get_json(
            self.url + "api/upload",
            body,
            {"X-Filename": urllib.parse.quote(Path(path).name), "Content-Type": "application/octet-stream"},
        )["id"]
        (bg,) = glob.glob(str(self.data / "**" / nid / "note.bg.pdf"), recursive=True)
        sizes = get_json(f"{self.url}n/{nid}/ink")["meta"]["sizes"]
        return nid, Path(bg), sizes

    def drop_page_images(self):
        for p in glob.glob(str(self.cache / "notes" / "*" / "t*-*.png")):
            os.remove(p)

    def cpu(self):
        p = psutil.Process(self.proc.pid)
        t = p.cpu_times()  # children_* covers worker processes that already exited
        return t.user + t.system + t.children_user + t.children_system + sum(cpu(c) for c in live(p))

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)


def live(p):
    with contextlib.suppress(psutil.Error):
        return p.children(recursive=True)
    return []


def cpu(p):
    with contextlib.suppress(psutil.Error):
        t = p.cpu_times()
        return t.user + t.system
    return 0.0


class Sampler(threading.Thread):
    """The browser's process tree every 200 ms: peak PSS, and CPU seconds per process, so that processes which
    exit before the end of the run still count."""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.stop = 0, threading.Event()
        self.base, self.last = {}, {}
        self.tick(first=True)

    def tick(self, first=False):
        total = 0
        for p in browser_procs():
            with contextlib.suppress(psutil.Error):
                key = (p.pid, p.create_time())
                t = cpu(p)
                self.base.setdefault(key, t if first else 0.0)
                self.last[key] = t
                total += p.memory_full_info().pss
        self.peak = max(self.peak, total)

    def run(self):
        while not self.stop.wait(0.2):
            self.tick()

    def finish(self):
        self.stop.set()
        self.join()
        self.tick()
        return sum(self.last[k] - self.base[k] for k in self.last)


def browser_procs():
    """Everything under Playwright's driver: the browser and its content processes."""
    drivers = [p for p in psutil.Process().children() if "playwright/driver" in " ".join(p.cmdline()[:1])]
    return [p for d in drivers for p in live(d)]


def run_once(pw, kind, page_url, n, penlift, dpr, stats):
    browser = getattr(pw, kind).launch()
    try:
        ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=dpr)
        page = ctx.new_page()
        urllib.request.urlopen(stats + "/reset").read()
        sampler = Sampler()
        sampler.start()
        s0 = penlift.cpu()
        page.goto(page_url, wait_until="commit")
        page.wait_for_function("window.bench && window.bench.done && 0 in window.bench.ready", timeout=180_000)
        first = page.evaluate("bench.ready[0]")
        settle(page)
        jumps = []
        for f in JUMPS:
            i = round(f * (n - 1))
            page.evaluate("i => bench.jump(i)", i)
            page.wait_for_function("i => i in bench.ready", arg=i, timeout=180_000)
            jumps.append(page.evaluate("i => bench.ready[i] - bench.jumpAt", i))
            settle(page)
        browser_cpu, server_cpu = sampler.finish(), penlift.cpu() - s0
        errors = page.evaluate("bench.errors")
        # what the server wrote, so a request PDF.js aborts counts for what it actually transferred
        sent = get_json(stats)["sent"]
        doc_bytes = sum(v for k, v in sent.items() if k.endswith(".pdf") or "/bg/" in k)
        return {
            "first_ms": first,
            "jump_ms": jumps,
            "browser_cpu_s": browser_cpu,
            "server_cpu_s": server_cpu,
            "peak_pss_mb": sampler.peak / 2**20,
            "doc_bytes": doc_bytes,
            "errors": errors,
        }
    finally:
        browser.close()


def settle(page, quiet=0.5):
    """Wait until no page has been requested and not yet drawn for `quiet` seconds."""
    deadline, calm = time.time() + 120, None
    while time.time() < deadline:
        pending = page.evaluate("Object.keys(bench.requested).filter(i => !(i in bench.ready)).length")
        if pending:
            calm = None
        elif calm is None:
            calm = time.time()
        elif time.time() - calm >= quiet:
            return
        time.sleep(0.05)


def main():
    from playwright.sync_api import sync_playwright  # not needed by demo.py

    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("docs", nargs="+", help="name=path.pdf")
    ap.add_argument("--browsers", default="chromium,firefox")
    ap.add_argument("--arms", default="pdfjs,pdfjs-lin", help="png-cold and png-warm need a checkout before bg.pdf")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--dpr", type=float, default=1)
    ap.add_argument("--networks", default="local,lan,remote", help=", ".join(rangeserve.NETWORKS))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    work = a.out / "work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    penlift = Penlift(work)
    results = []
    try:
        served, notes = {}, {}
        for spec in a.docs:
            name, path = spec.split("=", 1)
            t = time.time()
            nid, bg, sizes = penlift.upload(path)
            print(f"imported {name}: {len(sizes)} pages in {time.time() - t:.1f} s", file=sys.stderr)
            (work / f"{name}.sizes.json").write_text(json.dumps(sizes))
            served[f"{name}.sizes.json"] = work / f"{name}.sizes.json"
            served[f"{name}.pdf"] = bg
            if "pdfjs-lin" in a.arms:
                lin = work / f"{name}.lin.pdf"
                with pikepdf.open(bg) as pdf:
                    pdf.save(lin, linearize=True)
                served[f"{name}.lin.pdf"] = lin
            notes[name] = (nid, len(sizes))
        bs = rangeserve.start(served, upstream=penlift.url)
        bench = f"http://127.0.0.1:{bs.server_address[1]}/page.html"
        stats = f"http://127.0.0.1:{bs.server_address[1]}/stats"
        with sync_playwright() as pw:
            for name, (nid, n) in notes.items():
                sizes = f"/doc/{name}.sizes.json"
                for net in a.networks.split(","):
                    for kind in a.browsers.split(","):
                        for arm in a.arms.split(","):
                            if arm == "png-warm":  # render every page the runs touch once, untimed
                                rangeserve.network_set("local")
                                run_once(
                                    pw, kind, f"{bench}?mode=png&base=/n/{nid}/&sizes={sizes}", n, penlift, a.dpr, stats
                                )
                            rangeserve.network_set(net)
                            for rep in range(a.reps):
                                if arm == "png-cold":
                                    penlift.drop_page_images()
                                if arm.startswith("png"):
                                    url = f"{bench}?mode=png&base=/n/{nid}/&sizes={sizes}"
                                else:
                                    pdf = f"{name}.lin.pdf" if arm == "pdfjs-lin" else f"{name}.pdf"
                                    url = f"{bench}?mode=pdfjs&pdf=/doc/{pdf}&sizes={sizes}"
                                r = run_once(pw, kind, url, n, penlift, a.dpr, stats)
                                r.update(doc=name, pages=n, network=net, browser=kind, arm=arm, rep=rep, dpr=a.dpr)
                                results.append(r)
                                print(json.dumps(r), file=sys.stderr)
                                (a.out / "results.json").write_text(json.dumps(results, indent=1))
    finally:
        penlift.stop()
    summarize(results, a.out / "summary.md")


def summarize(results, path):
    med = statistics.median
    head = "doc | network | browser | arm | first page ms | median jump ms | slowest jump ms"
    head += " | browser CPU s | server CPU s | peak MB | MB fetched"
    rows = [
        f"| {head} |",
        "|" + "---|" * 11,
    ]
    keys = list(dict.fromkeys((r["doc"], r["network"], r["browser"], r["arm"]) for r in results))
    for k in keys:
        rs = [r for r in results if (r["doc"], r["network"], r["browser"], r["arm"]) == k]
        rows.append(
            "| {} | {} | {} | {} | {:.0f} | {:.0f} | {:.0f} | {:.1f} | {:.1f} | {:.0f} | {:.1f} |".format(
                *k,
                med(r["first_ms"] for r in rs),
                med(med(r["jump_ms"]) for r in rs),
                med(max(r["jump_ms"]) for r in rs),
                med(r["browser_cpu_s"] for r in rs),
                med(r["server_cpu_s"] for r in rs),
                med(r["peak_pss_mb"] for r in rs),
                med(r["doc_bytes"] for r in rs) / 1e6,
            )
        )
    errs = sorted({e for r in results for e in r["errors"]})
    path.write_text("\n".join(rows) + ("\n\nErrors:\n" + "\n".join(f"- {e}" for e in errs[:30]) if errs else "") + "\n")
    print(path.read_text())


if __name__ == "__main__":
    main()
