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
        for k in old.keys():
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
        nxt = next((d["page"] for d in out[i + 1:] if d["level"] <= c["level"]), n)
        # a chapter that starts mid-page shares that page with the next one
        c["end"] = max(c["page"] + 1, nxt + (1 if nxt < n and _starts_mid_page(out, i, nxt) else 0))
    return out


def _starts_mid_page(out, i, nxt):
    nd = next((d for d in out[i + 1:] if d["level"] <= out[i]["level"]), None)
    return nd is not None and nd["y"] is not None and nd["y"] > 0.15


def find(chs, query):
    """Chapters whose title contains query (case-insensitive); an exact match wins."""
    q = query.lower().strip()
    exact = [c for c in chs if c["title"].lower() == q]
    return exact or [c for c in chs if q in c["title"].lower()]


if __name__ == "__main__":
    import sys
    for c in chapters(sys.argv[1]):
        print("  " * c["level"] + "%s  [p%d-%d]" % (c["title"], c["page"] + 1, c["end"]))
