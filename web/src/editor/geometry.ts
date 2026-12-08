// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { PEN_GAIN, PRESSURE_MIX, S } from "./state";
import type { PlacedImage, Pt, Stroke } from "./types";

// ---------- geometry ----------
export function bbox(s: { pts: Pt[] }) {
  let x0 = Infinity,
    y0 = Infinity,
    x1 = -Infinity,
    y1 = -Infinity;
  for (const [x, y] of s.pts) {
    if (x < x0) x0 = x;
    if (y < y0) y0 = y;
    if (x > x1) x1 = x;
    if (y > y1) y1 = y;
  }
  return [x0, y0, x1, y1];
}
export function renderWidth(s: Stroke) {
  if (s.tool === "highlighter") return s.width;
  if (s.wf && s.wf.length) return (s.width * s.wf.reduce((a, b) => a + b, 0)) / s.wf.length;
  let p = 0;
  for (const q of s.pts) p += q[2];
  p /= s.pts.length;
  return s.width * PEN_GAIN * (1 - PRESSURE_MIX + PRESSURE_MIX * p);
}
function segDist(px: number, py: number, ax: number, ay: number, bx: number, by: number) {
  const dx = bx - ax,
    dy = by - ay,
    L = dx * dx + dy * dy;
  let t = L ? ((px - ax) * dx + (py - ay) * dy) / L : 0;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - ax - t * dx, py - ay - t * dy);
}
export function hitTest(pi: number, x: number, y: number, tol: number) {
  const strokes = S.INK.pages[pi].strokes;
  // pens first (they are on top), then highlighters
  const order = strokes
    .filter((s) => s.tool !== "highlighter")
    .reverse()
    .concat(strokes.filter((s) => s.tool === "highlighter").reverse());
  // nearest pen stroke wins; highlighters only when no pen stroke is under the pointer
  let best: Stroke | null = null,
    bestD = Infinity,
    bestHl: Stroke | null = null,
    bestHlD = Infinity;
  for (const s of order) {
    const half = renderWidth(s) / 2,
      r = half + tol,
      bb = bbox(s);
    if (x < bb[0] - r || x > bb[2] + r || y < bb[1] - r || y > bb[3] + r) continue;
    const P = s.pts;
    let d = Math.hypot(x - P[0][0], y - P[0][1]);
    for (let i = 1; i < P.length; i++) d = Math.min(d, segDist(x, y, P[i - 1][0], P[i - 1][1], P[i][0], P[i][1]));
    d -= half;
    if (d > tol) continue;
    if (s.tool === "highlighter") {
      if (d < bestHlD) {
        bestHl = s;
        bestHlD = d;
      }
    } else if (d < bestD) {
      best = s;
      bestD = d;
    }
  }
  return best || bestHl;
}
// placed images, drawn above the highlights and under the pen ink
export const imagesOf = (pi: number): PlacedImage[] => S.INK.pages[pi].images || [];
function hitImage(pi: number, x: number, y: number) {
  const L = imagesOf(pi);
  for (let k = L.length - 1; k >= 0; k--) {
    const b = L[k].bbox;
    if (x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3]) return L[k];
  }
  return null;
}
/** What a selecting click picks, top first as drawn: pen ink, then images, then highlights. */
export function hitItem(pi: number, x: number, y: number, tol: number): { id: string } | null {
  const s = hitTest(pi, x, y, tol);
  return s && s.tool !== "highlighter" ? s : hitImage(pi, x, y) || s;
}
// one selected image gets a handle at each corner (0 top left, clockwise); dragging one scales it
// from the opposite corner, keeping its aspect ratio unless Shift is held
export const CORNERS = [
  [0, 1],
  [2, 1],
  [2, 3],
  [0, 3],
];
export function resizedBox(b: number[], corner: number, x: number, y: number, free: boolean) {
  const sx = corner === 1 || corner === 2 ? 1 : -1,
    sy = corner >= 2 ? 1 : -1;
  const ax = sx > 0 ? b[0] : b[2],
    ay = sy > 0 ? b[1] : b[3]; // the corner that stays put
  const w0 = b[2] - b[0],
    h0 = b[3] - b[1],
    MIN = 8;
  let w = Math.max(MIN, sx * (x - ax)),
    h = Math.max(MIN, sy * (y - ay));
  if (!free) {
    const k = Math.max(w / w0, h / h0, MIN / Math.min(w0, h0));
    w = w0 * k;
    h = h0 * k;
  }
  const ex = ax + sx * w,
    ey = ay + sy * h,
    r = (v: number) => +v.toFixed(2);
  return [r(Math.min(ax, ex)), r(Math.min(ay, ey)), r(Math.max(ax, ex)), r(Math.max(ay, ey))];
}
/** Share of a box's area for which inside(x, y) holds, on an 8 x 8 grid. */
export function areaShare(b: number[], inside: (x: number, y: number) => boolean) {
  let n = 0;
  for (let i = 0; i < 8; i++)
    for (let j = 0; j < 8; j++)
      if (inside(b[0] + ((b[2] - b[0]) * (i + 0.5)) / 8, b[1] + ((b[3] - b[1]) * (j + 0.5)) / 8)) n++;
  return n / 64;
}
// ray casting; the loop closes from its last point back to its first
function inPoly(P: Pt[], x: number, y: number) {
  let inside = false;
  for (let i = 0, j = P.length - 1; i < P.length; j = i++) {
    const [xi, yi] = P[i],
      [xj, yj] = P[j];
    if (yi > y !== yj > y && x < xi + ((y - yi) * (xj - xi)) / (yj - yi)) inside = !inside;
  }
  return inside;
}
// share of the stroke's length inside the loop, sampled evenly so sparse or clustered points don't skew it
function insideShare(s: Stroke, P: Pt[]) {
  const Q = s.pts;
  if (Q.length === 1) return inPoly(P, Q[0][0], Q[0][1]) ? 1 : 0;
  let len = 0;
  for (let i = 1; i < Q.length; i++) len += Math.hypot(Q[i][0] - Q[i - 1][0], Q[i][1] - Q[i - 1][1]);
  if (!len) return inPoly(P, Q[0][0], Q[0][1]) ? 1 : 0;
  const step = len / 64;
  let inLen = 0;
  for (let i = 1; i < Q.length; i++) {
    const [ax, ay] = Q[i - 1],
      [bx, by] = Q[i],
      L = Math.hypot(bx - ax, by - ay);
    if (!L) continue;
    const n = Math.ceil(L / step);
    for (let k = 0; k < n; k++) {
      const t = (k + 0.5) / n;
      if (inPoly(P, ax + (bx - ax) * t, ay + (by - ay) * t)) inLen += L / n;
    }
  }
  return inLen / len;
}
export function lassoIds(pi: number, P: Pt[]) {
  const b = bbox({ pts: P });
  return S.INK.pages[pi].strokes
    .filter((s) => {
      const q = bbox(s);
      return q[0] <= b[2] && q[2] >= b[0] && q[1] <= b[3] && q[3] >= b[1] && insideShare(s, P) >= 0.5;
    })
    .map((s) => s.id)
    .concat(
      imagesOf(pi)
        .filter((im) => areaShare(im.bbox, (x, y) => inPoly(P, x, y)) >= 0.5)
        .map((im) => im.id),
    );
}
export function cleanPts(pts: Pt[], minD: number) {
  const out = [pts[0]];
  for (const p of pts.slice(1))
    if (Math.hypot(p[0] - out[out.length - 1][0], p[1] - out[out.length - 1][1]) >= minD) out.push(p);
  if (out.length === 1) out.push([pts[0][0] + minD, pts[0][1]]);
  return out;
}
export const ptsAttr = (P: Pt[]) => P.map((p) => p[0].toFixed(2) + "," + p[1].toFixed(2)).join(" ");
// smooth SVG path through the points (Catmull-Rom as cubic Béziers), so sparse samples don't show corners
export function curveD(P: Pt[], a = 0, b = P.length - 1) {
  // points a..b, tangents from the whole stroke
  const f = (v: number) => v.toFixed(2);
  if (P.length < 3) return "M" + P.map((p) => f(p[0]) + " " + f(p[1])).join(" L") + (P.length === 1 ? " l0 0" : "");
  let d = `M${f(P[a][0])} ${f(P[a][1])}`;
  for (let i = a; i < b; i++) {
    const p0 = P[Math.max(i - 1, 0)],
      p1 = P[i],
      p2 = P[i + 1],
      p3 = P[Math.min(i + 2, P.length - 1)];
    d += `C${f(p1[0] + (p2[0] - p0[0]) / 6)} ${f(p1[1] + (p2[1] - p0[1]) / 6)} ${f(p2[0] - (p3[0] - p1[0]) / 6)} ${f(p2[1] - (p3[1] - p1[1]) / 6)} ${f(p2[0])} ${f(p2[1])}`;
  }
  return d;
}
