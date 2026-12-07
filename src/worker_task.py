"""Run one task after applying limits. Invoked by worker.py with an isolated Python environment."""

import json
import os
import resource
import subprocess
import sys
import zipfile
from pathlib import Path

# Python's isolated mode leaves the script directory off sys.path.
sys.path.insert(0, str(Path(__file__).parent))
from worker_sandbox import UNAVAILABLE, restrict


def page_png(pdf, out, page, dpi, executable="pdftocairo"):
    p = str(page + 1)
    subprocess.run(
        [executable, "-png", "-transp", "-r", str(dpi), "-singlefile", "-f", p, "-l", p, pdf, out],
        check=True,
    )


def import_note(note, output, ext, poppler, archive_limits):
    import pikepdf

    import ink
    import render
    from sdocx import ArchiveTooLarge

    src = str(note / ("source" + ext))
    base = str(output / "note")
    try:
        path = (
            ink.extract(src, base + ".ink.json", archive_limits=archive_limits)
            if ext == ".sdocx"
            else (ink.from_pdf(src, base))
        )
        data = ink.load(path)
        # Include page 1's ink so handwritten notes get a meaningful thumbnail.
        first = output / "thumb.pdf"
        render.main(path, first, [0])
        subprocess.run([poppler, "-png", "-singlefile", "-scale-to", "360", first, output / "thumb"], check=True)
        return {"pages": len(data["pages"]), "strokes": sum(len(p["strokes"]) for p in data["pages"])}
    except ArchiveTooLarge:
        sys.exit(3)
    except zipfile.BadZipFile:
        sys.exit(4)
    except (pikepdf.PdfError, ValueError, KeyError, IndexError):
        sys.exit(2)


def perform(op, note, output, args, poppler, archive_limits):
    bg = str(note / "note.bg.pdf")
    if op == "page":
        page_png(bg, output / "page", args["page"], args["dpi"], poppler["pdftocairo"])
        return None
    if op == "lines":
        import snap

        return snap.text_lines(bg, executable=poppler["pdftotext"], output=output / "text.html")
    if op == "sizes":
        import pikepdf

        with pikepdf.open(bg) as pdf:
            return [[float(v) for v in page.mediabox] for page in pdf.pages]
    if op == "import":
        return import_note(note, output, args["ext"], poppler["pdftocairo"], archive_limits)

    import outline

    if op == "chapters":
        return outline.public_with_paths(outline.cached(bg))

    import render

    chapter = args.get("chapter")
    if chapter is None:
        ch, pages, parts = None, None, []
    else:
        try:
            ch = outline.cached(bg)[chapter]
        except IndexError:
            sys.exit(2)
        pages = list(range(ch["page"], ch["end"]))
        parts = outline.path(ch).split(" / ")[-2:]
    render.main(str(note / "note.ink.json"), output / "export.pdf", pages, ch, args["marker"], background=bg)
    return parts


def main():
    op, note, output = sys.argv[1:]
    config = json.load(sys.stdin)
    for name in ("AS", "CPU", "FSIZE"):
        limit = config["limits"][name]
        resource.setrlimit(getattr(resource, "RLIMIT_" + name), (limit, limit))
    note, output = Path(note), Path(output)
    if not restrict(note, output, config["poppler"]):
        os.write(2, UNAVAILABLE)
    result = perform(op, note, output, config["args"], config["poppler"], config["archive_limits"])
    if op != "page":
        with (output / "result.json").open("w") as f:
            json.dump(result, f)


if __name__ == "__main__":
    main()
