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


def linearize(path):
    """Rewrite the background so page 1 and an index of its objects come first. The editor reads it in byte ranges
    with PDF.js, and on a 1,555-page textbook this cut the first page from 1.8 to 1.1 s and the bytes by a third."""
    import pikepdf

    tmp = path.with_suffix(".lin.pdf")
    try:
        with pikepdf.open(path) as pdf:
            pdf.save(tmp, linearize=True)
    except pikepdf.PdfError:  # unusual but readable files stay as they were
        tmp.unlink(missing_ok=True)
        return
    tmp.replace(path)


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
        linearize(output / "note.bg.pdf")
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


def compose(note, output, poppler):
    """A new background PDF from pages of other notes' backgrounds, which the web app copied to parts/.
    compose.json lists the segments in order: {"pdf": "parts/N.pdf", "pages": [0-based], "title": str}.
    Bookmarks on kept pages come along. With more than one segment, each segment's bookmarks nest under one
    named after its note."""
    import pikepdf

    import outline
    import render

    with (note / "compose.json").open() as f:
        segments = json.load(f)["segments"]
    out, sources, tree = pikepdf.new(), [], []
    for segment in segments:
        path = note / segment["pdf"]
        src = pikepdf.open(path)
        sources.append(src)  # pages copied from it need it open until the save
        start = len(out.pages)
        at = {}  # source page -> its places in the output: a page can come more than once
        for page in segment["pages"]:
            at.setdefault(page, []).append(len(out.pages))
            out.pages.append(src.pages[page])
        marks = _bookmarks(outline.chapters(str(path)), at, out.pages)
        if len(segments) > 1:
            head = pikepdf.OutlineItem(segment["title"], start)
            head.children.extend(marks)
            marks = [head]
        tree.extend(marks)
    with out.open_outline() as ol:
        ol.root.extend(tree)
    out.save(output / "note.bg.pdf", linearize=True)
    for src in sources:
        src.close()
    ink = str(note / "note.ink.json")
    render.main(ink, output / "thumb.pdf", [0], background=str(output / "note.bg.pdf"))
    thumb = [poppler, "-png", "-singlefile", "-scale-to", "360", output / "thumb.pdf", output / "thumb"]
    subprocess.run(thumb, check=True)
    pages = ink_pages(ink)
    return {"pages": len(pages), "strokes": sum(len(p["strokes"]) for p in pages)}


def _bookmarks(chapters, at, pages):
    """The source's bookmarks on kept pages, as OutlineItems for the composed PDF. at maps a source page to its
    places in the output, and a page that comes twice gets its bookmarks twice. They come in output order, so a
    chapter still runs to the next bookmark when the pages were reordered. A bookmark nests under its nearest kept
    ancestor in the source, and only if that ancestor comes before it in the output; otherwise it moves up."""
    import pikepdf

    parents = []  # the source index of each bookmark's parent
    for i, ch in enumerate(chapters):
        up = i - 1
        while up >= 0 and chapters[up]["level"] >= ch["level"]:
            up -= 1
        parents.append(up if up >= 0 else None)

    def ancestors(i):
        while (i := parents[i]) is not None:
            yield i

    kept = [(target, i) for i, ch in enumerate(chapters) for target in at.get(ch["page"], ())]
    kept.sort(key=lambda t: (t[0], chapters[t[1]]["y"] or 0, t[1]))
    marks, stack = [], []  # stack: (source index, item) of the open branch
    for target, i in kept:
        ch = chapters[i]
        box = [float(v) for v in pages[target].mediabox]
        kw = {"top": box[3] - ch["y"] * (box[3] - box[1])} if ch["y"] is not None else {}
        item = pikepdf.OutlineItem(ch["title"], target, "XYZ" if kw else None, **kw)
        mine = set(ancestors(i))
        while stack and stack[-1][0] not in mine:
            stack.pop()
        (stack[-1][1].children if stack else marks).append(item)
        stack.append((i, item))
    return marks


def ink_pages(path):
    with open(path) as f:
        return json.load(f)["pages"]


def perform(op, note, output, args, poppler, archive_limits):
    bg = str(note / "note.bg.pdf")
    if op == "lines":
        import snap

        return snap.text_lines(bg, executable=poppler["pdftotext"], output=output / "text.html")
    if op == "view":
        import viewcopy

        result = viewcopy.make(bg, output / "view.pdf", dpi=args["dpi"])
        if not result["kept"]:
            (output / "view.pdf").touch()  # every output must exist; an empty one means no copy
        return result
    if op == "words":
        import find

        return {"pages": find.extract(bg, output / "words.tsv", executable=poppler["pdftotext"])}
    if op == "sizes":
        import pikepdf

        with pikepdf.open(bg) as pdf:
            return [[float(v) for v in page.mediabox] for page in pdf.pages]
    if op == "import":
        return import_note(note, output, args["ext"], poppler["pdftocairo"], archive_limits)
    if op == "compose":
        import pikepdf

        try:
            return compose(note, output, poppler["pdftocairo"])
        except (pikepdf.PdfError, ValueError, KeyError, IndexError, TypeError):
            sys.exit(2)

    import outline

    if op == "chapters":
        return outline.public_with_paths(outline.cached(bg))

    import render

    if op == "page":  # one page with its ink, as a picture an agent can read
        if args["page"] >= len(ink_pages(note / "note.ink.json")):
            sys.exit(2)
        render.main(
            str(note / "note.ink.json"), output / "page.pdf", [args["page"]], None, args["marker"], background=bg
        )
        png = [
            poppler["pdftocairo"],
            "-png",
            "-singlefile",
            "-r",
            str(args["dpi"]),
            output / "page.pdf",
            output / "page",
        ]
        subprocess.run(png, check=True)
        (output / "page.pdf").unlink()
        return {"page": args["page"]}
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
    with (output / "result.json").open("w") as f:
        json.dump(result, f)


if __name__ == "__main__":
    main()
