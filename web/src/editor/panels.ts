// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $ } from "../common";
import { clearEnds, clearSides, LAYOUT, saveLayout } from "./tools";
import { applySpread, placeNow } from "./twopage";
import type { Edge, Layout } from "./types";
import { holdAt, zoomMode, zoomTo } from "./zoom";

// ---------- dockable panels: toolbar and favorites dock snap to any edge ----------
const EDGES: Edge[] = ["top", "bottom", "left", "right"];
export let OCC: Record<Edge, number> = { top: 0, bottom: 0, left: 0, right: 0 };
/** What fit width and fit text leave free on each side: the side panels, and the chapters list when it sits
 * beside the page. Zero where the user lets panels float over the page. */
export let SIDES = { left: 0, right: 0 };
const TOC_W = 300;
const TOC_BESIDE_MIN = 1000; // a narrower window keeps the chapters list floating over the page
const isSide = (e: Edge) => e === "left" || e === "right";
export function placePop(pop: HTMLElement, r: DOMRect) {
  // open beside the anchor, away from the edge the toolbar sits on
  const w = pop.offsetWidth,
    h = pop.offsetHeight,
    e = LAYOUT.bar;
  let x = r.left + r.width / 2 - w / 2,
    y = r.bottom + 10;
  if (e === "bottom") y = r.top - h - 10;
  if (e === "left") {
    x = r.right + 10;
    y = r.top + r.height / 2 - h / 2;
  }
  if (e === "right") {
    x = r.left - w - 10;
    y = r.top + r.height / 2 - h / 2;
  }
  pop.style.left = Math.max(8, Math.min(innerWidth - w - 8, x)) + "px";
  pop.style.top = Math.max(8, Math.min(innerHeight - h - 8, y)) + "px";
}
function place(el: HTMLElement, edge: Edge, off: number) {
  Object.assign(el.style, { left: "", right: "", top: "", bottom: "", transform: "" });
  el.style[edge] = 10 + off + "px";
  if (isSide(edge)) {
    el.style.top = "50%";
    el.style.transform = "translateY(-50%)";
  } else {
    el.style.left = "50%";
    el.style.transform = "translateX(-50%)";
  }
}
export function layoutPanels() {
  const bar = $("#bar"),
    dock = $("#dock");
  bar.classList.toggle("vert", isSide(LAYOUT.bar));
  dock.classList.toggle("horiz", !isSide(LAYOUT.dock));
  const thick = (el: HTMLElement, e: Edge) => (isSide(e) ? el.offsetWidth : el.offsetHeight);
  const focus = document.body.classList.contains("focus");
  const showBar = !focus;
  const showDock = !focus && !document.body.classList.contains("nodock");
  const stacked = LAYOUT.dock === LAYOUT.bar;
  place(bar, LAYOUT.bar, 0);
  place(dock, LAYOUT.dock, stacked ? thick(bar, LAYOUT.bar) + 8 : 0);
  // keep pages, chapters sidebar and toast clear of the panels, and the reader's place where it is
  const hold = placeNow();
  OCC = { top: 0, bottom: 0, left: 0, right: 0 };
  const occ = OCC;
  if (showBar) occ[LAYOUT.bar] += thick(bar, LAYOUT.bar) + 10;
  if (showDock) occ[LAYOUT.dock] += thick(dock, LAYOUT.dock) + (stacked ? 8 : 10);
  const root = $("#pages");
  const tocBeside = clearSides() && document.body.classList.contains("toc-open") && innerWidth >= TOC_BESIDE_MIN;
  SIDES = clearSides() ? { left: occ.left + (tocBeside ? TOC_W + 10 : 0), right: occ.right } : { left: 0, right: 0 };
  root.style.paddingTop = 16 + occ.top + "px";
  root.style.paddingLeft = 24 + Math.max(occ.left, SIDES.left) + "px";
  root.style.paddingRight = 24 + occ.right + "px";
  root.style.setProperty("--fit-l", SIDES.left + "px");
  root.style.setProperty("--fit-r", SIDES.right + "px");
  // top and bottom panels: a solid strip behind them, so the page scrolls under it instead of showing through
  const ends = clearEnds();
  Object.assign($("#band-top").style, { display: ends && occ.top ? "block" : "none", height: occ.top + "px" });
  Object.assign($("#band-bottom").style, { display: ends && occ.bottom ? "block" : "none", height: occ.bottom + "px" });
  // the sidebar only makes room for a top/bottom panel that actually sits above/below it
  const toc = $("#toc"),
    tocL = 10 + occ.left,
    tocR = tocL + 300;
  let top = 10,
    bottom = 10;
  for (const [el, e, on] of [
    [bar, LAYOUT.bar, showBar],
    [dock, LAYOUT.dock, showDock],
  ] as [HTMLElement, Edge, boolean][]) {
    if (!on || isSide(e)) continue;
    const r = el.getBoundingClientRect();
    if (r.left > tocR + 8 || r.right < tocL - 8) continue;
    if (e === "top") top = Math.max(top, r.bottom + 8);
    else bottom = Math.max(bottom, innerHeight - r.top + 8);
  }
  toc.style.left = tocL + "px";
  toc.style.top = top + "px";
  toc.style.bottom = bottom + "px";
  placeZone($("#peek-bar"), LAYOUT.bar);
  placeZone($("#peek-dock"), LAYOUT.dock);
  $("#status").style.bottom = 14 + occ.bottom + "px";
  $("#status").style.right = 14 + occ.right + "px";
  $("#find").style.top = 10 + occ.top + "px"; // clear of a top toolbar
  $("#find").style.right = 10 + occ.right + "px";
  // two pages need the room the panels leave; fit modes follow the free space
  if (applySpread(hold) || !hold) return;
  if (zoomMode) zoomTo(zoomMode, hold);
  else holdAt(hold);
}
// ---------- focus mode: toolbar and dock hide, and come back while the pointer is at their edge ----------
const ZONE = 14; // px of the edge that brings the panels back
/** A strip along the edge, the whole length of the window. */
function placeZone(z: HTMLElement, edge: Edge) {
  Object.assign(z.style, { left: "0", top: "0", right: "", bottom: "", width: "100vw", height: "100vh" });
  if (isSide(edge)) z.style.width = ZONE + "px";
  else z.style.height = ZONE + "px";
  if (edge === "right") Object.assign(z.style, { left: "", right: "0" });
  if (edge === "bottom") Object.assign(z.style, { top: "", bottom: "0" });
}
const isFocus = () => document.body.classList.contains("focus");
export function setFocus(on: boolean) {
  document.body.classList.toggle("focus", on);
  document.body.classList.remove("peek");
  try {
    localStorage.setItem("focus", on ? "1" : "0");
  } catch {}
  layoutPanels();
}
export const toggleFocus = () => setFocus(!isFocus());
let unpeek = 0;
function hidePanels() {
  clearTimeout(unpeek);
  // a menu or the color picker opened from the toolbar keeps it out while in use
  if ($("#zmenu").classList.contains("open") || $("#cpop").classList.contains("open")) {
    unpeek = setTimeout(hidePanels, 400);
    return;
  }
  document.body.classList.remove("peek");
}
function bindFocus() {
  // set when the panels hid with the pointer still at the edge: they wait for it to leave the strip first
  let resting = false;
  const peek = (e: PointerEvent) => {
    clearTimeout(unpeek);
    if (!isFocus() || resting) return;
    document.body.classList.add("peek");
    // the strip spans the whole edge: unless the pointer goes on to a panel, they hide again
    if (e.pointerType !== "touch")
      unpeek = setTimeout(() => {
        resting = true;
        hidePanels();
      }, 1000);
  };
  for (const z of document.querySelectorAll<HTMLElement>(".peekzone")) {
    z.onpointerenter = peek;
    z.onpointerleave = () => {
      resting = false;
    };
  }
  for (const el of [$("#bar"), $("#dock"), $("#zmenu"), $("#cpop")]) {
    el.addEventListener("pointerenter", () => {
      clearTimeout(unpeek);
      resting = false;
    });
    // a mouse or a hovering pen that leaves hides them again; a finger lifts off, so touch waits for a tap elsewhere
    el.addEventListener("pointerleave", (e) => {
      if (e.pointerType !== "touch" && isFocus()) unpeek = setTimeout(hidePanels, 500);
    });
  }
  addEventListener("pointerdown", (e) => {
    if (!document.body.classList.contains("peek")) return;
    if ((e.target as Element).closest("#bar, #dock, #zmenu, #cpop, .peekzone")) return;
    hidePanels();
  });
}
function nearestEdge(x: number, y: number) {
  const d: Record<Edge, number> = { top: y, bottom: innerHeight - y, left: x, right: innerWidth - x };
  return EDGES.reduce((a, b) => (d[a] <= d[b] ? a : b));
}
function showHint(edge: Edge) {
  const h = $("#edgehint"),
    t = 64;
  Object.assign(h.style, { left: "8px", top: "8px", width: innerWidth - 16 + "px", height: innerHeight - 16 + "px" });
  if (edge === "top") h.style.height = t + "px";
  if (edge === "bottom") {
    h.style.top = innerHeight - 8 - t + "px";
    h.style.height = t + "px";
  }
  if (edge === "left") h.style.width = t + "px";
  if (edge === "right") {
    h.style.left = innerWidth - 8 - t + "px";
    h.style.width = t + "px";
  }
  h.classList.add("on");
}
function makeDraggable(panel: HTMLElement, key: keyof Layout) {
  const grip = panel.querySelector<HTMLElement>(".grip")!;
  grip.onpointerdown = (e) => {
    e.preventDefault();
    grip.setPointerCapture(e.pointerId);
    const r = panel.getBoundingClientRect(),
      dx = e.clientX - r.left,
      dy = e.clientY - r.top;
    panel.classList.add("dragging-panel");
    let edge = LAYOUT[key];
    grip.onpointermove = (ev) => {
      Object.assign(panel.style, {
        left: ev.clientX - dx + "px",
        top: ev.clientY - dy + "px",
        right: "",
        bottom: "",
        transform: "none",
      });
      edge = nearestEdge(ev.clientX, ev.clientY);
      showHint(edge);
    };
    grip.onpointerup = () => {
      grip.onpointermove = grip.onpointerup = null;
      panel.classList.remove("dragging-panel");
      $("#edgehint").classList.remove("on");
      LAYOUT[key] = edge;
      layoutPanels();
      saveLayout();
    };
  };
}
export function bindPanels() {
  makeDraggable($("#bar"), "bar");
  makeDraggable($("#dock"), "dock");
  $("#dockpin").onclick = () => {
    LAYOUT.dock = LAYOUT.dock === LAYOUT.bar ? (LAYOUT.bar === "right" ? "left" : "right") : LAYOUT.bar;
    layoutPanels();
    saveLayout();
  };
  bindFocus();
  addEventListener("resize", () => layoutPanels());
}
