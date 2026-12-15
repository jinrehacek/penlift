// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $ } from "../common";
import { shotK, shotQueueAdd, shotStep } from "./inkshot";
import { stopFling } from "./input";
import { fitKey } from "./keys";
import { OCC, placePop, SIDES } from "./panels";
import { requestBackground } from "./pdf";
import { colOf, cols, gap, pageWidthFor, rowBox, rowPages, rowWidth } from "./spread";
import { pages, S, status } from "./state";
import type { Anchor, FitMode, Page, Pinch, Textbox } from "./types";

export let zoom = 900;
const clampZoom = (z: number) => Math.max(300, Math.min(4000, z));
// page backgrounds: the lowest step that is at least as sharp as the screen needs, so a zoom redraws a page only
// when it crosses a step. A sharper canvas is drawn off-screen and swapped in, so nothing flickers; never downgraded.
const DPIS = [144, 216, 300, 432, 600, 864];
export function sharpen(pg: Page) {
  const need = (zoom * (window.devicePixelRatio || 1)) / (pg.wpt / 72);
  requestBackground(pg, DPIS.find((d) => d >= need) || DPIS[DPIS.length - 1]);
}
// the page under (cx, cy) and the fractional position of that point on it. Pages side by side share a row: the
// nearest row wins, then the nearer page in it, the left one on a tie.
export function anchorAt(cx: number, cy: number): Anchor {
  let best = pages[0],
    bd = Infinity,
    bx = Infinity;
  for (const pg of pages) {
    const r = pg.div.getBoundingClientRect();
    const d = cy < r.top ? r.top - cy : cy > r.bottom ? cy - r.bottom : 0;
    if (!bd && d) break; // past the row under the point
    const dx = cx < r.left ? r.left - cx : cx > r.right ? cx - r.right : 0;
    if (d < bd || (d === bd && dx < bx)) {
      bd = d;
      bx = dx;
      best = pg;
      if (!d && !dx) break;
    }
  }
  const r = best.div.getBoundingClientRect();
  return { pg: best, fx: (cx - r.left) / r.width, fy: (cy - r.top) / r.height, cx, cy };
}
// zoom presets: fit width, fit page, and fixed steps (100% = 900 px wide)
const STEPS = [25, 33, 50, 67, 75, 90, 100, 110, 125, 150, 175, 200, 250, 300, 400].map((p) => p * 9);
export let zoomMode: FitMode | null = null; // "width" | "page" | null: fit modes follow window resizes
// fit width: the page runs edge to edge between the side panels, or under them when they float (see body.fitw)
export const freeWidth = () => document.documentElement.clientWidth - SIDES.left - SIDES.right;
const fitWidth = () => clampZoom(pageWidthFor(freeWidth()));
// fit text (experimental): the text column, not the paper, fills the width; margins scroll out of view
let TEXTBOX: Textbox | null = null,
  textboxReq: Promise<Textbox | null> | null = null;
export function loadTextbox() {
  // the text column comes from the server's text positions; fetched once
  textboxReq =
    textboxReq ||
    fetch("textbox")
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      })
      .then((t: Textbox) => (TEXTBOX = t))
      .catch(() => {
        textboxReq = null;
        return null;
      });
  return textboxReq;
}
// Two pages side by side: from the left page's text to the right page's, over the margins and the gap between them.
const fitText = () => {
  if (!TEXTBOX) return fitWidth();
  const two = cols() > 1,
    span = two ? 1 - TEXTBOX.x0 + TEXTBOX.x1 : TEXTBOX.x1 - TEXTBOX.x0;
  return clampZoom((freeWidth() * 0.97 - (two ? gap() : 0)) / Math.max(0.2, span));
};
/** Where pages are laid out at a fixed zoom: the window minus #pages' side padding, which keeps clear of
 * the side panels and, when it sits beside the page, the chapters list. */
function pageBox() {
  const cs = getComputedStyle($("#pages")),
    left = parseFloat(cs.paddingLeft) || 0;
  return { left, width: document.documentElement.clientWidth - left - (parseFloat(cs.paddingRight) || 0) };
}
function fitPage() {
  const a = pages.length ? anchorAt(innerWidth / 2, innerHeight / 2).pg : null;
  // side by side, the taller page of the pair sets the height
  const ratio = a
    ? Math.min(
        ...rowPages(a.i, pages.length)
          .map((i) => S.META.sizes[i])
          .map(([x0, y0, x1, y1]) => (x1 - x0) / (y1 - y0)),
      )
    : 612 / 792;
  // the page fills the height between the panels, unless it would then be wider than the room beside them
  return clampZoom(Math.min((innerHeight - OCC.top - OCC.bottom - 4) * ratio, pageWidthFor(pageBox().width)));
}
/** Fits as `kind` says, or sets a fixed zoom. `hold`: a refit after the window or the panels changed, which keeps
 * that point where it is instead of moving fit page to a page's top. */
export async function zoomTo(kind: FitMode | number, hold: Anchor | null = null) {
  if (kind === "text" && !TEXTBOX) {
    status("finding the text column…", true);
    if (!(await loadTextbox())) {
      status("fit text unavailable: restart penlift to update the server");
      return;
    }
    status("fit text");
  }
  zoomMode = (["width", "page", "text"] as unknown[]).includes(kind) ? (kind as FitMode) : null;
  document.body.classList.toggle("fitw", zoomMode === "width" || zoomMode === "text");
  document.body.classList.toggle("fitp", zoomMode === "page");
  if (kind === "width") setZoom(fitWidth(), innerWidth / 2, 80, hold);
  else if (kind === "text") {
    setZoom(fitText(), innerWidth / 2, 80, hold);
    const pg = anchorAt(innerWidth / 2, innerHeight / 2).pg,
      r = pg.div.getBoundingClientRect(),
      row = rowBox(pg.i, r);
    // the middle of the text: of the page, or from the left page's text to the right page's
    const mid = row.left + ((TEXTBOX!.x0 + TEXTBOX!.x1) * r.width + row.width - r.width) / 2;
    scrollBy(mid - SIDES.left - freeWidth() / 2, 0);
  } else if (kind === "page" && hold) setZoom(fitPage(), 0, 0, hold);
  else if (kind === "page") {
    const a = anchorAt(innerWidth / 2, innerHeight / 2);
    setZoom(fitPage());
    const r = a.pg.div.getBoundingClientRect(),
      row = rowBox(a.pg.i, r),
      box = pageBox();
    scrollBy(row.left + row.width / 2 - (box.left + box.width / 2), r.top - OCC.top - 2);
  } else setZoom(kind, innerWidth / 2, innerHeight / 2, hold);
}
export function zoomStep(dir: number) {
  const levels = [...new Set([...STEPS, fitWidth(), fitPage()].map(Math.round))].sort((a, b) => a - b);
  const next = dir > 0 ? levels.find((l) => l > zoom * 1.02) : levels.reverse().find((l) => l < zoom / 1.02);
  if (!next) return;
  const mode = Math.abs(next - fitWidth()) < 2 ? "width" : Math.abs(next - fitPage()) < 2 ? "page" : null;
  if (mode) zoomTo(mode);
  else {
    zoomMode = null;
    document.body.classList.remove("fitw", "fitp");
    setZoom(next);
  }
}
// a pinch that ends close to a preset lands exactly on it
function snapZoom(z: number): [number, FitMode | null] {
  for (const [c, mode] of [
    [fitWidth(), "width"],
    [fitPage(), "page"],
    [900, null],
  ] as [number, FitMode | null][])
    if (Math.abs(z / c - 1) < 0.06) return [c, mode];
  return [z, null];
}
export function zoomLabel() {
  return (
    ({ width: "Fit width", page: "Fit page", text: "Fit text" } as Record<string, string>)[zoomMode as string] ||
    Math.round(zoom / 9) + "%"
  );
}
export function openZoomMenu() {
  const m = $("#zmenu"),
    r = $("#zlabel").getBoundingClientRect();
  const items: ([string, string, () => unknown] | null)[] = [
    ["Fit width", fitKey("width"), () => zoomTo("width")],
    ["Fit page", fitKey("page"), () => zoomTo("page")],
    ["Fit text (experimental)", fitKey("text"), () => zoomTo("text")],
    null,
    ...[50, 75, 100, 125, 150, 200, 300, 400].map((p): [string, string, () => unknown] => [
      p + "%",
      p === 100 ? "" : "",
      () => zoomTo(p * 9),
    ]),
  ];
  m.replaceChildren();
  for (const it of items) {
    if (!it) {
      m.appendChild(document.createElement("hr"));
      continue;
    }
    const b = document.createElement("button");
    b.innerHTML = `<span>${it[0]}</span><kbd>${it[1]}</kbd>`;
    b.onclick = () => {
      m.classList.remove("open");
      it[2]();
    };
    m.appendChild(b);
  }
  m.classList.add("open");
  placePop(m, r);
}
export function setZoom(z: number, cx = innerWidth / 2, cy = innerHeight / 2, anchor: Anchor | null = null) {
  const a = anchor || (pages.length ? anchorAt(cx, cy) : null);
  zoom = clampZoom(z);
  document.documentElement.style.setProperty("--pw", zoom + "px");
  $("#zlabel").textContent = zoomLabel();
  for (const pg of pages)
    if (pg.near) {
      sharpen(pg);
      const k = shotK(pg);
      if (pg.shot && (pg.shotK! > 2 * k || pg.shotK! < k / 2)) {
        pg.build = null;
        shotQueueAdd(pg);
      }
    }
  if (a) holdAt(a); // forces the new layout
}
/** Scrolls the anchor's page point back under its client point. */
export function holdAt(a: Anchor) {
  const r = a.pg.div.getBoundingClientRect();
  scrollBy(r.left + a.fx * r.width - a.cx, r.top + a.fy * r.height - a.cy);
}
// pinch (touch or trackpad) / ctrl+wheel: scale the view with a cheap CSS transform while the gesture
// runs, then lay out once in pinchEnd. Zoom k is relative to the current layout; the page point first
// under (cx, cy) follows the fingers' midpoint (tx, ty), or stays put for a trackpad.
export let pinch: Pinch | null = null;
export function pinchPreview(k: number, cx: number, cy: number, tx?: number, ty?: number) {
  const root = $("#pages");
  if (!pinch) {
    const r = root.getBoundingClientRect(),
      cs = getComputedStyle(root);
    pinch = {
      k: 1,
      a: anchorAt(cx, cy),
      ox: cx - r.left,
      oy: cy - r.top,
      t: 0,
      pl: parseFloat(cs.paddingLeft) || 0,
      pr: parseFloat(cs.paddingRight) || 0,
    };
    root.style.transformOrigin = `${pinch.ox}px ${pinch.oy}px`;
    root.classList.add("pinching");
    for (const pg of pages) {
      // pages in and around the view need their ink bitmap now
      const r = pg.div.getBoundingClientRect();
      if (!pg.shot && pg.near && r.bottom > -innerHeight && r.top < 2 * innerHeight && pg.gPen.childElementCount)
        shotStep(pg, Infinity);
    }
  }
  pinch.k = clampZoom(zoom * k) / zoom;
  pinch.tx = tx ?? pinch.a.cx;
  pinch.ty = ty ?? pinch.a.cy;
  // where the real layout will put the anchor: a page narrower than the window is centred, and the
  // scroll position cannot pass the document edges. Slide the preview there now, not on release.
  // Side by side, the row is two pages and the gap wide, and the anchor's page may be the right one.
  const W = zoom * pinch.k,
    RW = rowWidth(W),
    cw = document.documentElement.clientWidth,
    inner = cw - pinch.pl - pinch.pr;
  const rowLeft = RW <= inner ? pinch.pl + (inner - RW) / 2 : pinch.pl;
  const docX = rowLeft + colOf(pinch.a.pg.i) * (W + gap()) + pinch.a.fx * W,
    docW = Math.max(cw, RW + pinch.pl + pinch.pr);
  const sx = Math.max(0, Math.min(docW - cw, docX - pinch.tx));
  root.style.transform = `translate(${(docX - sx - pinch.a.cx).toFixed(1)}px, ${(pinch.ty - pinch.a.cy).toFixed(1)}px) scale(${pinch.k})`;
  $("#zlabel").textContent = Math.round((zoom * pinch.k) / 9) + "%";
}
export function pinchStop() {
  const p = pinch!;
  pinch = null;
  clearTimeout(p.t);
  const root = $("#pages");
  root.style.transform = "";
  root.classList.remove("pinching");
  return p;
}
export function pinchEnd() {
  const p = pinchStop();
  const [z, mode] = snapZoom(zoom * p.k);
  zoomMode = mode;
  document.body.classList.toggle("fitw", mode === "width");
  document.body.classList.toggle("fitp", mode === "page");
  setZoom(z, p.tx, p.ty, { ...p.a, cx: p.tx!, cy: p.ty! });
}
export function onPinch(e: WheelEvent) {
  e.preventDefault();
  stopFling();
  const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
  pinchPreview((pinch ? pinch.k : 1) * Math.exp(-dy * 0.01), e.clientX, e.clientY);
  clearTimeout(pinch!.t);
  pinch!.t = setTimeout(pinchEnd, 150);
}
