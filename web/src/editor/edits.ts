// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $, post } from "../common";
import { placePop } from "./panels";
import { renderPage, renderSelection } from "./render";
import { S, setDirty, snapMode, status } from "./state";
import type { Ink, Selection, SnapMode, Stroke, UndoEntry } from "./types";

export let sel: Selection = { page: -1, ids: new Set() };
export const undoStack: UndoEntry[] = [];
export let redoStack: UndoEntry[] = [];

// ---------- undo ----------
export function snapshot(pi: number) {
  undoStack.push({ pi, data: JSON.stringify(S.INK.pages[pi].strokes) });
  if (undoStack.length > 200) undoStack.shift();
  redoStack = [];
  setDirty(true);
}
export function swap(from: UndoEntry[], to: UndoEntry[]) {
  const e = from.pop();
  if (!e) return;
  if (e.pi < 0) {
    // whole-document step (snap / unsnap)
    to.push({ pi: -1, data: JSON.stringify(S.INK.pages.map((p) => p.strokes)) });
    (JSON.parse(e.data) as Stroke[][]).forEach((st, i) => {
      S.INK.pages[i].strokes = st;
      renderPage(i);
    });
    sel.ids.clear();
    renderSelection();
    setDirty(true);
    return;
  }
  to.push({ pi: e.pi, data: JSON.stringify(S.INK.pages[e.pi].strokes) });
  S.INK.pages[e.pi].strokes = JSON.parse(e.data) as Stroke[];
  sel.ids = new Set([...sel.ids].filter((id) => S.INK.pages[e.pi].strokes.some((s) => s.id === id)));
  renderPage(e.pi);
  setDirty(true);
}

// ---------- edits ----------
export function deleteSelection() {
  if (sel.page < 0 || !sel.ids.size) return;
  snapshot(sel.page);
  S.INK.pages[sel.page].strokes = S.INK.pages[sel.page].strokes.filter((s) => !sel.ids.has(s.id));
  const pi = sel.page;
  sel.ids.clear();
  renderPage(pi);
}
export function moveSelection(dx: number, dy: number) {
  if (sel.page < 0 || !sel.ids.size || (!dx && !dy)) return;
  snapshot(sel.page);
  for (const s of S.INK.pages[sel.page].strokes)
    if (sel.ids.has(s.id)) s.pts = s.pts.map(([x, y, p]) => [x + dx, y + dy, p]);
  renderPage(sel.page);
}
export function applyToSelection(fn: (s: Stroke) => void) {
  if (sel.page < 0 || !sel.ids.size) return false;
  snapshot(sel.page);
  for (const s of S.INK.pages[sel.page].strokes) if (sel.ids.has(s.id)) fn(s);
  renderPage(sel.page);
  return true;
}
export function select(pi: number, ids: string[], add?: boolean) {
  if (!add || sel.page !== pi) sel = { page: pi, ids: new Set() };
  for (const id of ids) sel.ids.add(id);
  renderSelection();
}
export async function save() {
  const r = await post("ink", JSON.stringify(S.INK));
  if (!r.ok) {
    status("save failed");
    return false;
  }
  setDirty(false);
  return true;
}
export const openSnapMenu = (e: MouseEvent) => {
  e.stopPropagation();
  const m = $("#zmenu"),
    r = $("#snap").getBoundingClientRect(),
    cur = snapMode();
  m.replaceChildren();
  for (const [label, val, hint] of [
    ["Off", false, "as drawn"],
    ["Straight lines", "lines", "1 line"],
    ["Smart", "smart", "experimental"],
  ] as [string, SnapMode, string][]) {
    const b = document.createElement("button");
    b.innerHTML = `<span>${cur === val ? "✓ " : ""}${label}</span><kbd>${hint}</kbd>`;
    b.onclick = () => {
      m.classList.remove("open");
      setSnap(val);
    };
    m.appendChild(b);
  }
  m.classList.add("open");
  placePop(m, r);
};
async function setSnap(mode: SnapMode) {
  if (mode === snapMode()) return;
  status("snapping…", true);
  const before = JSON.stringify(S.INK.pages.map((p) => p.strokes));
  let ink = S.INK;
  if (snapMode()) {
    // restore as drawn first
    const r = await post("unsnap", JSON.stringify(ink));
    if (!r.ok) {
      status("snap failed");
      return;
    }
    ink = ((await r.json()) as { ink: Ink }).ink;
  }
  ink.snap = mode;
  let msg = "text snap off: highlights as drawn";
  if (mode) {
    const r = await post("snap?mode=" + mode, JSON.stringify(ink));
    if (!r.ok) {
      status("snap failed");
      return;
    }
    const j = (await r.json()) as { ink: Ink; msg: string };
    ink = j.ink;
    msg = j.msg;
  }
  const j = { ink, msg };
  undoStack.push({ pi: -1, data: before });
  redoStack = [];
  S.INK = j.ink;
  sel.ids.clear();
  S.INK.pages.forEach((_, i) => {
    renderPage(i);
  });
  setDirty(true);
  status(j.msg + " · unsaved");
}
