"""sdocx-ink: export and edit Samsung Notes (.sdocx) handwriting.

  sdocx-ink export note.sdocx [-o out.pdf] [--snap]   PDF with the ink drawn over the document
  sdocx-ink edit   note.sdocx [--port 8765]           browser editor (move, delete, draw, recolor)
  sdocx-ink extract note.sdocx                        write note.ink.json + note.bg.pdf only

The first run on note.sdocx writes note.ink.json next to it; later runs reuse that file, so
edits made in the editor (or by script) carry into every export.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import ink as inkmod  # noqa: E402


def ink_path(src):
    if src.endswith(".ink.json"):
        return src
    cand = inkmod.stem(src) + ".ink.json"
    return cand if os.path.exists(cand) else inkmod.extract(src)


def main():
    ap = argparse.ArgumentParser(prog="sdocx-ink", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("src")
    e.add_argument("-o", "--out")
    e.add_argument("--snap", action="store_true", help="snap straight highlights to text lines")
    d = sub.add_parser("edit")
    d.add_argument("src")
    d.add_argument("--port", type=int, default=8765)
    d.add_argument("--no-open", action="store_true")
    x = sub.add_parser("extract")
    x.add_argument("src")
    a = ap.parse_args()

    if a.cmd == "extract":
        print(inkmod.extract(a.src))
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
        render.main(path, out)
        print(out)
    elif a.cmd == "edit":
        import serve
        sys.argv = ["serve", ink_path(a.src), "--port", str(a.port)] + (["--no-open"] if a.no_open else [])
        serve.main()


if __name__ == "__main__":
    main()
