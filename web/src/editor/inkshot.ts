// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
import { S } from "./state";
import type { Page } from "./types";
import { zoom } from "./zoom";

// ---------- ink bitmaps for pinch zoom ----------
// Firefox redraws every SVG path at each step of a pinch, and a page of handwriting holds megabytes
// of path data. So each page near the view keeps a canvas copy of its ink, which the pinch preview
// scales instead. It is drawn in idle time, a slice at a time, and redrawn when the ink changes or
// the zoom has moved far from the canvas's resolution.
const SHOT_PX = 12e6; // canvas size cap: far zoomed in, the preview is a little soft until release
const shotQueue = new Set<Page>();
// requestIdleCallback where there is one (not in Safari), else setTimeout, which passes no deadline
type IdleFn = (cb: (dl?: IdleDeadline) => void) => number;
let shotIdle = 0;
export const shotK = (pg: Page) =>
  Math.min((zoom * (devicePixelRatio || 1)) / S.PW, Math.sqrt(SHOT_PX / (S.PW * pg.h)));
export function shotQueueAdd(pg: Page) {
  if (!pg.near || !pg.gPen.childElementCount) return;
  shotQueue.add(pg);
  if (!shotIdle) shotIdle = ((window.requestIdleCallback || setTimeout) as IdleFn)(shotWork);
}
export function shotDrop(pg: Page) {
  // the ink changed or the page left the view: free the canvas
  if (pg.shot) {
    pg.shot.remove();
    pg.shot = null;
    pg.shotC = null;
    pg.div.classList.remove("shot");
  }
  pg.build = null;
  shotQueue.delete(pg);
}
function shotWork(dl?: IdleDeadline) {
  shotIdle = 0;
  const until = performance.now() + (dl && dl.timeRemaining ? Math.max(2, dl.timeRemaining()) : 8);
  for (const pg of shotQueue) {
    if (!pg.near) {
      shotQueue.delete(pg);
      continue;
    }
    if (shotStep(pg, until)) shotQueue.delete(pg);
    if (performance.now() >= until) break;
  }
  if (shotQueue.size && !shotIdle) shotIdle = ((window.requestIdleCallback || setTimeout) as IdleFn)(shotWork);
}
export function shotStep(pg: Page, until: number) {
  // draw more of the page's ink; true once its new canvas is in place
  let b = pg.build;
  if (!b) {
    const k = shotK(pg),
      cv = document.createElement("canvas");
    cv.className = "inkshot";
    cv.width = Math.ceil(S.PW * k);
    cv.height = Math.ceil(pg.h * k);
    const c = cv.getContext("2d")!;
    c.scale(k, k);
    c.lineCap = c.lineJoin = "round";
    b = pg.build = { cv, c, k, i: 0 };
  }
  const els = pg.gPen.children;
  while (b.i < els.length) {
    shotDraw(b.c, els[b.i++]);
    if (performance.now() >= until) break;
  }
  if (b.i < els.length) return false;
  if (pg.shot) pg.shot.remove();
  pg.div.insertBefore(b.cv, pg.svg);
  pg.div.classList.add("shot");
  pg.shot = b.cv;
  pg.shotC = b.c;
  pg.shotK = b.k;
  pg.build = null;
  return true;
}
const shotNum = (v: string | null) => {
  const x = parseFloat(v as string);
  return x >= 0 ? x : 1;
};
function shotDraw(c: CanvasRenderingContext2D, e: Element) {
  // one element as drawPen makes it: a filled outline or a stroked path
  const path = new Path2D(e.getAttribute("d") as string),
    fill = e.getAttribute("fill");
  if (fill && fill !== "none") {
    c.globalAlpha = shotNum(e.getAttribute("fill-opacity"));
    c.fillStyle = fill;
    c.fill(path);
  } else {
    c.globalAlpha = shotNum(e.getAttribute("stroke-opacity"));
    c.strokeStyle = e.getAttribute("stroke") as string;
    c.lineWidth = shotNum(e.getAttribute("stroke-width"));
    c.stroke(path);
  }
}
export function shotInkChanged(pg: Page, records: MutationRecord[]) {
  // new strokes only: draw them onto the canvas (a build in progress reaches them by itself)
  if (records.every((r) => r.type === "childList" && !r.removedNodes.length && r.target === pg.gPen)) {
    if (pg.shot) for (const r of records) for (const e of r.addedNodes) shotDraw(pg.shotC!, e as Element);
    else shotQueueAdd(pg); // a page's first strokes
    return;
  }
  shotDrop(pg);
  shotQueueAdd(pg);
}
