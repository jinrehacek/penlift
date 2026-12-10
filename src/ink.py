"""Editable ink layer for a Samsung Notes export.

`extract(note.sdocx)` writes two files next to it:
  note.ink.json  strokes per page (editable by hand, by script, or in the editor)
  note.bg.pdf    the background PDF, untouched
  note.images/   the note's placed images, one <hash>.png each

ink.json:
  {"background": "note.bg.pdf", "page_w": 1440,
   "pages": [{"strokes": [{"id", "tool": "pen"|"highlighter", "color": "#rrggbb",
                           "alpha": 0..1, "width": float, "pts": [[x, y, pressure], ...],
                           "wf": [factor, ...] (optional: line width = width x factor at each point)}],
              "paper": "#rrggbb" (optional: page color, painted under the highlights),
              "images": [{"id", "file": "<hash>.png", "bbox": [x0, y0, x1, y1]}] (optional: placed
                         images, above the page and the highlights, under the pen ink)}]}
Coordinates are page units: the page is 1440 wide, y grows downwards.

Script helpers (all take the loaded dict):
  find(ink, page=None, tool=None, color=None, bbox=None) -> [(page_index, stroke)]
  delete(ink, ids) / move(ink, ids, dx, dy) / recolor(ink, ids, "#rrggbb")
  add(ink, page_index, pts, tool="pen", color="#001176", width=6.8, alpha=1.0)
"""

import contextlib
import io
import json
import math
import os
import re
import stat
import tempfile
import uuid

import pikepdf

import fountain
import note_images
import sdocx

PAGE_W = 1440.0


def stem(path):
    for ext in (".ink.json", ".sdocx"):
        if path.endswith(ext):
            return path[: -len(ext)]
    return os.path.splitext(path)[0]


def extract(src, out=None, *, archive_limits=None):
    note = sdocx.Note(src, archive_limits=archive_limits)
    base = stem(out or src)
    bg = base + ".bg.pdf"
    npdf = _write_background(note, bg)
    images = note_images.extract(note, images_dir(base + ".ink.json"), PAGE_W)
    pages = []
    for i in range(npdf):
        strokes = []
        for st in note.pages[i].strokes if i < len(note.pages) else []:
            r, g, b, a = st.rgba
            s = {
                "id": _stroke_id(st),
                "tool": "highlighter" if a < 1 else "pen",
                "color": f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}",
                "alpha": round(a, 3),
                "width": round(st.width, 3),
                "pts": [
                    [round(x, 2), round(y, 2), round(p, 3)] for (x, y), p in zip(st.points, st.pressure, strict=False)
                ],
            }
            if a == 1 and st.width > 0:  # Samsung's fountain pen: its own width at every point
                ws = fountain.widths(
                    st.points, st.pressure, st.tilt, st.times, st.width, st.tolerance, st.tool_type == 2
                )
                s["wf"] = [round(w / st.width, 3) for w in ws]
            strokes.append(s)
        paper = paper_color(note.pages[i]) if i < len(note.pages) else None
        placed = images[i] if i < len(images) else []
        pages.append(
            {"strokes": strokes, **({"paper": paper} if paper else {}), **({"images": placed} if placed else {})}
        )
    ink = {"background": os.path.basename(bg), "page_w": PAGE_W, "pages": pages}
    path = base + ".ink.json"
    save(ink, path)
    return path


A4_W = 595.2756  # PDF points: paper pages of a note without a PDF are A4 wide
TEMPLATE_SIZES = (12, 17, 28)  # narrow / medium / wide line height, in density units


def paper_color(pg):
    """The paper color of a page without a PDF ("#rrggbb"), or None for white / PDF pages.
    It is painted under the highlights (by render.py and the editor), not into the background PDF."""
    c = pg.bg_color & 0xFFFFFF
    return None if pg.pdf or c == 0xFFFFFF else f"#{c:06x}"


def _paper(pg, pt, h_pt):
    """PDF content for a paper page: the built-in dot or line template (the color is painted separately).
    Geometry follows Samsung's template drawing: density = page width / 360, row pitch =
    size x 1.35 x density from a top inset of 10 x density, ink #010102 at 20 % over the paper."""
    bg = [(pg.bg_color >> s & 255) / 255 for s in (16, 8, 0)]
    out = []
    t = pg.template
    if 1 <= t <= 3 or 7 <= t <= 9:
        dens = pg.w / 360
        pitch = TEMPLATE_SIZES[(t - 1) % 3] * 1.35 * dens
        sy = pitch / math.ceil(pitch)  # Samsung stretches a ceil(pitch)-high tile to the pitch
        ink = [0.8 * c + 0.2 * v for c, v in zip(bg, (1 / 255, 1 / 255, 2 / 255), strict=False)]
        out.append("{:.4f} {:.4f} {:.4f} RG".format(*tuple(ink)))

        def y(yu):
            return h_pt - yu * pt

        if t >= 7:  # dots: zero-length round-capped segments
            diam = 2 * dens
            out.append("%.3f w 1 J" % (diam * pt))
            hp = math.ceil(pitch) + 1.5 * dens
            row = 10 * dens + diam / 2 * sy
            while row < pg.h:
                x = 0.0
                while x < pg.w + diam:
                    out.append(f"{x * pt:.2f} {y(row):.2f} m {x * pt:.2f} {y(row):.2f} l")
                    x += hp
                out.append("S")
                row += pitch
        else:  # ruled lines
            lw = max(0.5 * dens, 1) * sy
            out.append("%.3f w 0 J" % (lw * pt))
            row = 10 * dens + lw / 2
            while row < pg.h:
                out.append(f"0 {y(row):.2f} m {pg.w * pt:.2f} {y(row):.2f} l S")
                row += pitch
    return ("q " + "\n".join(out) + " Q").encode() if out else b""


def _write_background(note, bg):
    """One PDF page per note page. A PDF-backed page takes its page of the note's PDF (by the
    stored index); a paper page becomes a page of its own size with its color and template.
    Returns the page count."""
    if note.pdf_name:
        pdf = pikepdf.open(io.BytesIO(note.files[note.pdf_name]))
        box = [float(v) for v in pdf.pages[0].mediabox] if len(pdf.pages) else None
    else:
        pdf, box = pikepdf.new(), None
    pt = (box[2] - box[0]) / PAGE_W if box else A4_W / PAGE_W
    used = [pg.pdf[0][1] for pg in note.pages if pg.pdf]
    if used != list(range(len(used))):  # not simply the PDF in order: rebuild page by page (drops bookmarks)
        src, pdf = pdf, pikepdf.new()
        for pg in note.pages:
            if pg.pdf and pg.pdf[0][1] < len(src.pages):
                pdf.pages.append(src.pages[pg.pdf[0][1]])
            else:
                pdf.pages.append(_paper_page(pdf, pg, pt))
    else:
        pos = 0
        for pg in note.pages:
            if pg.pdf and pos < len(pdf.pages):
                pos += 1
            else:
                pdf.pages.insert(pos, _paper_page(pdf, pg, pt))
                pos += 1
    if note.pdf_name and all(pg.pdf for pg in note.pages) and used == list(range(len(used))):
        with open(bg, "wb") as f:  # nothing inserted: keep the PDF byte for byte
            f.write(note.files[note.pdf_name])
    else:
        pdf.save(bg)
    return len(pdf.pages)


def _paper_page(pdf, pg, pt):
    w, h = (pg.w or PAGE_W) * pt, (pg.h or PAGE_W * 1.414) * pt
    return pikepdf.Page(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, w, h],
            Resources=pikepdf.Dictionary(),
            Contents=pdf.make_stream(_paper(pg, pt, h)),
        )
    )


def from_pdf(src, out_base):
    """Start an empty ink layer over any PDF: writes out_base.bg.pdf and out_base.ink.json."""
    bg = out_base + ".bg.pdf"
    with open(src, "rb") as f, open(bg, "wb") as g:
        g.write(f.read())
    n = len(pikepdf.open(bg).pages)
    ink = {"background": os.path.basename(bg), "page_w": PAGE_W, "pages": [{"strokes": []} for _ in range(n)]}
    path = out_base + ".ink.json"
    save(ink, path)
    return path


def _stroke_id(st):
    # the object UUID sits shortly before the stroke record
    d = bytes(st.data[max(0, st.start - 1200) : st.start])
    i = d.rfind(b"\x24\x00")
    while i >= 0:
        cand = d[i + 2 : i + 38]
        if len(cand) == 36 and cand.count(b"-") == 4:
            return cand.decode()
        i = d.rfind(b"\x24\x00", 0, i)
    return str(uuid.uuid4())


def load(path):
    with open(path) as f:
        return json.load(f)


_UMASK = os.umask(0)
os.umask(_UMASK)  # reading the umask means setting it; this runs once, at import


def _mode_for(path):
    """The permissions the ink file has, or the ones a plain open() would give a new file."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        return 0o666 & ~_UMASK


def save(ink, path):
    # A temp file of its own: two saves of one note at once must not rename each other's file away.
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(ink, f, separators=(",", ":"))
        os.chmod(tmp, _mode_for(path))  # mkstemp makes it 0600
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def background_path(ink_path, ink):
    return os.path.join(os.path.dirname(os.path.abspath(ink_path)), ink["background"])


def images_dir(ink_path):
    """The folder of a note's images: fixed by the ink file's own path, never read from the ink, which the
    browser sends back."""
    return stem(os.path.abspath(ink_path)) + ".images"


def image_path(folder, file):
    """The path of one image file, or None for a name extract() would not have written."""
    if not isinstance(file, str) or not re.fullmatch(note_images.IMAGE_NAME, file):
        return None
    return os.path.join(folder, file)


# --- script helpers ---------------------------------------------------------
def find(ink, page=None, tool=None, color=None, bbox=None):
    out = []
    for i, pg in enumerate(ink["pages"]):
        if page is not None and i != page:
            continue
        for s in pg["strokes"]:
            if (tool and s["tool"] != tool) or (color and s["color"] != color.lower()):
                continue
            if bbox:
                x0, y0, x1, y1 = bbox
                if not all(x0 <= x <= x1 and y0 <= y <= y1 for x, y, _ in s["pts"]):
                    continue
            out.append((i, s))
    return out


def _each(ink, ids):
    ids = set(ids)
    for pg in ink["pages"]:
        for s in pg["strokes"]:
            if s["id"] in ids:
                yield pg, s


def delete(ink, ids):
    ids = set(ids)
    for pg in ink["pages"]:
        pg["strokes"] = [s for s in pg["strokes"] if s["id"] not in ids]


def move(ink, ids, dx, dy):
    for _, s in _each(ink, ids):
        s["pts"] = [[x + dx, y + dy, p] for x, y, p in s["pts"]]


def recolor(ink, ids, color, alpha=None):
    for _, s in _each(ink, ids):
        s["color"] = color.lower()
        if alpha is not None:
            s["alpha"] = alpha


def add(ink, page, pts, tool="pen", color="#001176", width=6.8, alpha=1.0):
    s = {
        "id": str(uuid.uuid4()),
        "tool": tool,
        "color": color.lower(),
        "alpha": alpha,
        "width": width,
        "pts": [[x, y, (q[0] if q else 0.5)] for x, y, *q in pts],
    }
    ink["pages"][page]["strokes"].append(s)
    return s["id"]
