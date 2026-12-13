"""Penlift: lift your handwriting out of Samsung Notes (.sdocx) into clean PDFs.

  penlift export note.sdocx [-o out.pdf] [--snap]   PDF with the ink drawn over the document
           [--chapter "Linear codes"] [--pages 30-41]  ...or only one chapter / page range
  penlift chapters note.sdocx                       list chapters (from the PDF bookmarks)
  penlift serve  [--data DIR] [--host 0.0.0.0]     note library: upload, open, edit, export
  penlift worker [--data DIR] [--host 127.0.0.1]   internal note processing service
  penlift edit   note.sdocx [--port 8765]           browser editor for one file (no library)
  penlift admin  EMAIL                              create an admin account (PENLIFT_ACCOUNTS=on)
  penlift extract note.sdocx                        write note.ink.json + note.bg.pdf only
  penlift lift-images [--data DIR]                  make images movable in notes imported before
  penlift move-db penlift.sqlite3                   copy a SQLite database into PENLIFT_DATABASE_URL

The first run on note.sdocx writes note.ink.json next to it; later runs reuse that file, so
edits made in the editor (or by script) carry into every export.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import ink as inkmod  # noqa: E402


def slug(title):
    keep = "".join(ch if ch.isalnum() or ch in " -_.," else " " for ch in title)
    return " ".join(keep.split())[:80]


def chapter_out(path, chapter):
    """note - Parent - Chapter.pdf (the parent keeps the 11 "Homework" sections apart)."""
    import outline

    parts = outline.path(chapter).split(" / ")[-2:]
    return inkmod.stem(path) + " - " + " - ".join(slug(p) for p in parts) + ".pdf"


def ink_path(src):
    if src.endswith(".ink.json"):
        return src
    cand = inkmod.stem(src) + ".ink.json"
    return cand if os.path.exists(cand) else inkmod.extract(src)


def main():
    ap = argparse.ArgumentParser(
        prog="penlift", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("src")
    e.add_argument("-o", "--out")
    e.add_argument("--snap", action="store_true", help="snap straight highlights to text lines")
    e.add_argument("--chapter", help="export one chapter: a (part of a) bookmark title")
    e.add_argument("--pages", help="export a page range, e.g. 30-41 (1-based, inclusive)")
    e.add_argument(
        "--dots-over-marker",
        action="store_true",
        help="Samsung's look: the paper's dots or lines show through highlights",
    )
    ch = sub.add_parser("chapters")
    ch.add_argument("src")
    sv = sub.add_parser("serve", help="note library in the browser (upload, open, export)")
    sv.add_argument("--data", help="library folder (default ~/.local/share/penlift, or $PENLIFT_DATA)")
    sv.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to serve other devices; set PENLIFT_PASSWORD")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-open", action="store_true")
    w = sub.add_parser("worker", help="internal note processing service")
    w.add_argument("--data", help="library folder (default ~/.local/share/penlift, or $PENLIFT_DATA)")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8766)
    ad = sub.add_parser("admin", help="create an admin account (for PENLIFT_ACCOUNTS=on)")
    ad.add_argument("email")
    ad.add_argument("--data", help="library folder (default ~/.local/share/penlift, or $PENLIFT_DATA)")
    ad.add_argument("--password-file", help="read the password from this file instead of asking")
    d = sub.add_parser("edit")
    d.add_argument("src")
    d.add_argument("--port", type=int, default=8765)
    d.add_argument("--no-open", action="store_true")
    x = sub.add_parser("extract")
    x.add_argument("src")
    mv = sub.add_parser("move-db", help="copy users, notes, folders and settings from SQLite into Postgres")
    mv.add_argument("sqlite_file", help="the old database, e.g. ~/.local/share/penlift/penlift.sqlite3")
    li = sub.add_parser("lift-images", help="make images movable in library notes imported before that existed")
    li.add_argument("--data", help="library folder (default ~/.local/share/penlift, or $PENLIFT_DATA)")
    a = ap.parse_args()

    if a.cmd == "extract":
        print(inkmod.extract(a.src))
    elif a.cmd == "chapters":
        import outline

        path = ink_path(a.src)
        ink = inkmod.load(path)
        for c in outline.cached(inkmod.background_path(path, ink)):
            n = sum(len(ink["pages"][i]["strokes"]) for i in range(c["page"], c["end"]))
            print("%s%s  (p. %d-%d, %d strokes)" % ("  " * c["level"], c["title"], c["page"] + 1, c["end"], n))
    elif a.cmd == "export":
        import render

        path = ink_path(a.src)
        out = a.out or inkmod.stem(path) + (".snapped" if a.snap else "") + ".pdf"
        if a.snap:
            import snap

            ink = inkmod.load(path)
            res, done, total = snap.snap(ink, inkmod.background_path(path, ink))
            tmp = inkmod.stem(path) + ".snapped.ink.json"
            inkmod.save(res, tmp)
            print("snapped %d of %d highlights" % (done, total))
            path = tmp
        pages = chapter = None
        if a.chapter:
            import outline

            ink = inkmod.load(path)
            hits = outline.find(outline.cached(inkmod.background_path(path, ink)), a.chapter)
            if len(hits) != 1:
                sys.exit(
                    'chapter %r matches %d bookmarks%s\nnarrow it with a path, e.g. --chapter "Linear codes/Homework"'
                    % (
                        a.chapter,
                        len(hits),
                        "".join("\n  %s  (p. %d)" % (outline.path(h), h["page"] + 1) for h in hits[:20]),
                    )
                )
            chapter = hits[0]
            pages = list(range(chapter["page"], chapter["end"]))
            if not a.out:
                out = chapter_out(path, chapter)
        elif a.pages:
            lo, _, hi = a.pages.partition("-")
            pages = list(range(int(lo) - 1, int(hi or lo)))
            if not a.out:
                out = inkmod.stem(path) + f" - p{a.pages}.pdf"
        render.main(path, out, pages, chapter, not a.dots_over_marker)
        print(out)
    elif a.cmd == "edit":
        import serve

        serve.main([ink_path(a.src), "--port", str(a.port)] + (["--no-open"] if a.no_open else []))
    elif a.cmd == "serve":
        import serve

        serve.main(
            (["--data", a.data] if a.data else [])
            + ["--host", a.host, "--port", str(a.port)]
            + (["--no-open"] if a.no_open else [])
        )
    elif a.cmd == "lift-images":
        if a.data:
            os.environ["PENLIFT_DATA"] = os.path.abspath(a.data)
        import serve

        serve.setup()
        from django.conf import settings

        from library import Library
        from worker import WorkerError

        lib = Library(str(settings.DATA_DIR))
        for nid in sorted(os.listdir(os.path.join(lib.root(), "notes"))):
            try:
                with open(os.path.join(lib.note_dir(nid), "meta.json")) as f:
                    name = json.load(f)["name"]
            except (OSError, ValueError, KeyError):
                continue
            try:
                n = lib.lift_images(nid)
            except (WorkerError, ValueError) as exc:
                print(f"{name}: skipped ({exc})")
                continue
            if n:
                print(f"{name}: {n} images now movable")
    elif a.cmd == "admin":
        if a.data:
            os.environ["PENLIFT_DATA"] = os.path.abspath(a.data)
        import serve

        serve.admin_main(a.email, a.password_file)
    elif a.cmd == "move-db":
        if not os.environ.get("PENLIFT_DATABASE_URL"):
            sys.exit("set PENLIFT_DATABASE_URL to the database to copy into")
        if not os.path.isfile(a.sqlite_file):
            sys.exit(f"{a.sqlite_file}: no such file")
        import movedb

        try:
            copied = movedb.move(a.sqlite_file)
        except movedb.NotEmpty as exc:
            sys.exit(f"{exc}: move into a fresh database")
        for label, n in sorted(copied.items()):
            print(f"{n:6}  {label}")
        print("Done. Everyone logs in again; the note files stay in the data folder.")
    elif a.cmd == "worker":
        from worker import data_root, serve

        serve(a.data or data_root(), a.host, a.port)


if __name__ == "__main__":
    main()
