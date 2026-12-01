"""Editable ink layer for a Samsung Notes export.

`extract(note.sdocx)` writes two files next to it:
  note.ink.json  strokes per page (editable by hand, by script, or in the editor)
  note.bg.pdf    the background PDF, untouched

ink.json:
  {"background": "note.bg.pdf", "page_w": 1440,
   "pages": [{"strokes": [{"id", "tool": "pen"|"highlighter", "color": "#rrggbb",
                           "alpha": 0..1, "width": float, "pts": [[x, y, pressure], ...]}]}]}
Coordinates are page units: the page is 1440 wide, y grows downwards.

Script helpers (all take the loaded dict):
  find(ink, page=None, tool=None, color=None, bbox=None) -> [(page_index, stroke)]
  delete(ink, ids) / move(ink, ids, dx, dy) / recolor(ink, ids, "#rrggbb")
  add(ink, page_index, pts, tool="pen", color="#001176", width=6.8, alpha=1.0)
"""
import json
import os
import uuid

import pikepdf

import sdocx

PAGE_W = 1440.0


def stem(path):
    for ext in (".ink.json", ".sdocx"):
        if path.endswith(ext):
            return path[: -len(ext)]
    return os.path.splitext(path)[0]


def extract(src, out=None):
    note = sdocx.Note(src)
    base = stem(out or src)
    bg = base + ".bg.pdf"
    with open(bg, "wb") as f:
        f.write(note.files[note.pdf_name])
    npdf = len(pikepdf.open(bg).pages)
    pages = []
    for i in range(npdf):
        strokes = []
        for st in note.pages[i].strokes if i < len(note.pages) else []:
            r, g, b, a = st.rgba
            strokes.append({
                "id": _stroke_id(st),
                "tool": "highlighter" if a < 1 else "pen",
                "color": "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255)),
                "alpha": round(a, 3),
                "width": round(st.width, 3),
                "pts": [[round(x, 2), round(y, 2), round(p, 3)] for (x, y), p in zip(st.points, st.pressure)],
            })
        pages.append({"strokes": strokes})
    ink = {"background": os.path.basename(bg), "page_w": PAGE_W, "pages": pages}
    path = base + ".ink.json"
    save(ink, path)
    return path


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
    d = bytes(st.data[max(0, st.start - 1200): st.start])
    i = d.rfind(b"\x24\x00")
    while i >= 0:
        cand = d[i + 2: i + 38]
        if len(cand) == 36 and cand.count(b"-") == 4:
            return cand.decode()
        i = d.rfind(b"\x24\x00", 0, i)
    return str(uuid.uuid4())


def load(path):
    with open(path) as f:
        return json.load(f)


def save(ink, path):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(ink, f, separators=(",", ":"))
    os.replace(tmp, path)


def background_path(ink_path, ink):
    return os.path.join(os.path.dirname(os.path.abspath(ink_path)), ink["background"])


# --- script helpers ---------------------------------------------------------
def find(ink, page=None, tool=None, color=None, bbox=None):
    out = []
    for i, pg in enumerate(ink["pages"]):
        if page is not None and i != page:
            continue
        for s in pg["strokes"]:
            if tool and s["tool"] != tool or color and s["color"] != color.lower():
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
    s = {"id": str(uuid.uuid4()), "tool": tool, "color": color.lower(), "alpha": alpha, "width": width,
         "pts": [[x, y, (q[0] if q else 0.5)] for x, y, *q in pts]}
    ink["pages"][page]["strokes"].append(s)
    return s["id"]
