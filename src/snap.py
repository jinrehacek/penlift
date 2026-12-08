"""Snap straight highlighter strokes to the text line they cover.

python3 snap.py note.ink.json out.ink.json [lines|smart]

A highlighter stroke is snapped when it is roughly a straight horizontal line, the
text it covers sits on a single line, and that text is real PDF text (pdftotext finds it).
The snapped stroke runs from the first to the last covered word, centred on the line, with
a height a little larger than the line's text but short of the rows above and below.
Everything else stays as drawn.
"""

import copy
import math
import re
import statistics
import subprocess
import sys

import ink as inkmod
from render import HL_EXTEND

WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">')
LINE = re.compile(r"<line ")
PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">')

PAD_X = 0.25  # horizontal padding beyond first/last word, x line height
HEIGHT = 1.35  # band height, x line height
MAX_WOBBLE = 0.6  # a stroke counts as straight if its points span < this x width vertically
FILL = 0.9  # band height cap, x the distance to the nearest text row above or below


def fit_height(lines, k, x0, y0, x1, y1):
    """Band height for a row of text with core box (x0, y0, x1, y1), page units.
    pdftotext boxes are taller than the line spacing, so HEIGHT x box height would spill into the
    rows above and below; cap it at FILL x the distance to the nearest neighbouring row."""
    h, c = y1 - y0, (y0 + y1) / 2
    gap = None
    for words in lines:
        for w in words:
            wx0, wy0, wx1, wy1 = w[0] * k, w[1] * k, w[2] * k, w[3] * k
            if wx1 < x0 or wx0 > x1 or abs((wy1 - wy0) - h) > 0.15 * h:
                continue  # elsewhere on the page, or a sub/superscript
            d = abs((wy0 + wy1) / 2 - c)
            if d > 0.6 * h and (gap is None or d < gap):
                gap = d
    return min(HEIGHT * h, FILL * gap) if gap else HEIGHT * h


def text_lines(pdf, *, executable="pdftotext", output=None):
    """Per page: list of lines, each a list of word boxes (x0, y0, x1, y1) in PDF points, y down."""
    cmd = [executable, "-bbox-layout", pdf, output or "-"]
    if output is None:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    else:
        subprocess.run(cmd, check=True)
        out = output.read_text(encoding="utf-8")
    pages = []
    for chunk in out.split("<page ")[1:]:
        width = re.match(r'width="([\d.]+)"', chunk)
        if width is None:
            raise ValueError("pdftotext page without a width")
        w = float(width.group(1))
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
    # pdftotext splits a line with inline math into several "lines", so use every covered word;
    # but if the ordinary-height words sit on two different text rows, this is not a one-line highlight
    words = [b for _, b in hits]
    hm = statistics.median(b[3] - b[1] for b in words)
    normal = [b for b in words if abs((b[3] - b[1]) - hm) < 0.15 * hm] or words  # no sub/superscripts
    centres = [(b[1] + b[3]) / 2 for b in normal]
    if max(centres) - min(centres) > 0.6 * hm:
        return None
    y0 = statistics.median(b[1] for b in words)
    y1 = statistics.median(b[3] for b in words)
    h = y1 - y0
    x0 = min(b[0] for b in words) - PAD_X * h
    x1 = max(b[2] for b in words) + PAD_X * h
    width = fit_height(lines, k, x0, y0, x1, y1)
    ext = width * HL_EXTEND
    yc = (y0 + y1) / 2
    a, b = x0 + ext, x1 - ext
    if b - a < 1:
        a = b = (x0 + x1) / 2
        b += 0.5
    out = dict(s, width=round(width, 3), pts=[[round(a, 2), round(yc, 2), 0.5], [round(b, 2), round(yc, 2), 0.5]])
    out["snapped_from"] = {"width": s["width"], "pts": s["pts"]}
    return out


# ---------------------------------------------------------------------------
# Smart snap (experimental): a scribble over a formula or a block of text.
# Words whose box is mostly inside the scribble are "covered". Covered words are
# grouped into text lines; lines that overlap vertically (a display formula with
# its sub- and superscripts) merge into one block. Each block becomes one band,
# so a paragraph gets a band per line and a formula gets one box around it.

COVER = 0.55  # share of a word's sample points that must lie under the scribble
BLOCK_PAD = 0.2  # padding around a merged block, x its median text height


def _dist_seg(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = ((px - ax) * dx + (py - ay) * dy) / L if L else 0.0
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _covered(word, pts, r):
    x0, y0, x1, y1 = word
    hits = n = 0
    for fx in (0.15, 0.38, 0.62, 0.85):
        for fy in (0.25, 0.5, 0.75):
            px, py = x0 + fx * (x1 - x0), y0 + fy * (y1 - y0)
            n += 1
            if any(_dist_seg(px, py, *pts[i - 1], *pts[i]) <= r for i in range(1, len(pts))):
                hits += 1
    return hits / n >= COVER


def _band(s, x0, x1, yc, height, **extra):
    ext = height * HL_EXTEND
    a, b = x0 + ext, x1 - ext
    if b - a < 1:
        a = b = (x0 + x1) / 2
        b += 0.5
    return dict(
        s, width=round(height, 3), pts=[[round(a, 2), round(yc, 2), 0.5], [round(b, 2), round(yc, 2), 0.5]], **extra
    )


def body_height(lines, k):
    """Height of ordinary text on the page: the median word height (most words are body text)."""
    hs = [(w[3] - w[1]) * k for words in lines for w in words]
    return statistics.median(hs) if hs else None


def smart_snap_stroke(s, lines, k, body_h=None):
    """List of band strokes replacing a scribble, or None to keep it as drawn.
    body_h: the page's body-text height (page units); without it the covered words decide."""
    P = [(p[0], p[1]) for p in s["pts"]]
    if len(P) < 2:
        return None
    r = s["width"] / 2
    xs, ys = [p[0] for p in P], [p[1] for p in P]
    bx0, by0, bx1, by1 = min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r
    hits = []  # (line index, word box in page units)
    for li, words in enumerate(lines):
        for w in words:
            w = (w[0] * k, w[1] * k, w[2] * k, w[3] * k)
            if w[2] < bx0 or w[0] > bx1 or w[3] < by0 or w[1] > by1:
                continue
            if _covered(w, P, r):
                hits.append((li, w))
    if not hits:
        return None
    words = [w for _, w in hits]
    hn = body_h or statistics.median(w[3] - w[1] for w in words)
    normal = [w for w in words if abs((w[3] - w[1]) - hn) < 0.15 * hn]
    if not normal:  # only scripts / symbols under the scribble: box them
        normal = words
    # visual rows from ordinary-height words (pdftotext splits rows with math into fragments)
    rows = []
    for w in sorted(normal, key=lambda w: (w[1] + w[3]) / 2):
        c = (w[1] + w[3]) / 2
        if rows and c - rows[-1]["c"] < 0.6 * hn:
            r = rows[-1]
            r["words"].append(w)
            r["c"] = statistics.fmean((v[1] + v[3]) / 2 for v in r["words"])
        else:
            rows.append({"c": c, "words": [w]})
    for r in rows:
        r["core"] = (statistics.median(v[1] for v in r["words"]), statistics.median(v[3] for v in r["words"]))
    for w in words:  # sub/superscripts and big operators join the nearest row
        if w in normal:
            continue
        r = min(rows, key=lambda r: abs((w[1] + w[3]) / 2 - r["c"]))
        r["words"].append(w)
        r.setdefault("extra", []).append(w)

    def row_band(r, j):
        y0, y1 = r["core"]
        h = y1 - y0
        x0, x1 = min(v[0] for v in r["words"]), max(v[2] for v in r["words"])
        return _band(s, x0 - PAD_X * h, x1 + PAD_X * h, (y0 + y1) / 2, fit_height(lines, k, x0, y0, x1, y1))

    per_row = statistics.median(len(r["words"]) for r in rows)
    if len(rows) >= 2 and per_row >= 4:
        bands = [row_band(r, j) for j, r in enumerate(rows)]  # a paragraph: a band per row
    elif len(rows) == 1 and all(
        v[1] >= rows[0]["core"][0] - 0.5 * hn and v[3] <= rows[0]["core"][1] + 0.5 * hn for v in words
    ):
        bands = [row_band(rows[0], 0)]  # one row, scripts stay close
    else:  # a formula: one box around it
        pad = BLOCK_PAD * hn
        x0, y0 = min(w[0] for w in words) - pad, min(w[1] for w in words) - pad
        x1, y1 = max(w[2] for w in words) + pad, max(w[3] for w in words) + pad
        bands = [_band(s, x0, x1, (y0 + y1) / 2, y1 - y0)]
    out = []
    group = s["id"]
    for j, band in enumerate(bands):
        band.pop("snapped_from", None)
        if j == 0:
            band["snapped_from"] = {"width": s["width"], "pts": s["pts"]}
        else:
            band["id"] = "%s~%d" % (group, j)
            band["snap_part_of"] = group
        out.append(band)
    return out


def snap(ink, pdf, mode="lines"):
    return snap_lines(ink, text_lines(pdf), mode)


def snap_lines(ink, pages, mode="lines"):
    """mode "lines": straight single-line highlights only; "smart": also scribbles over formulas/blocks."""
    ink = copy.deepcopy(ink)
    done = total = 0
    for pg, (pw, lines) in zip(ink["pages"], pages, strict=False):
        k = ink["page_w"] / pw
        body_h = body_height(lines, k)
        out = []
        for s in pg["strokes"]:
            if s["tool"] != "highlighter" or "snapped_from" in s or "snap_part_of" in s:
                out.append(s)
                continue
            total += 1
            n = snap_stroke(s, lines, k)
            if n:
                out.append(n)
                done += 1
                continue
            parts = smart_snap_stroke(s, lines, k, body_h) if mode == "smart" else None
            if parts:
                out += parts
                done += 1
            else:
                out.append(s)
        pg["strokes"] = out
    return ink, done, total


def unsnap(ink):
    for pg in ink["pages"]:
        pg["strokes"] = [s for s in pg["strokes"] if "snap_part_of" not in s]
        for s in pg["strokes"]:
            orig = s.pop("snapped_from", None)
            if orig:
                s.update(orig)
    return ink


if __name__ == "__main__":
    src, out = sys.argv[1:3]
    ink = inkmod.load(src)
    res, done, total = snap(ink, inkmod.background_path(src, ink), sys.argv[3] if len(sys.argv) > 3 else "lines")
    inkmod.save(res, out)
    print("snapped %d of %d highlighter strokes" % (done, total))
