"""Try the two renderers by hand: imports the books once into a scratch Penlift, then serves a start page.

    uv run --with psutil python bench/render/demo.py WORKDIR name=book.pdf ... [--port 8790]

The start page links each book as Poppler images, PDF.js, linearized PDF.js and the real editor. Penlift runs on
port + 1. Imports are remembered in WORKDIR, so a restart is quick.
"""

import argparse
import html
import json
import threading
from pathlib import Path

import pikepdf
import rangeserve
from run import Penlift

SCRIPT = """<script>
const show = (t) => (document.getElementById("net").textContent = t);
fetch("/network").then((r) => r.text()).then(show);
for (const a of document.querySelectorAll("a[data-net]"))
  a.onclick = (e) => { e.preventDefault(); fetch("/network/" + a.dataset.net).then((r) => r.text()).then(show); };
</script>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("docs", nargs="+", help="name=path.pdf")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--also", action="append", default=[], help="another address to listen on, e.g. a tailnet IP")
    a = ap.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    penlift = Penlift(a.work, a.port + 1)
    known_path = a.work / "imported.json"
    known = json.loads(known_path.read_text()) if known_path.exists() else {}
    served, rows = {}, []
    for spec in a.docs:
        name, path = spec.split("=", 1)
        if name not in known:
            print(f"importing {name}…", flush=True)
            nid, bg, sizes = penlift.upload(path)
            lin = a.work / f"{name}.lin.pdf"
            with pikepdf.open(bg) as pdf:
                pdf.save(lin, linearize=True)
            (a.work / f"{name}.sizes.json").write_text(json.dumps(sizes))
            known[name] = {"id": nid, "bg": str(bg), "pages": len(sizes), "mb": Path(path).stat().st_size / 1e6}
            known_path.write_text(json.dumps(known, indent=1))
        k = known[name]
        served |= {
            f"{name}.pdf": Path(k["bg"]),
            f"{name}.lin.pdf": a.work / f"{name}.lin.pdf",
            f"{name}.sizes.json": a.work / f"{name}.sizes.json",
        }
        sizes = f"/doc/{name}.sizes.json"
        base = f"/n/{k['id']}/"  # through the bench server, so images share its origin and network
        links = [
            ("Poppler PNG", f"/page.html?mode=png&base={base}&sizes={sizes}"),
            ("PDF.js", f"/page.html?mode=pdfjs&pdf=/doc/{name}.pdf&sizes={sizes}"),
            ("PDF.js linearized", f"/page.html?mode=pdfjs&pdf=/doc/{name}.lin.pdf&sizes={sizes}"),
            ("Penlift editor", base),
        ]
        cells = " · ".join(f'<a href="{html.escape(u)}">{t}</a>' for t, u in links)
        rows.append(f"<li><b>{html.escape(name)}</b> ({k['pages']} pages, {k['mb']:.0f} MB): {cells}</li>")
    nets = " · ".join(
        f'<a href="#" data-net="{n}">{n}</a> ({rtt * 1000:.0f} ms, {rate * 8 / 1e6:.0f} Mbit/s)'
        if rate
        else f'<a href="#" data-net="{n}">{n}</a>'
        for n, (rtt, rate) in rangeserve.NETWORKS.items()
    )
    index = f"""<!doctype html><meta charset="utf-8"><title>Render bench</title>
<style>body{{font:16px/1.6 system-ui;margin:2rem;background:#1b1b1b;color:#ddd}}a{{color:#8bd}}</style>
<h1>Poppler vs PDF.js</h1>
<p>Open a book in each mode, ideally in a fresh private window so nothing is cached. The box in the corner shows the
first page time and the last jump; the buttons jump through the book. Poppler images stay cached on the server after
the first view, so the second Poppler visit shows the warm case.</p>
<ul>{"".join(rows)}</ul>
<p>Network for books and page images: {nets} (now <b id="net"></b>). It also slows the editor's page images.</p>
{SCRIPT}"""
    rangeserve.start(served, a.port, index.encode(), upstream=penlift.url)
    for host in a.also:
        rangeserve.start(served, a.port, index.encode(), upstream=penlift.url, host=host)
    print(f"open http://localhost:{a.port}/", flush=True)
    try:
        threading.Event().wait()
    finally:
        penlift.stop()


if __name__ == "__main__":
    main()
