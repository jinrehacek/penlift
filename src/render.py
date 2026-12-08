"""Render ink over its background PDF: python3 render.py note.sdocx|note.ink.json out.pdf

Pen ink goes on top of the page. Highlighters go *under* the text, with flat ends whose
corners are slightly rounded (a band of the stroke's width, Minkowski-summed with a small disk).
"""

import io
import itertools
import math
import os
import sys

import cairo
import pikepdf

import fountain
import ink as inkmod

PAGE_W = 1440.0
PEN_GAIN = 0.45  # fitted against the Samsung PDF export (pages 57, 58, 63)
PRESSURE_MIX = 0.5  # 0 = constant width, 1 = width proportional to pressure
HL_CORNER = 0.18  # corner radius as a fraction of highlighter width (0 = sharp, 0.5 = round caps)
HL_EXTEND = 0.25  # how far past each end point the band reaches, as a fraction of width
HL_TURN_EXTEND = 0.4  # reach of the flatter marker edge at a reversal


def _clean(pts, min_d):
    out = [pts[0]]
    for p in pts[1:]:
        if math.dist(p, out[-1]) >= min_d:
            out.append(p)
    if len(out) == 1:
        out.append((pts[0][0] + min_d, pts[0][1]))
    return out


def curve(cr, pts):
    """Path through pts as Catmull-Rom cubic Béziers (pts already in device units)."""
    cr.move_to(*pts[0])
    if len(pts) < 3:
        for p in pts[1:]:
            cr.line_to(*p)
        return
    n = len(pts)
    for i in range(n - 1):
        p0, p1, p2, p3 = pts[max(i - 1, 0)], pts[i], pts[i + 1], pts[min(i + 2, n - 1)]
        cr.curve_to(
            p1[0] + (p2[0] - p0[0]) / 6,
            p1[1] + (p2[1] - p0[1]) / 6,
            p2[0] - (p3[0] - p1[0]) / 6,
            p2[1] - (p3[1] - p1[1]) / 6,
            p2[0],
            p2[1],
        )


def draw_highlighter(cr, pts, width):
    """Draw a band with rounded corners at each end and sharp reversal."""
    r = width * HL_CORNER
    pts = _clean(pts, width * 0.15)
    cuts = [0]
    for i, ((ax, ay), (bx, by), (cx, cy)) in enumerate(zip(pts, pts[1:], pts[2:], strict=False), 1):
        ux, uy, vx, vy = bx - ax, by - ay, cx - bx, cy - by
        if ux * vx + uy * vy < -0.75 * math.hypot(ux, uy) * math.hypot(vx, vy):
            cuts.append(i)
    cuts.append(len(pts) - 1)

    ends = []
    for first, last in itertools.pairwise(cuts):
        run = pts[first : last + 1]
        for end, nxt, turn in ((0, 1, first > 0), (-1, -2, last < len(pts) - 1)):
            (x, y), (u, v) = run[end], run[nxt]
            length = math.hypot(x - u, y - v) or 1
            dx, dy = (x - u) / length, (y - v) / length
            ext = width * (HL_TURN_EXTEND if turn else HL_EXTEND) - r
            run[end] = (x + dx * ext, y + dy * ext)
            ends.append((run[end], (-dy, dx)))
        curve(cr, run)
    cr.set_line_cap(cairo.LINE_CAP_BUTT)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_width(width)
    cr.stroke()
    # end cap: a short line along the end edge, round-capped, adds r beyond the end with rounded corners
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(2 * r)
    h = width / 2 - r
    for (x, y), (nx, ny) in ends:
        cr.move_to(x + nx * h, y + ny * h)
        cr.line_to(x - nx * h, y - ny * h)
        cr.stroke()


def rgb(st):
    c = st["color"].lstrip("#")
    return tuple(int(c[i : i + 2], 16) / 255 for i in (0, 2, 4))


def pen_widths(st):
    """Line width at each point, page units: Samsung's fountain widths when the stroke has
    them ("wf"), otherwise the pressure fit for strokes drawn here."""
    if st.get("wf") and len(st["wf"]) == len(st["pts"]):
        return [st["width"] * f for f in st["wf"]]
    return [st["width"] * PEN_GAIN * (1 - PRESSURE_MIX + PRESSURE_MIX * p) for _, _, p in st["pts"]]


def draw_pen(cr, st, s):
    ws = pen_widths(st)
    cr.set_source_rgba(*rgb(st), st["alpha"])
    if st.get("wf") and len(st["wf"]) == len(st["pts"]):
        left, right, caps = fountain.outline(st["pts"], ws)
        cr.save()
        cr.scale(s, s)
        if len(left) > 1:
            cr.move_to(*left[0])
            for edge in (left, right[::-1]):
                _outline_edge(cr, edge)
            cr.close_path()
        for x, y, r in caps:
            # Match the winding of the sides so a cap fills any gap at a sharp turn.
            cr.new_sub_path()
            cr.arc_negative(x, y, r, 0, -math.tau)
            cr.close_path()
        cr.fill()
        cr.restore()
        return

    pts = [(x * s, y * s) for x, y, _ in st["pts"]]
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    n = len(pts)
    for j in range(max(1, n - 1)):
        k = min(j + 1, n - 1)
        cr.set_line_width((ws[j] + ws[k]) / 2 * s)
        p0, p1, p2, p3 = pts[max(j - 1, 0)], pts[j], pts[k], pts[min(j + 2, n - 1)]
        cr.move_to(*p1)  # one Catmull-Rom segment per pressure step
        cr.curve_to(
            p1[0] + (p2[0] - p0[0]) / 6,
            p1[1] + (p2[1] - p0[1]) / 6,
            p2[0] - (p3[0] - p1[0]) / 6,
            p2[1] - (p3[1] - p1[1]) / 6,
            p2[0],
            p2[1],
        )
        cr.stroke()


def _outline_edge(cr, edge):
    """Follow quadratic curves through the edge midpoints, as in the editor."""
    px, py = edge[0]
    cr.line_to(px, py)
    for (x, y), (nx, ny) in itertools.pairwise(edge[1:]):
        ex, ey = (x + nx) / 2, (y + ny) / 2
        cr.curve_to((px + 2 * x) / 3, (py + 2 * y) / 3, (ex + 2 * x) / 3, (ey + 2 * y) / 3, ex, ey)
        px, py = ex, ey
    cr.line_to(*edge[-1])


def layer(w, h, draw):
    buf = io.BytesIO()
    surf = cairo.PDFSurface(buf, w, h)
    draw(cairo.Context(surf))
    surf.finish()
    return pikepdf.open(io.BytesIO(buf.getvalue()))  # caller keeps the Pdf alive


def draw_images(cr, placed, folder, s):
    """Placed images, stretched to their boxes. Entries come from the browser: bad names and boxes are skipped."""
    for im in placed:
        if not isinstance(im, dict):
            continue
        path, box = inkmod.image_path(folder, im.get("file")), im.get("bbox")
        if path is None or not os.path.isfile(path):
            continue
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box)):
            continue
        x0, y0, x1, y1 = box
        if not (math.isfinite(x0 + y0 + x1 + y1) and x1 > x0 and y1 > y0):
            continue
        img = cairo.ImageSurface.create_from_png(path)
        cr.save()
        cr.translate(x0 * s, y0 * s)
        cr.scale((x1 - x0) * s / img.get_width(), (y1 - y0) * s / img.get_height())
        cr.set_source_surface(img, 0, 0)
        cr.paint()
        cr.restore()


def main(src, out, pages=None, chapter=None, marker_hides_paper=True, *, background=None, images=None):
    """Render the whole document, or only `pages` (0-based, sorted) with `chapter`'s sub-bookmarks.
    marker_hides_paper: on paper pages, highlights cover the dot/line template (False: Samsung's
    look, where the template shows through the marker). images: the note's image folder."""
    path = inkmod.extract(src) if src.endswith(".sdocx") else src
    ink = inkmod.load(path)
    pdf = pikepdf.open(background or inkmod.background_path(path, ink))
    folder = images or inkmod.images_dir(path)
    page_w = ink["page_w"]
    keep = set(pages) if pages is not None else None
    for i, page in enumerate(ink["pages"]):
        paper = page.get("paper")
        placed = page.get("images") or []
        if i >= len(pdf.pages) or not (page["strokes"] or paper or placed) or (keep is not None and i not in keep):
            continue
        box = [float(v) for v in pdf.pages[i].mediabox]
        w, h = box[2] - box[0], box[3] - box[1]
        s = w / page_w
        hls = [st for st in page["strokes"] if st["tool"] == "highlighter"]
        pens = [st for st in page["strokes"] if st["tool"] != "highlighter"]

        def highlights(cr):
            # one opaque group per color+alpha, then apply the alpha once: overlaps don't darken
            groups = {}
            for st in hls:
                groups.setdefault((st["color"], st["alpha"]), []).append(st)
            for (_, a), strokes in groups.items():
                cr.push_group()
                cr.set_source_rgb(*rgb(strokes[0]))
                for st in strokes:
                    draw_highlighter(cr, [(x * s, y * s) for x, y, _ in st["pts"]], st["width"] * s)
                cr.pop_group_to_source()
                if paper:  # Samsung blends highlights with Darken: the paper never gets lighter
                    cr.set_operator(cairo.OPERATOR_DARKEN)
                cr.paint_with_alpha(a)
                cr.set_operator(cairo.OPERATOR_OVER)

        def under(cr):
            if paper:  # paper color first, under the page's dots or lines
                cr.set_source_rgb(*rgb({"color": paper}))
                cr.paint()
            if not (paper and marker_hides_paper):
                highlights(cr)

        def patch(cr):
            # Paper pages: the dot/line template sits in the background, above an underlay. Samsung
            # lets the dots show through the marker; instead, repaint paper + highlights on top of
            # the background, cut to the highlight shapes, so the marker hides the dots.
            cr.push_group()
            cr.set_source_rgb(*rgb({"color": paper}))
            cr.paint()
            highlights(cr)
            colored = cr.pop_group()
            cr.push_group()
            cr.set_source_rgb(0, 0, 0)
            for st in hls:
                draw_highlighter(cr, [(x * s, y * s) for x, y, _ in st["pts"]], st["width"] * s)
            shape = cr.pop_group()
            cr.set_source(colored)
            cr.mask(shape)

        def over(cr):
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            for st in pens:
                draw_pen(cr, st, s)

        if hls or paper:
            lay = layer(w, h, under)
            pdf.pages[i].add_underlay(lay.pages[0], rect=None)
        if hls and paper and marker_hides_paper:
            lay = layer(w, h, patch)
            pdf.pages[i].add_overlay(lay.pages[0], rect=None)
        if placed:  # above the page and its highlights, under the pen ink
            lay = layer(w, h, lambda cr: draw_images(cr, placed, folder, s))
            pdf.pages[i].add_overlay(lay.pages[0], rect=None)
        if pens:
            lay = layer(w, h, over)
            pdf.pages[i].add_overlay(lay.pages[0], rect=None)
    if pages is None:
        pdf.save(out)
    else:
        subset(pdf, pages, chapter).save(out)


def subset(pdf, pages, chapter):
    """A new PDF with only `pages`; bookmarks rebuilt from the chapter's own sub-tree."""
    import outline

    new = pikepdf.new()
    for i in pages:
        new.pages.append(pdf.pages[i])
    for pg in new.pages:  # internal links point at pages that may be gone; keep web links
        annots = pg.obj.get("/Annots")
        if annots is not None:
            kept = [
                a
                for a in annots
                if not (a.get("/Dest") is not None or (a.get("/A") is not None and a.A.get("/S") == "/GoTo"))
            ]
            pg.obj.Annots = pikepdf.Array(kept)
    if chapter is not None:
        pos = {p: k for k, p in enumerate(pages)}
        stack = []
        with new.open_outline() as ol:
            for c in outline.chapters_in(chapter):
                if c["page"] not in pos:
                    continue
                item = pikepdf.OutlineItem(c["title"], pos[c["page"]])
                while stack and stack[-1][0] >= c["level"]:
                    stack.pop()
                (stack[-1][1].children if stack else ol.root).append(item)
                stack.append((c["level"], item))
    return new


if __name__ == "__main__":
    main(*sys.argv[1:3])
