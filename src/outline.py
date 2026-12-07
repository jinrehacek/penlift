"""Chapters from the background PDF's bookmarks.

chapters(pdf) -> [{"title", "level", "page", "y", "end"}] in document order.
page/end are 0-based (end exclusive): a chapter runs until the next bookmark at the same
or a higher level. y is the heading's distance from the top of the page as a fraction (or None).
"""

import pikepdf


def _named_dests(pdf):
    dests = {}
    names = pdf.Root.get("/Names")
    if names is not None and "/Dests" in names:
        for k, v in pikepdf.NameTree(names.Dests).items():
            dests[str(k)] = v
    old = pdf.Root.get("/Dests")
    if old is not None:
        for k in old:
            dests[str(k)[1:]] = old[k]
    return dests


def _resolve(dest, dests):
    if isinstance(dest, (pikepdf.String, pikepdf.Name)):
        dest = dests.get(str(dest).lstrip("/"))
    if isinstance(dest, pikepdf.Dictionary):
        dest = dest.get("/D")
    if isinstance(dest, pikepdf.Array) and len(dest):
        return dest
    return None


def chapters(path):
    pdf = pikepdf.open(path)
    dests = _named_dests(pdf)
    index = {p.objgen: i for i, p in enumerate(pdf.pages)}
    out = []
    with pdf.open_outline() as ol:

        def walk(items, level):
            for it in items:
                d = it.destination
                if d is None and it.action is not None and it.action.get("/S") == "/GoTo":
                    d = it.action.get("/D")
                d = _resolve(d, dests)
                page = y = None
                if d is not None:
                    page = index.get(d[0].objgen)
                    if page is not None and len(d) > 3 and str(d[1]) == "/XYZ" and d[3] is not None:
                        box = [float(v) for v in pdf.pages[page].mediabox]
                        try:
                            y = max(0.0, min(1.0, (box[3] - float(d[3])) / (box[3] - box[1])))
                        except (TypeError, ValueError):
                            y = None
                if page is not None:
                    out.append({"title": str(it.title).strip(), "level": level, "page": page, "y": y})
                walk(it.children, level + 1)

        walk(ol.root, 0)
    n = len(pdf.pages)
    for i, c in enumerate(out):
        nxt = next((d["page"] for d in out[i + 1 :] if d["level"] <= c["level"]), n)
        # a chapter that starts mid-page shares that page with the next one
        c["end"] = max(c["page"] + 1, nxt + (1 if nxt < n and _starts_mid_page(out, i, nxt) else 0))
    return out


def _starts_mid_page(out, i, nxt):
    nd = next((d for d in out[i + 1 :] if d["level"] <= out[i]["level"]), None)
    return nd is not None and nd["y"] is not None and nd["y"] > 0.15


_cache = {}


def cached(path):
    import os

    key = (path, os.path.getmtime(path))
    if key not in _cache:
        _cache[key] = chapters(path)
        for i, c in enumerate(_cache[key]):
            c["index"] = i
            c["_all"] = _cache[key]
            c["parent"] = next((d["index"] for d in reversed(_cache[key][:i]) if d["level"] < c["level"]), None)
    return _cache[key]


def chapters_in(c):
    """The chapter itself and every bookmark nested under it."""
    allc = c["_all"]
    out = [c]
    for d in allc[c["index"] + 1 :]:
        if d["level"] <= c["level"]:
            break
        out.append(d)
    return out


def public(chs):
    return [{k: v for k, v in c.items() if k != "_all"} for c in chs]


def path(c):
    out = [c["title"]]
    while c.get("parent") is not None:
        c = c["_all"][c["parent"]]
        out.append(c["title"])
    return " / ".join(reversed(out))


def public_with_paths(chs):
    return [{**c, "path": path(chs[c["index"]])} for c in public(chs)]


def find(chs, query):
    """Chapters matching query, case-insensitive. "A / B" means B nested somewhere under A.
    Each part may be a substring; an exact title match wins over substring matches."""
    parts = [p.strip().lower() for p in query.split("/") if p.strip()]

    def match(c, q):
        return q in c["title"].lower()

    def ancestors(c):
        while c.get("parent") is not None:
            c = c["_all"][c["parent"]]
            yield c

    hits = [c for c in chs if match(c, parts[-1])]
    for q in reversed(parts[:-1]):
        hits = [c for c in hits if any(match(a, q) for a in ancestors(c))]
    exact = [c for c in hits if c["title"].lower() == parts[-1]]
    return exact if len(exact) == 1 else hits


if __name__ == "__main__":
    import sys

    for c in chapters(sys.argv[1]):
        print("  " * c["level"] + "%s  [p%d-%d]" % (c["title"], c["page"] + 1, c["end"]))
