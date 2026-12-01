"""Snap straight highlighter strokes to the text line they cover.

python3 snap.py note.ink.json out.ink.json

A highlighter stroke is snapped when it is roughly a straight horizontal line, the
text it covers sits on a single line, and that text is real PDF text (pdftotext finds it).
The snapped stroke runs from the first to the last covered word, centred on the line, with
a height a little larger than the line's text. Everything else stays as drawn.
"""
import copy
import re
import statistics
import subprocess
import sys

import ink as inkmod
from render import HL_EXTEND

WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">')
LINE = re.compile(r"<line ")
PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">')

PAD_X = 0.25      # horizontal padding beyond first/last word, x line height
HEIGHT = 1.35     # band height, x line height
MAX_WOBBLE = 0.6  # a stroke counts as straight if its points span < this x width vertically


def text_lines(pdf):
    """Per page: list of lines, each a list of word boxes (x0, y0, x1, y1) in PDF points, y down."""
    out = subprocess.run(["pdftotext", "-bbox-layout", pdf, "-"], capture_output=True, text=True, check=True).stdout
    pages = []
    for chunk in out.split("<page ")[1:]:
        w = float(re.match(r'width="([\d.]+)"', chunk).group(1))
        lines = []
        for lc in LINE.split(chunk)[1:]:
            words = [tuple(map(float, m.groups())) for m in WORD.finditer(lc)]
            if words:
                lines.append(words)
        pages.append((w, lines))
    return pages


def snap_stroke(s, lines, k):
    P = s["pts"]
    w = s["width"]
    xs, ys = [p[0] for p in P], [p[1] for p in P]
    if max(ys) - min(ys) > MAX_WOBBLE * w or max(xs) - min(xs) < 0.5 * w:
        return None
    cy = statistics.fmean(ys)
    band0, band1 = cy - w / 2, cy + w / 2
    reach = w / 2  # Samsung's round caps reach half a width past the end points
    sx0, sx1 = min(xs) - reach, max(xs) + reach
    hits = []
    for li, words in enumerate(lines):
        for x0, y0, x1, y1 in words:
            x0, y0, x1, y1 = x0 * k, y0 * k, x1 * k, y1 * k
            vo = min(y1, band1) - max(y0, band0)
            ho = min(x1, sx1) - max(x0, sx0)
            if vo >= 0.5 * (y1 - y0) and ho >= 0.5 * (x1 - x0):
                hits.append((li, (x0, y0, x1, y1)))
    if not hits:
        return None
    # keep the single line closest to the stroke centre
    by_line = {}
    for li, b in hits:
        by_line.setdefault(li, []).append(b)
    li = min(by_line, key=lambda i: abs(statistics.fmean((b[1] + b[3]) / 2 for b in by_line[i]) - cy))
    words = by_line[li]
    y0 = statistics.median(b[1] for b in words)
    y1 = statistics.median(b[3] for b in words)
    h = y1 - y0
    x0 = min(b[0] for b in words) - PAD_X * h
    x1 = max(b[2] for b in words) + PAD_X * h
    width = HEIGHT * h
    ext = width * HL_EXTEND
    yc = (y0 + y1) / 2
    a, b = x0 + ext, x1 - ext
    if b - a < 1:
        a = b = (x0 + x1) / 2
        b += 0.5
    out = dict(s, width=round(width, 3), pts=[[round(a, 2), round(yc, 2), 0.5], [round(b, 2), round(yc, 2), 0.5]])
    out["snapped_from"] = {"width": s["width"], "pts": s["pts"]}
    return out


def snap(ink, pdf):
    ink = copy.deepcopy(ink)
    pages = text_lines(pdf)
    done = total = 0
    for pg, (pw, lines) in zip(ink["pages"], pages):
        k = ink["page_w"] / pw
        for i, s in enumerate(pg["strokes"]):
            if s["tool"] != "highlighter" or "snapped_from" in s:
                continue
            total += 1
            n = snap_stroke(s, lines, k)
            if n:
                pg["strokes"][i] = n
                done += 1
    return ink, done, total


def unsnap(ink):
    for pg in ink["pages"]:
        for s in pg["strokes"]:
            orig = s.pop("snapped_from", None)
            if orig:
                s.update(orig)
    return ink


if __name__ == "__main__":
    src, out = sys.argv[1:3]
    ink = inkmod.load(src)
    res, done, total = snap(ink, inkmod.background_path(src, ink))
    inkmod.save(res, out)
    print("snapped %d of %d highlighter strokes" % (done, total))
