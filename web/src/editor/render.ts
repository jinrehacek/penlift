// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $, post } from "../common";
import { sel, soleImage } from "./edits";
import { bbox, CORNERS, cleanPts, curveD, imagesOf, renderWidth } from "./geometry";
import { markDirty } from "./inkload";
import {
  el,
  FOUNTAIN_OUTLINE_STEP,
  HL_CORNER,
  HL_EXTEND,
  HL_TURN_EXTEND,
  pages,
  penFactor,
  refreshButtons,
  S,
  setDirty,
  snapMode,
} from "./state";
import type { DrawDrag, LiveStroke, Page, PlacedImage, Pt, Stroke } from "./types";

// ---------- drawing ----------
export function highlighterPaths(pts: Pt[], w: number) {
  const P = cleanPts(pts, w * 0.15);
  const cuts = [0];
  for (let i = 1; i < P.length - 1; i++) {
    const [ax, ay] = P[i - 1],
      [bx, by] = P[i],
      [cx, cy] = P[i + 1];
    const ux = bx - ax,
      uy = by - ay,
      vx = cx - bx,
      vy = cy - by;
    if (ux * vx + uy * vy < -0.75 * Math.hypot(ux, uy) * Math.hypot(vx, vy)) cuts.push(i);
  }
  cuts.push(P.length - 1);
  const r = w * HL_CORNER,
    h = w / 2 - r;
  let body = "",
    caps = "";
  for (let i = 1; i < cuts.length; i++) {
    const first = cuts[i - 1],
      last = cuts[i],
      run = P.slice(first, last + 1),
      end = run.length - 1;
    for (const [e, n, turn] of [
      [0, 1, first > 0],
      [end, end - 1, last < P.length - 1],
    ] as [number, number, boolean][]) {
      const [x, y] = run[e],
        [u, v] = run[n];
      const len = Math.hypot(x - u, y - v) || 1;
      const dx = (x - u) / len,
        dy = (y - v) / len;
      const ext = w * (turn ? HL_TURN_EXTEND : HL_EXTEND) - r;
      const cx = x + dx * ext,
        cy = y + dy * ext,
        nx = -dy * h,
        ny = dx * h;
      run[e] = [cx, cy];
      caps += `M${cx + nx} ${cy + ny}L${cx - nx} ${cy - ny}`;
    }
    body += curveD(run);
  }
  return { body, caps };
}
function drawHighlighter(g: Element, s: Stroke, extra: Record<string, unknown> = {}) {
  const w = s.width,
    { body, caps } = highlighterPaths(s.pts, w);
  const grp = el("g", { "data-id": s.id, ...extra }, g);
  el("path", { d: body, fill: "none", "stroke-width": w, "stroke-linecap": "butt", "stroke-linejoin": "round" }, grp);
  el("path", { d: caps, fill: "none", "stroke-width": 2 * w * HL_CORNER, "stroke-linecap": "round" }, grp);
  return grp;
}
function drawPen(g: Element, s: Stroke, extra: Record<string, unknown> = {}) {
  if (!(s.wf && s.wf.length === s.pts.length))
    return el(
      "path",
      {
        "data-id": s.id,
        d: curveD(s.pts),
        fill: "none",
        stroke: s.color,
        "stroke-opacity": s.alpha,
        "stroke-width": renderWidth(s),
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
        ...extra,
      },
      g,
    );
  // Samsung fountain widths: one filled outline per stroke (one element keeps zooming smooth)
  return el(
    "path",
    { "data-id": s.id, d: outlineD(s), fill: s.color, "fill-opacity": s.alpha, stroke: "none", ...extra },
    g,
  );
}
// Match fountain.py: even spacing prevents clustered stylus samples from kinking the outline.
function fountainSamples(s: Stroke) {
  const points: Pt[] = [],
    distances: number[] = [];
  let length = 0;
  for (let i = 0; i < s.pts.length; i++) {
    const [x, y] = s.pts[i],
      radius = (s.width * s.wf![i]) / 2;
    if (points.length) {
      const last = points[points.length - 1];
      const step = Math.hypot(x - last[0], y - last[1]);
      if (!step) {
        last[2] = Math.max(last[2], radius);
        continue;
      }
      length += step;
    }
    points.push([x, y, radius]);
    distances.push(length);
  }
  const intervals = Math.ceil(length / FOUNTAIN_OUTLINE_STEP);
  if (intervals >= points.length - 1) return points;

  const samples = [points[0]];
  let j = 1;
  for (let i = 1; i < intervals; i++) {
    const at = (length * i) / intervals;
    while (distances[j] < at) j++;
    const t = (at - distances[j - 1]) / (distances[j] - distances[j - 1]);
    samples.push(points[j - 1].map((a, k) => a + (points[j][k] - a) * t));
  }
  samples.push(points[points.length - 1]);
  return samples.map((p, i) =>
    i === 0 || i === samples.length - 1 ? p : p.map((v, k) => (samples[i - 1][k] + 2 * v + samples[i + 1][k]) / 4),
  );
}
// Variable-width outline: left edge forward, right edge back, plus round dots at the ends and at sharp
// turns. Every piece winds the same way, so with nonzero fill overlaps never cancel into holes.
function outlineD(s: Stroke) {
  const P = fountainSamples(s),
    n = P.length,
    f = (v: number) => v.toFixed(3);
  const L: Pt[] = [],
    R: Pt[] = [],
    dots = n === 1 ? [0] : [0, n - 1];
  for (let i = 0; i < n; i++) {
    const a = P[Math.max(i - 1, 0)],
      b = P[Math.min(i + 1, n - 1)];
    const [x, y, radius] = P[i];
    const dx = b[0] - a[0],
      dy = b[1] - a[1],
      len = Math.hypot(dx, dy) || 1;
    const nx = (-dy * radius) / len,
      ny = (dx * radius) / len;
    L.push([x + nx, y + ny]);
    R.push([x - nx, y - ny]);
    if (i > 0 && i < n - 1) {
      // sharp turn: the offset edges cut the corner, a dot fills it
      const ux = x - a[0],
        uy = y - a[1],
        vx = b[0] - x,
        vy = b[1] - y;
      const lu = Math.hypot(ux, uy),
        lv = Math.hypot(vx, vy);
      if (lu && lv && (ux * vx + uy * vy) / (lu * lv) < 0.5) dots.push(i);
    }
  }
  const smooth = (Q: Pt[]) => {
    // quadratic curves through the midpoints
    let d = `L${f(Q[0][0])} ${f(Q[0][1])}`;
    for (let i = 1; i < Q.length - 1; i++)
      d += `Q${f(Q[i][0])} ${f(Q[i][1])} ${f((Q[i][0] + Q[i + 1][0]) / 2)} ${f((Q[i][1] + Q[i + 1][1]) / 2)}`;
    return d + `L${f(Q[Q.length - 1][0])} ${f(Q[Q.length - 1][1])}`;
  };
  let d = n > 1 ? `M${f(L[0][0])} ${f(L[0][1])}` + smooth(L) + smooth(R.reverse()) + "Z" : "";
  for (const i of dots) {
    // same winding as the body: counter-clockwise on screen (sweep 0)
    const [x, y, q] = P[i];
    d += `M${f(x + q)} ${f(y)}A${f(q)} ${f(q)} 0 1 0 ${f(x - q)} ${f(y)}A${f(q)} ${f(q)} 0 1 0 ${f(x + q)} ${f(y)}Z`;
  }
  return d;
}
function drawImage(g: Element, im: PlacedImage) {
  const [x0, y0, x1, y1] = im.bbox;
  return el(
    "image",
    {
      "data-id": im.id,
      href: "img/" + im.file,
      x: x0,
      y: y0,
      width: x1 - x0,
      height: y1 - y0,
      preserveAspectRatio: "none",
    },
    g,
  );
}
/** Show an image's box while it is being resized, without redrawing the page. */
export function placeImage(pg: Page, im: PlacedImage) {
  const node = pg.gImg.querySelector(`[data-id="${CSS.escape(im.id)}"]`),
    b = im.bbox;
  if (node)
    for (const [k, v] of [
      ["x", b[0]],
      ["y", b[1]],
      ["width", b[2] - b[0]],
      ["height", b[3] - b[1]],
    ] as const)
      node.setAttribute(k, String(v));
}
export function renderPage(pi: number) {
  renderInk(pi);
  renderSelection();
}

// A nearby page arriving must not clear a lasso or move in progress.
export function renderInk(pi: number) {
  const pg = pages[pi],
    strokes = S.INK.pages[pi].strokes;
  pg.gHl.replaceChildren();
  pg.gImg.replaceChildren();
  pg.gPen.replaceChildren();
  for (const im of imagesOf(pi)) drawImage(pg.gImg, im);
  if (pg.gPaper) pg.gPaper.replaceChildren();
  const groups = new Map<string, SVGGElement>();
  for (const s of strokes) {
    if (s.tool !== "highlighter") continue;
    if (pg.gPaper) drawHighlighter(pg.gPaper, s);
    const k = s.color + "|" + s.alpha;
    if (!groups.has(k))
      groups.set(
        k,
        el(
          "g",
          { stroke: s.color, opacity: s.alpha, ...(S.INK.pages[pi].paper ? { style: "mix-blend-mode:darken" } : {}) },
          pg.gHl,
        ),
      ); // Samsung: highlights darken the paper
    drawHighlighter(groups.get(k)!, s);
  }
  for (const s of strokes) if (s.tool !== "highlighter") drawPen(pg.gPen, s);
}
export function renderSelection(dx = 0, dy = 0) {
  for (const pg of pages) pg.gUi.replaceChildren();
  if (S.INK) refreshButtons();
  if (sel.page < 0 || !sel.ids.size) return;
  const pg = pages[sel.page],
    ui = pg.gUi;
  const tr = { transform: `translate(${dx} ${dy})` };
  let B = [Infinity, Infinity, -Infinity, -Infinity];
  for (const s of S.INK.pages[sel.page].strokes) {
    if (!sel.ids.has(s.id)) continue;
    let b: number[];
    if (s.tool === "highlighter") {
      // glow and box follow the flat, slightly rounded highlighter ends
      const g = el("g", { style: "stroke:var(--accent)", opacity: 0.45, ...tr }, ui);
      const glow = drawHighlighter(g, { ...s, width: s.width + 6 }, { "data-id": "sel-glow" });
      const bb = glow.getBBox(),
        r = (s.width + 6) * HL_CORNER;
      b = [bb.x - r, bb.y - r, bb.x + bb.width + r, bb.y + bb.height + r];
    } else {
      const r = renderWidth(s) / 2,
        p = bbox(s);
      b = [p[0] - r, p[1] - r, p[2] + r, p[3] + r];
      el(
        "path",
        {
          d: curveD(s.pts),
          fill: "none",
          style: "stroke:var(--sel)",
          "stroke-width": renderWidth(s) + 6,
          "stroke-linecap": "round",
          "stroke-linejoin": "round",
          ...tr,
        },
        ui,
      );
    }
    B = [Math.min(B[0], b[0]), Math.min(B[1], b[1]), Math.max(B[2], b[2]), Math.max(B[3], b[3])];
  }
  for (const im of imagesOf(sel.page)) {
    if (!sel.ids.has(im.id)) continue;
    const b = im.bbox;
    el(
      "rect",
      {
        x: b[0],
        y: b[1],
        width: b[2] - b[0],
        height: b[3] - b[1],
        fill: "none",
        style: "stroke:var(--sel)",
        "stroke-width": 5,
        "vector-effect": "non-scaling-stroke",
        ...tr,
      },
      ui,
    );
    B = [Math.min(B[0], b[0]), Math.min(B[1], b[1]), Math.max(B[2], b[2]), Math.max(B[3], b[3])];
  }
  const one = soleImage();
  if (one) {
    const h = (10 * S.PW) / pg.svg.clientWidth; // 10 px on screen
    for (const [i, j] of CORNERS)
      el(
        "rect",
        {
          x: one.bbox[i] - h / 2,
          y: one.bbox[j] - h / 2,
          width: h,
          height: h,
          style: "fill:var(--bar);stroke:var(--accent)",
          "stroke-width": 1.5,
          "vector-effect": "non-scaling-stroke",
          ...tr,
        },
        ui,
      );
  }
  el(
    "rect",
    {
      x: B[0] - 4,
      y: B[1] - 4,
      width: B[2] - B[0] + 8,
      height: B[3] - B[1] + 8,
      fill: "none",
      style: "stroke:var(--accent)",
      "stroke-width": 1.5,
      "stroke-dasharray": "6 4",
      "vector-effect": "non-scaling-stroke",
      ...tr,
    },
    ui,
  );
  for (const e of pg.div.querySelectorAll("[data-id]"))
    if (sel.ids.has(e.getAttribute("data-id") as string)) {
      if (dx || dy) e.setAttribute("transform", `translate(${dx} ${dy})`);
      else e.removeAttribute("transform");
    }
}

// ---------- live ink: a low-latency canvas while the pen is down ----------
// The canvas has one pixel per CSS pixel. At the tablet's native resolution (about 2× in each direction) Brave
// on the Galaxy Tab drew frames 22 ms apart at the median, 33 ms at p95; at 1× it kept up at 11 ms (measured in
// concepts-viewer, which draws ink the same way). The finished stroke replaces it at full resolution on pen-up.
// A short line from the drawn curve to the pen, a little ahead of it, hides the rest of the lag.
// ?ink=classic in the URL restores the old preview, at device resolution with no line ahead, to compare.
const CLASSIC = new URLSearchParams(location.search).get("ink") === "classic";
export const RAW = "onpointerrawupdate" in window;
// cv, ctx and tip are set by liveInit(), which init() runs before any pointer input
export const live = { cv: null, ctx: null, tip: null, scale: 1 } as unknown as {
  cv: HTMLCanvasElement;
  ctx: CanvasRenderingContext2D;
  tip: SVGLineElement;
  scale: number; // canvas pixels per CSS pixel
};
export function liveInit() {
  live.cv = $<HTMLCanvasElement>("#live");
  live.ctx = live.cv.getContext("2d", { desynchronized: true })!;
  live.tip = $<SVGLineElement>("#livetip line");
  const size = () => {
    live.scale = CLASSIC ? devicePixelRatio || 1 : 1;
    live.cv.width = Math.round(innerWidth * live.scale);
    live.cv.height = Math.round(innerHeight * live.scale);
  };
  size();
  addEventListener("resize", size);
}
let current: LiveStroke | null = null; // the stroke being drawn, so a late timer leaves the next one alone
export function liveStart(pg: Page, s: Stroke, e: PointerEvent): LiveStroke {
  const m = pg.svg.getScreenCTM()!; // page units -> client px
  const hl = s.tool === "highlighter";
  live.cv.style.opacity = String(hl ? s.alpha : 1);
  live.cv.classList.toggle("hl", hl); // blend only while a highlight is being drawn
  liveClear();
  const ahead = !hl && !CLASSIC;
  current = {
    m,
    inv: m.inverse(),
    k: m.a * live.scale,
    drawn: 0,
    hl,
    ahead,
    predict: ahead && e.pointerType === "pen" ? tipPredictor() : null,
    at: { x: e.clientX, y: e.clientY },
    settle: 0,
  };
  return current;
}
export function liveClear() {
  live.ctx.clearRect(0, 0, live.cv.width, live.cv.height);
  live.tip.removeAttribute("stroke");
}
/** Where the line ahead should end for this pen report: the report itself, or with a pen, a little past it. */
export function liveSample(L: LiveStroke, e: PointerEvent) {
  if (!L.ahead) return;
  const actual = { x: e.clientX, y: e.clientY };
  L.at = L.predict ? L.predict(actual, e.timeStamp) : actual;
  // when the pen stops, so does the line: back to the last real position once no report came for a while
  clearTimeout(L.settle);
  if (L.predict)
    L.settle = window.setTimeout(() => {
      L.at = actual;
      if (current === L && live.tip.hasAttribute("stroke")) {
        live.tip.setAttribute("x2", String(actual.x));
        live.tip.setAttribute("y2", String(actual.y));
      }
    }, SETTLE_MS);
}
const SETTLE_MS = 28;
const LEAD_MS = 8; // predict this far ahead in time...
const LEAD_PX = 10; // ...but never further than this
const STEADY_MS = 16; // only from reports at least this close together
/** Extrapolates the pen along its current direction while it moves fast and straight. */
export function tipPredictor() {
  let prev: { x: number; y: number; t: number } | null = null,
    last: { x: number; y: number; t: number } | null = null;
  return (p: { x: number; y: number }, t: number) => {
    const out = { x: p.x, y: p.y };
    if (last && t <= last.t) return out; // no usable timing: no prediction
    if (prev && last && t - last.t <= STEADY_MS && last.t - prev.t <= STEADY_MS) {
      const dx = p.x - last.x,
        dy = p.y - last.y,
        ax = last.x - prev.x,
        ay = last.y - prev.y;
      const d = Math.hypot(dx, dy),
        a = Math.hypot(ax, ay);
      // not on bends, reversals, near-stops or jittery short moves
      if (d >= 0.5 && a >= 0.5 && dx * ax + dy * ay > 0.9 * d * a) {
        const speed = Math.min(d / (t - last.t), a / (last.t - prev.t));
        const lead = Math.min(LEAD_PX, speed * LEAD_MS);
        out.x += (lead * dx) / d;
        out.y += (lead * dy) / d;
      }
    }
    prev = last;
    last = { x: p.x, y: p.y, t };
    return out;
  };
}
export function liveAdd(d: DrawDrag) {
  const c = live.ctx,
    L = d.live,
    P = d.s.pts,
    m = L.m,
    r = live.scale;
  const X = (p: Pt) => (m.a * p[0] + m.c * p[1] + m.e) * r,
    Y = (p: Pt) => (m.b * p[0] + m.d * p[1] + m.f) * r;
  c.strokeStyle = d.s.color;
  c.lineCap = "round";
  c.lineJoin = "round";
  if (L.hl) {
    // redraw the opaque shape so its alpha never stacks
    const w = d.s.width,
      { body, caps } = highlighterPaths(P, w);
    liveClear();
    c.save();
    c.setTransform(m.a * r, m.b * r, m.c * r, m.d * r, m.e * r, m.f * r);
    c.lineWidth = w;
    c.lineCap = "butt";
    c.stroke(new Path2D(body));
    c.lineWidth = 2 * w * HL_CORNER;
    c.lineCap = "round";
    c.stroke(new Path2D(caps));
    c.restore();
    return;
  }
  const concepts = !!d.s.wf, // a Concepts stroke: input.ts fills wf at pen-up
    width = (p: Pt) => Math.max(0.5, d.s.width * penFactor(p[2], concepts) * L.k);
  // pen: draw only the new segments, each a quadratic through the previous point's midpoints
  for (let i = Math.max(1, L.drawn); i < P.length; i++) {
    const a = P[Math.max(i - 2, 0)],
      b = P[i - 1],
      n = P[i];
    c.lineWidth = width(n);
    c.beginPath();
    c.moveTo((X(a) + X(b)) / 2, (Y(a) + Y(b)) / 2);
    c.quadraticCurveTo(X(b), Y(b), (X(b) + X(n)) / 2, (Y(b) + Y(n)) / 2);
    c.stroke();
  }
  if (P.length === 1) {
    c.beginPath();
    c.arc(X(P[0]), Y(P[0]), width(P[0]) / 2, 0, 7);
    c.fillStyle = d.s.color;
    c.fill();
  }
  L.drawn = P.length;
  if (!L.ahead || P.length < 2) return;
  // the curve stops halfway between the last two reports; a line, redrawn every report, bridges the rest
  const b = P[P.length - 2],
    n = P[P.length - 1],
    t = live.tip;
  t.setAttribute("x1", String((X(b) + X(n)) / 2 / r));
  t.setAttribute("y1", String((Y(b) + Y(n)) / 2 / r));
  t.setAttribute("x2", String(L.at.x));
  t.setAttribute("y2", String(L.at.y));
  t.setAttribute("stroke-width", String(width(n) / r));
  t.setAttribute("stroke", d.s.color);
}
export async function snapNew(pi: number, s: Stroke) {
  const r = await post("snapstroke", JSON.stringify({ page: pi, stroke: s, mode: snapMode() }));
  if (!r.ok) return;
  const parts = ((await r.json()) as { strokes?: Stroke[] }).strokes;
  if (!parts || !parts.length) return; // nothing to snap to: keep as drawn
  const list = S.INK.pages[pi].strokes,
    k = list.indexOf(s);
  if (k < 0) return; // undone or erased meanwhile
  list.splice(k, 1, ...parts);
  for (const e of pages[pi].div.querySelectorAll(`[data-id="${s.id}"]`)) e.remove();
  for (const p of parts) appendStroke(pi, p);
  markDirty(pi);
  setDirty(true); // the drawn stroke may be saved already; the snapped one isn't
}
// biome-ignore lint/suspicious/noConfusingVoidType: returns drawPen's path for pens and nothing for highlighters, as before
export function appendStroke(pi: number, s: Stroke): SVGPathElement | void {
  const pg = pages[pi];
  if (s.tool !== "highlighter") return drawPen(pg.gPen, s);
  if (pg.gPaper) drawHighlighter(pg.gPaper, s);
  let g: Element | undefined = [...pg.gHl.children].find(
    (x) => x.getAttribute("stroke") === s.color && +x.getAttribute("opacity")! === s.alpha,
  );
  if (!g)
    g = el(
      "g",
      { stroke: s.color, opacity: s.alpha, ...(S.INK.pages[pi].paper ? { style: "mix-blend-mode:darken" } : {}) },
      pg.gHl,
    );
  drawHighlighter(g, s);
}
