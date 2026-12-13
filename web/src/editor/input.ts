// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $ } from "../common";
import { moveSelection, recordAdd, restorePage, sel, select, snapshot, soleImage, undoStack } from "./edits";
import { areaShare, CORNERS, hitItem, hitTest, imagesOf, lassoIds, ptsAttr, resizedBox } from "./geometry";
import { isLoaded } from "./inkload";
import {
  appendStroke,
  live,
  liveAdd,
  liveClear,
  liveSample,
  liveStart,
  placeImage,
  RAW,
  renderPage,
  renderSelection,
  snapNew,
} from "./render";
import { el, pages, penFactor, S, STREAMLINE, snapMode, status, width } from "./state";
import { color, tool, writeLike } from "./tools";
import type { Drag, EraseDrag, Gesture, Page, TouchPoint, XY } from "./types";
import { pinch, pinchEnd, pinchPreview, pinchStop, zoomLabel } from "./zoom";

// ---------- pointer ----------
export function toPage(pg: Page, e: PointerEvent) {
  const pt = pg.svg.createSVGPoint();
  pt.x = e.clientX;
  pt.y = e.clientY;
  const q = pt.matrixTransform(pg.svg.getScreenCTM()!.inverse());
  return [q.x, q.y];
}
const tolUnits = (pg: Page) => (7 * S.PW) / pg.svg.clientWidth;
/** The corner handle of the selected image under (x, y), or -1. */
function hitHandle(pi: number, x: number, y: number, tol: number) {
  const im = pi === sel.page && soleImage();
  return im ? CORNERS.findIndex(([i, j]) => Math.hypot(x - im.bbox[i], y - im.bbox[j]) <= 2 * tol) : -1;
}
export let drag: Drag | null = null;

// The pen and the mouse draw. Once this device has seen a pen, fingers only scroll and zoom, and a
// touch near a pen in use (down, or hovering) is a resting palm. Without a pen, a finger draws.
// A choice made in Settings ("draw" | "navigate") overrides the detection.
export let penSeen = false,
  fingerPref: string | null = null,
  penLast = -Infinity;
try {
  penSeen = localStorage.getItem("penSeen") === "1";
  fingerPref = localStorage.getItem("fingers");
} catch {}
export const penOnly = () => (fingerPref ? fingerPref === "navigate" : penSeen);
export const PALM_MS = 500;
const penBusy = () => (drag && drag.pen) || performance.now() - penLast < PALM_MS;
function notePenSeen() {
  if (penSeen) return;
  penSeen = true;
  try {
    localStorage.setItem("penSeen", "1");
  } catch {}
  if (!fingerPref) status("pen detected: fingers now scroll and zoom");
}
export function setFingerPref(p: string) {
  fingerPref = p;
  try {
    localStorage.setItem("fingers", p);
  } catch {}
}
// drop a finger's drag that turned out to be a palm or the start of a pinch, undoing what it did
function cancelDrag() {
  const d = drag!;
  drag = null;
  if (d.kind === "draw") {
    liveClear();
    live.cv.classList.remove("hl");
  } else if (d.kind === "erase") {
    const u = undoStack.pop(); // the snapshot the erase took as it started
    if (d.n && u && "data" in u) {
      restorePage(d.pi, u.data);
      renderPage(d.pi);
    }
  } else if (d.kind === "move") renderSelection();
  else if (d.kind === "resize") {
    d.im.bbox = d.b0;
    renderPage(d.pi);
  } else if (d.kind === "box" || d.kind === "lasso") d.shape.remove();
  return d;
}
// the eraser end (button 5), or a barrel button held as the pen lands (buttons 2), erases whatever the tool
const penErases = (e: PointerEvent) => e.pointerType === "pen" && (e.button === 5 || e.buttons & 32 || e.buttons & 2);

export function onDown(pi: number, e: PointerEvent) {
  stopFling();
  if (e.pointerType === "pen") {
    penLast = performance.now();
    abortTouch();
    notePenSeen();
    if (drag && drag.touch) cancelDrag(); // a palm got there first
  }
  if (e.pointerType === "touch") {
    if (penBusy()) return;
    if (drag && drag.touch) {
      // a second finger: the first one began a pinch, not an edit
      const d = cancelDrag();
      touchDown(d.pi, d.id!, d.cx!, d.cy!);
    }
    if (gesture || touchNavigates(pi, e)) return touchDown(pi, e.pointerId, e.clientX, e.clientY);
  }
  if (drag) return; // one stroke at a time: a second pointer must not take it over
  if (!isLoaded(pi)) {
    // its strokes haven't arrived: an edit now would be lost when they do
    status("this page's ink is still loading");
    return;
  }
  const erase = penErases(e);
  if (e.button !== 0 && !erase) return;
  const pg = pages[pi],
    [x, y] = toPage(pg, e);
  pg.svg.setPointerCapture(e.pointerId);
  if (erase || tool === "eraser") {
    snapshot(pi);
    drag = { kind: "erase", pi, n: 0 };
    eraseAt(pi, x, y);
  } else if ((tool === "select" || tool === "lasso") && hitHandle(pi, x, y, tolUnits(pg)) >= 0) {
    const im = soleImage()!;
    drag = { kind: "resize", pi, im, corner: hitHandle(pi, x, y, tolUnits(pg)), b0: im.bbox.slice() };
  } else if (tool === "select") {
    const hit = hitItem(pi, x, y, tolUnits(pg));
    if (hit) {
      if (e.shiftKey && sel.page === pi && sel.ids.has(hit.id)) {
        sel.ids.delete(hit.id);
        renderSelection();
        return;
      }
      if (!(sel.page === pi && sel.ids.has(hit.id))) select(pi, [hit.id], e.shiftKey);
      drag = { kind: "move", pi, x, y, dx: 0, dy: 0 };
    } else {
      if (!e.shiftKey) select(pi, []);
      drag = {
        kind: "box",
        pi,
        x,
        y,
        shape: el(
          "rect",
          {
            style: "fill:var(--sel);stroke:var(--accent)",
            "fill-opacity": 0.25,
            "vector-effect": "non-scaling-stroke",
          },
          pg.gUi,
        ),
      };
    }
  } else if (tool === "lasso") {
    // in dense writing nearly every press lands on ink, so only the selection itself is grabbed
    const hit = hitItem(pi, x, y, tolUnits(pg));
    if (hit && sel.page === pi && sel.ids.has(hit.id) && !e.shiftKey) drag = { kind: "move", pi, x, y, dx: 0, dy: 0 };
    else
      drag = {
        kind: "lasso",
        pi,
        x,
        y,
        cx0: e.clientX,
        cy0: e.clientY,
        far: false,
        add: e.shiftKey,
        pts: [[x, y]],
        shape: el(
          "path",
          {
            style: "fill:var(--sel);stroke:var(--accent)",
            "fill-opacity": 0.15,
            "stroke-width": 1.5,
            "stroke-dasharray": "6 4",
            "stroke-linejoin": "round",
            "vector-effect": "non-scaling-stroke",
          },
          pg.gUi,
        ),
      };
  } else {
    const p = e.pointerType === "mouse" ? 0.5 : e.pressure || 0.5;
    const s = {
      id: crypto.randomUUID(),
      tool,
      color,
      alpha: tool === "highlighter" ? 0.57 : 1,
      width: width[tool],
      pts: [[x, y, p]],
      // Write like Concepts: the stroke keeps its width per point, filled in at pen-up
      ...(tool === "pen" && writeLike() === "concepts" ? { wf: [] as number[] } : {}),
    };
    drag = { kind: "draw", pi, s, live: liveStart(pg, s, e) };
    liveAdd(drag);
  }
  if (drag)
    Object.assign(drag, {
      id: e.pointerId,
      pen: e.pointerType === "pen",
      touch: e.pointerType === "touch",
      cx: e.clientX,
      cy: e.clientY,
    });
}
export function onMove(pi: number, e: PointerEvent) {
  if (e.pointerType === "pen") penLast = performance.now(); // hovering counts: the hand is on the screen
  if (touches.has(e.pointerId)) return touchMove(e);
  if (!drag && e.pointerType !== "touch" && (tool === "select" || tool === "lasso")) {
    // hovering a resize handle
    const pg = pages[pi],
      [x, y] = toPage(pg, e),
      h = hitHandle(pi, x, y, tolUnits(pg));
    pg.svg.style.cursor = h < 0 ? "" : h % 2 ? "nesw-resize" : "nwse-resize";
  }
  if (!drag || drag.pi !== pi || drag.id !== e.pointerId) return;
  drag.cx = e.clientX;
  drag.cy = e.clientY;
  const pg = pages[pi],
    [x, y] = toPage(pg, e);
  if (drag.kind === "move") {
    drag.dx = x - drag.x;
    drag.dy = y - drag.y;
    renderSelection(drag.dx, drag.dy);
  } else if (drag.kind === "resize") {
    drag.im.bbox = resizedBox(drag.b0, drag.corner, x, y, e.shiftKey);
    placeImage(pg, drag.im);
    renderSelection();
  } else if (drag.kind === "box") {
    const r = drag.shape;
    r.setAttribute("x", String(Math.min(x, drag.x)));
    r.setAttribute("y", String(Math.min(y, drag.y)));
    r.setAttribute("width", String(Math.abs(x - drag.x)));
    r.setAttribute("height", String(Math.abs(y - drag.y)));
    drag.x2 = x;
    drag.y2 = y;
  } else if (drag.kind === "lasso") {
    if (Math.hypot(e.clientX - drag.cx0, e.clientY - drag.cy0) > 6) drag.far = true;
    const l = drag.pts[drag.pts.length - 1];
    if (Math.hypot(x - l[0], y - l[1]) < tolUnits(pg) / 4) return;
    drag.pts.push([x, y]);
    drag.shape.setAttribute("d", "M" + ptsAttr(drag.pts).replaceAll(" ", "L") + "Z");
  } else if (drag.kind === "erase") {
    eraseAt(pi, x, y);
  } else if (drag.kind === "draw") {
    if (RAW && e.type === "pointermove") return; // pointerrawupdate already delivered these points
    const evs = e.getCoalescedEvents ? e.getCoalescedEvents() : [e];
    const m = drag.live.inv;
    for (const ev of evs.length ? evs : [e]) {
      const cx = m.a * ev.clientX + m.c * ev.clientY + m.e,
        cy = m.b * ev.clientX + m.d * ev.clientY + m.f;
      const p = ev.pointerType === "mouse" ? 0.5 : ev.pressure || 0.5;
      const s = drag.s;
      if (tool === "highlighter" && e.shiftKey) s.pts = [s.pts[0], [cx, cy, p]];
      else if (s.wf) {
        // write like Concepts: smoothed points, the raw one kept for the stroke's end
        const [lx, ly] = s.pts[s.pts.length - 1];
        drag.raw = [cx, cy];
        s.pts.push([lx + (cx - lx) * STREAMLINE, ly + (cy - ly) * STREAMLINE, p]);
      } else s.pts.push([cx, cy, p]);
      liveSample(drag.live, ev);
    }
    liveAdd(drag);
  }
}
export function onUp(pi: number, e: PointerEvent) {
  if (e.pointerType === "pen") penLast = performance.now();
  if (touches.has(e.pointerId)) return touchUp(e);
  if (!drag || drag.pi !== pi || drag.id !== e.pointerId) return;
  const d = drag;
  drag = null;
  if (d.kind === "move") {
    renderSelection();
    moveSelection(d.dx, d.dy);
  } else if (d.kind === "resize") {
    const b = d.im.bbox;
    if (b.every((v, k) => v === d.b0[k])) return;
    d.im.bbox = d.b0; // the undo step holds the size before the drag
    snapshot(pi);
    d.im.bbox = b;
    renderPage(pi);
  } else if (d.kind === "box") {
    d.shape.remove();
    if (d.x2 !== undefined) {
      const [x0, x1] = [Math.min(d.x, d.x2), Math.max(d.x, d.x2)],
        [y0, y1] = [Math.min(d.y, d.y2!), Math.max(d.y, d.y2!)];
      const inBox = (x: number, y: number) => x >= x0 && x <= x1 && y >= y0 && y <= y1;
      const ids = S.INK.pages[pi].strokes
        .filter((s) => s.pts.some(([x, y]) => inBox(x, y)))
        .map((s) => s.id)
        .concat(
          imagesOf(pi)
            .filter((im) => areaShare(im.bbox, inBox) >= 0.5)
            .map((im) => im.id),
        );
      select(pi, ids, true);
    }
  } else if (d.kind === "lasso") {
    d.shape.remove();
    if (d.far && d.pts.length > 2) return select(pi, lassoIds(pi, d.pts), d.add);
    // a tap: pick the stroke under it, like the select tool
    const hit = hitItem(pi, d.x, d.y, tolUnits(pages[pi]));
    if (hit && d.add && sel.page === pi && sel.ids.has(hit.id)) {
      sel.ids.delete(hit.id);
      renderSelection();
    } else select(pi, hit ? [hit.id] : [], d.add);
  } else if (d.kind === "erase") {
    if (!d.n) undoStack.pop();
  } else if (d.kind === "draw") {
    if (d.s.wf) {
      const end = d.s.pts[d.s.pts.length - 1];
      if (d.raw) [end[0], end[1]] = d.raw; // end where the pen lifted, as concepts-viewer does
      d.s.wf = d.s.pts.map((q) => Math.round(1000 * penFactor(q[2], true)) / 1000);
    }
    if (d.s.tool === "highlighter") snapshot(pi);
    else recordAdd(pi, d.s);
    S.INK.pages[pi].strokes.push(d.s);
    appendStroke(pi, d.s); // just this stroke, not the whole page
    requestAnimationFrame(() => {
      liveClear();
      live.cv.classList.remove("hl");
    });
    if (d.s.tool === "highlighter" && snapMode()) snapNew(pi, d.s);
  }
}
function eraseAt(pi: number, x: number, y: number) {
  const hit = hitTest(pi, x, y, tolUnits(pages[pi]));
  if (!hit) return;
  S.INK.pages[pi].strokes = S.INK.pages[pi].strokes.filter((s) => s !== hit);
  (drag as EraseDrag).n++;
  for (const e of pages[pi].div.querySelectorAll(`[data-id="${hit.id}"]`)) e.remove();
}

// ---------- touch: one finger scrolls with momentum, two pinch-zoom, a tap selects ----------
const touches = new Map<number, TouchPoint>(); // navigating fingers: pointerId -> { x, y, pi } in client px
let gesture: Gesture | null = null,
  fling = 0,
  scrollRest = { x: 0, y: 0 };
function touchNavigates(pi: number, e: PointerEvent) {
  if (tool !== "select" && tool !== "lasso") return penOnly();
  const [x, y] = toPage(pages[pi], e),
    hit = hitItem(pi, x, y, tolUnits(pages[pi]));
  if (hitHandle(pi, x, y, tolUnits(pages[pi])) >= 0) return false; // a finger on a corner handle resizes
  if (hit && sel.page === pi && sel.ids.has(hit.id)) return false; // a finger on the selection drags it
  return tool === "select" || penOnly(); // elsewhere a finger lassoes only when it may draw
}
function scrollByExact(dx: number, dy: number) {
  // whole pixels, carrying the fractions so slow drags don't stall
  scrollRest.x += dx;
  scrollRest.y += dy;
  const x = Math.trunc(scrollRest.x),
    y = Math.trunc(scrollRest.y);
  scrollRest.x -= x;
  scrollRest.y -= y;
  if (x || y) scrollBy(x, y);
}
const midpoint = (a: XY, b?: XY) => (b ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } : { x: a.x, y: a.y });
function touchDown(pi: number, id: number, x: number, y: number) {
  pages[pi].svg.setPointerCapture(id);
  touches.set(id, { x, y, pi });
  if (!gesture) gesture = { sx: scrollX, sy: scrollY, t0: performance.now(), x, y, moved: false };
  touchRestart();
}
function touchRestart() {
  // the fingers changed: carry on from where they are now
  const [a, b] = touches.values(),
    m = midpoint(a, b),
    g = gesture!;
  if (b) {
    g.moved = true;
    if (!pinch) pinchPreview(1, m.x, m.y);
    g.pinch = { d0: Math.hypot(a.x - b.x, a.y - b.y) || 1, k0: pinch!.k };
  } else g.pinch = null;
  g.last = m;
  g.samples = [{ t: performance.now(), ...m }];
}
function touchMove(e: PointerEvent) {
  const g = gesture!,
    t = touches.get(e.pointerId)!;
  t.x = e.clientX;
  t.y = e.clientY;
  const [a, b] = touches.values(),
    m = midpoint(a, b);
  if (g.pinch) return pinchPreview((g.pinch.k0 * Math.hypot(a.x - b.x, a.y - b.y)) / g.pinch.d0, m.x, m.y, m.x, m.y);
  if (!g.moved && Math.hypot(m.x - g.x, m.y - g.y) < 8) return; // a tap may wobble a little
  g.moved = true;
  scrollByExact(g.last!.x - m.x, g.last!.y - m.y);
  g.last = m;
  const now = performance.now();
  g.samples!.push({ t: now, ...m });
  while (g.samples!.length > 2 && now - g.samples![0].t > 100) g.samples!.shift();
}
function touchUp(e: PointerEvent) {
  const g = gesture!,
    t = touches.get(e.pointerId);
  touches.delete(e.pointerId);
  if (g.pinch && touches.size < 2) pinchEnd();
  if (touches.size) return touchRestart();
  gesture = null;
  if (e.type === "pointercancel") return;
  const now = performance.now();
  if (!g.moved) {
    if (now - g.t0 < 400) touchTap(t!.pi, e);
    return;
  }
  const s = g.samples!,
    f = s[0],
    l = s[s.length - 1];
  if (now - l.t < 50 && l.t > f.t) startFling((l.x - f.x) / (l.t - f.t), (l.y - f.y) / (l.t - f.t));
}
function touchTap(pi: number, e: PointerEvent) {
  if (tool !== "select" && tool !== "lasso") return;
  const pg = pages[pi],
    [x, y] = toPage(pg, e),
    hit = hitItem(pi, x, y, 2 * tolUnits(pg)); // fingers are blunt
  select(pi, hit ? [hit.id] : []);
}
function abortTouch() {
  // the pen landed: the touch so far was a palm, so undo its scrolling and zooming
  if (!gesture) return;
  const g = gesture;
  gesture = null;
  touches.clear();
  if (pinch) {
    pinchStop();
    $("#zlabel").textContent = zoomLabel();
  }
  scrollTo(g.sx, g.sy);
}
function startFling(vx: number, vy: number) {
  // px per ms, slowing down like a native scroll
  let prev = performance.now();
  const step = (now: number) => {
    const dt = Math.min(32, now - prev);
    prev = now;
    scrollByExact(-vx * dt, -vy * dt);
    // biome-ignore lint/style/useExponentiationOperator: moved verbatim from editor.html
    const f = Math.pow(0.995, dt);
    vx *= f;
    vy *= f;
    fling = Math.hypot(vx, vy) > 0.03 ? requestAnimationFrame(step) : 0;
  };
  fling = requestAnimationFrame(step);
}
export function stopFling() {
  cancelAnimationFrame(fling);
  fling = 0;
}
