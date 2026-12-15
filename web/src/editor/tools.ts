// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $, UNSAVED_DEFAULT, updateSettings } from "../common";
import { penOnly, setFingerPref } from "./input";
import { offlineHere, toggleKept } from "./keep";
import { labelToolKeys } from "./keys";
import { layoutPanels, placePop, toggleFocus } from "./panels";
import { pages, status, width } from "./state";
import { spreadMenuItem } from "./twopage";
import type { Fav, Layout, Page, Settings, Tool } from "./types";
import { leave } from "./unsaved";

// ---------- dockable panels: where the toolbar and favorites dock sit (see panels.ts) ----------
export let LAYOUT: Layout = { bar: "top", dock: "right" };
// ---------- ui ----------
export let tool: Tool = "select",
  color = "#001176";
export function setTool(t: Tool) {
  tool = t;
  document.querySelectorAll<HTMLElement>("[data-tool]").forEach((b) => {
    b.classList.toggle("on", b.dataset.tool === t);
  });
  document.body.classList.toggle("drawing", t === "pen" || t === "highlighter" || t === "lasso");
  document.body.classList.toggle("erasing", t === "eraser");
  if (t === "pen" || t === "highlighter") {
    $<HTMLInputElement>("#width").value = String(width[t]);
    $<HTMLInputElement>("#wval").value = String(width[t]);
  }
  markFav();
}
export function setColor(c: string) {
  color = c;
  document.documentElement.style.setProperty("--cur", c);
  $("#swatches")
    .querySelectorAll<HTMLElement>(".sw")
    .forEach((x) => {
      x.classList.toggle("on", x.title === c);
    });
  markFav();
}
// ---------- favorite pens (saved on the server, shared by all notes) ----------
export let FAVS: Fav[] = [],
  SETTINGS: Settings = {},
  settingsLoaded = false;
const FAV_ICON = {
  pen: '<svg viewBox="0 0 24 24"><path class="ol" d="M16.5 3.5l4 4L9 19l-5 1 1-5z"/><path class="fill" d="M4 20l1.3-4.2 2.9 2.9z"/></svg>',
  highlighter:
    '<svg viewBox="0 0 24 24"><path class="fill" d="M14 3.5l6.5 6.5-7.5 7.5-6.5-6.5z" opacity=".55"/><path class="ol" d="M14 3.5l6.5 6.5-7.5 7.5-6.5-6.5z"/><path class="fill" d="M6.5 11l6.5 6.5-3 1.5-5-5z"/><path class="ol" d="M6.5 11l6.5 6.5-3 1.5-5-5zM5 14l-2 5 4.5-1.5"/></svg>',
};
export const TOOL_ICON = {
  pen: "M15 5l4 4|M4 20l1-5L16 4l4 4L9 19z",
  highlighter: "M9 11l6-6 4 4-6 6|M9 11l-3 4 3 3 4-3|M6 15l-3 4h5",
};
export async function loadSettings() {
  try {
    SETTINGS = (await (await fetch("/api/settings")).json()) as Settings;
  } catch {
    SETTINGS = {};
  }
  settingsLoaded = true;
  FAVS = SETTINGS.favorites || [
    { tool: "pen", color: "#001176", width: 6.8 },
    { tool: "pen", color: "#138416", width: 6.8 },
    { tool: "pen", color: "#d41111", width: 6.8 },
    { tool: "highlighter", color: "#fcf519", width: 34 },
    { tool: "highlighter", color: "#ff9e61", width: 36 },
  ];
  if (SETTINGS.layout) LAYOUT = { ...LAYOUT, ...SETTINGS.layout };
  renderFavs();
  labelToolKeys();
  layoutPanels();
  document.body.classList.add("laid");
  pages.forEach(applyMarkerLook);
}
function saveFavs() {
  SETTINGS.favorites = FAVS.map(({ el, ...x }) => x);
  SETTINGS.layout = LAYOUT;
  void updateSettings({ favorites: SETTINGS.favorites, layout: LAYOUT }).then((ok) => {
    if (!ok) status("could not save favorites");
  });
}
function renderFavs() {
  const box = $("#favs");
  box.replaceChildren();
  FAVS.forEach((f, i) => {
    const b = document.createElement("button");
    b.className = "ib fav " + (f.tool === "highlighter" ? "hl" : "pen");
    b.title = `${f.tool} ${f.color} · width ${f.width}  (key ${i + 1}, right-click removes)`;
    b.style.setProperty("--fc", f.color);
    b.style.setProperty("--fw", Math.max(2, Math.min(7, f.width / (f.tool === "highlighter" ? 5 : 1.6))) + "px");
    b.innerHTML = FAV_ICON[f.tool] + `<i></i><b>${i + 1}</b>`;
    b.onclick = () => useFav(f);
    b.oncontextmenu = (e) => {
      e.preventDefault();
      FAVS.splice(i, 1);
      renderFavs();
      saveFavs();
      status("favorite removed");
    };
    f.el = b;
    box.appendChild(b);
  });
  markFav();
}
export function useFav(f: Fav) {
  width[f.tool] = f.width;
  setTool(f.tool);
  setColor(f.color);
}
export function markFav() {
  for (const f of FAVS)
    if (f.el) f.el.classList.toggle("on", tool === f.tool && color === f.color && width[f.tool] === f.width);
}
export const addFav = () => {
  const t = tool === "highlighter" ? "highlighter" : "pen";
  const f: Fav = { tool: t, color, width: width[t] };
  if (FAVS.some((x) => x.tool === f.tool && x.color === f.color && x.width === f.width)) {
    status("already a favorite");
    return;
  }
  FAVS = [...FAVS, f].slice(-8).map(({ el, ...x }) => x);
  renderFavs();
  saveFavs();
  status("favorite saved");
};
// ---------- settings ----------
// Paper pages: the dot/line template lives in the page image. Samsung draws it over the marker;
// with markerHidesPaper the highlights move above the image, each over a paper-colored copy of
// itself, so the marker covers the dots. (A mask did the same, but Firefox repaints masks on the CPU
// at every zoom step.)
const markerHidesPaper = () => SETTINGS.markerHidesPaper !== false;
export const unsavedPref = () => SETTINGS.unsaved ?? UNSAVED_DEFAULT;
export const writeLike = () => (SETTINGS.writeLike === "concepts" ? "concepts" : "samsung");
export const clearSides = () => SETTINGS.clearSides !== false;
export const clearEnds = () => SETTINGS.clearEnds !== false;
export function applyMarkerLook(pg: Page) {
  if (!pg.gPaper) return;
  const hide = markerHidesPaper();
  pg.div.insertBefore(pg.under, hide ? pg.img.nextSibling : pg.img);
  pg.gPaper.style.display = hide ? "" : "none";
}
export const openSettingsMenu = (e: MouseEvent) => {
  e.stopPropagation();
  const m = $("#zmenu"),
    r = $("#setbtn").getBoundingClientRect();
  m.replaceChildren();
  const b = document.createElement("button");
  b.innerHTML = `<span>${markerHidesPaper() ? "✓ " : ""}Marker hides paper dots</span><kbd>also in export</kbd>`;
  b.title = "Off: Samsung's look, the paper's dots or lines show through highlights";
  b.onclick = () => {
    m.classList.remove("open");
    SETTINGS.markerHidesPaper = !markerHidesPaper();
    pages.forEach(applyMarkerLook);
    void updateSettings({ markerHidesPaper: SETTINGS.markerHidesPaper }).then((ok) => {
      if (!ok) status("could not save settings");
    });
    status(markerHidesPaper() ? "marker hides paper dots" : "paper dots show through the marker");
  };
  m.appendChild(b);
  const w = document.createElement("button");
  w.innerHTML = `<span>${writeLike() === "concepts" ? "✓ " : ""}Write like Concepts</span><kbd>new strokes</kbd>`;
  w.title =
    "On: pressure changes the pen's width by at most 12%. Off: like Samsung Notes, a light touch draws half as wide";
  w.onclick = () => {
    m.classList.remove("open");
    SETTINGS.writeLike = writeLike() === "concepts" ? "samsung" : "concepts";
    void updateSettings({ writeLike: SETTINGS.writeLike }).then((ok) => {
      if (!ok) status("could not save settings");
    });
    status(writeLike() === "concepts" ? "new strokes: write like Concepts" : "new strokes: write like Samsung Notes");
  };
  m.appendChild(w);
  const f = document.createElement("button");
  f.innerHTML = `<span>${penOnly() ? "✓ " : ""}Only the pen draws</span><kbd>this device</kbd>`;
  f.title =
    "On: fingers scroll and zoom, and a resting palm is ignored. Turns on by itself the first time you use a pen, unless you switched it off here.";
  f.onclick = () => {
    m.classList.remove("open");
    setFingerPref(penOnly() ? "draw" : "navigate");
    status(penOnly() ? "only the pen draws; fingers scroll and zoom" : "fingers draw with the drawing tools");
  };
  m.appendChild(f);
  m.appendChild(spreadMenuItem(() => m.classList.remove("open")));
  const fm = document.createElement("button");
  fm.innerHTML = "<span>Focus mode</span><kbd>Shift+D</kbd>";
  fm.title = "Hides the toolbar and the favorites dock; point at or tap their edge to bring them back";
  fm.onclick = () => {
    m.classList.remove("open");
    toggleFocus();
    status("focus mode · Shift+D or the edge brings the toolbar back");
  };
  m.appendChild(fm);
  if (offlineHere.available) {
    const k = document.createElement("button");
    k.innerHTML = `<span>${offlineHere.kept ? "✓ " : ""}Keep offline</span><kbd>this device</kbd>`;
    k.title = "Download this note so it opens without a connection. Logging out removes it.";
    k.onclick = () => {
      m.classList.remove("open");
      void toggleKept();
    };
    m.appendChild(k);
  }
  m.appendChild(document.createElement("hr"));
  const keys = document.createElement("button");
  keys.innerHTML = "<span>Keyboard shortcuts</span><kbd>?</kbd>";
  keys.onclick = () => {
    m.classList.remove("open");
    dispatchEvent(new KeyboardEvent("keydown", { key: "?" }));
  };
  m.appendChild(keys);
  const all = document.createElement("button");
  all.innerHTML = "<span>All settings…</span><kbd>every note</kbd>";
  all.onclick = () => {
    m.classList.remove("open");
    void leave("/settings");
  };
  m.appendChild(all);
  m.classList.add("open");
  placePop(m, r);
};
export function saveLayout() {
  SETTINGS.layout = LAYOUT;
  SETTINGS.favorites = FAVS.map(({ el, ...x }) => x);
  void updateSettings({ layout: LAYOUT, favorites: SETTINGS.favorites });
}
