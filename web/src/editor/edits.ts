// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $, post } from "../common";
import { imagesOf } from "./geometry";
import { loadAll, markDirty, saved, saveRequest } from "./inkload";
import { rememberSaved } from "./keep";
import { placePop } from "./panels";
import { renderPage, renderSelection } from "./render";
import { dirty, edits, S, setDirty, snapMode, status } from "./state";
import type { Ink, PlacedImage, Selection, SnapMode, Stroke, UndoEntry } from "./types";

export let sel: Selection = { page: -1, ids: new Set() };
export const undoStack: UndoEntry[] = [];
export let redoStack: UndoEntry[] = [];

// ---------- undo ----------
// one page's undo state: its strokes and its images
const pageState = (pi: number) => JSON.stringify({ strokes: S.INK.pages[pi].strokes, images: imagesOf(pi) });
export function restorePage(pi: number, data: string) {
  const st = JSON.parse(data) as { strokes: Stroke[]; images: PlacedImage[] };
  S.INK.pages[pi].strokes = st.strokes;
  if (st.images.length || S.INK.pages[pi].images) S.INK.pages[pi].images = st.images;
}
export function snapshot(pi: number) {
  record({ pi, data: pageState(pi) });
}
/** The undo step for a pen stroke just added to page pi. snapshot() copies the whole page, which took 20 to 60 ms
 * on pages of 1,000 strokes in desktop Chromium, at every pen-up, just as the next stroke starts. Highlighters
 * still take a snapshot: text snap may replace them with other strokes after the fact. */
export function recordAdd(pi: number, s: Stroke) {
  record({ pi, add: s });
}
function record(e: UndoEntry) {
  markDirty(e.pi);
  undoStack.push(e);
  if (undoStack.length > 200) undoStack.shift();
  redoStack = [];
  setDirty(true);
}
export function swap(from: UndoEntry[], to: UndoEntry[]) {
  const e = from.pop();
  if (!e) return;
  markDirty(e.pi);
  if (e.pi < 0 && "data" in e) {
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
  if ("add" in e) {
    // later steps are undone already, but may have put copies in place of the objects: find the stroke by id
    const list = S.INK.pages[e.pi].strokes,
      at = list.findIndex((s) => s.id === e.add.id);
    if (at >= 0) to.push({ pi: e.pi, readd: list.splice(at, 1)[0], at });
  } else if ("readd" in e) {
    const list = S.INK.pages[e.pi].strokes;
    list.splice(Math.min(e.at, list.length), 0, e.readd);
    to.push({ pi: e.pi, add: e.readd });
  } else {
    to.push({ pi: e.pi, data: pageState(e.pi) });
    restorePage(e.pi, e.data);
  }
  const ids = new Set([...S.INK.pages[e.pi].strokes, ...imagesOf(e.pi)].map((x) => x.id));
  sel.ids = new Set([...sel.ids].filter((id) => ids.has(id)));
  renderPage(e.pi);
  setDirty(true);
}

// ---------- edits ----------
export function deleteSelection() {
  if (sel.page < 0 || !sel.ids.size) return;
  snapshot(sel.page);
  S.INK.pages[sel.page].strokes = S.INK.pages[sel.page].strokes.filter((s) => !sel.ids.has(s.id));
  if (S.INK.pages[sel.page].images)
    S.INK.pages[sel.page].images = imagesOf(sel.page).filter((im) => !sel.ids.has(im.id));
  const pi = sel.page;
  sel.ids.clear();
  renderPage(pi);
}
export function moveSelection(dx: number, dy: number) {
  if (sel.page < 0 || !sel.ids.size || (!dx && !dy)) return;
  snapshot(sel.page);
  for (const s of S.INK.pages[sel.page].strokes)
    if (sel.ids.has(s.id)) s.pts = s.pts.map(([x, y, p]) => [x + dx, y + dy, p]);
  for (const im of imagesOf(sel.page))
    if (sel.ids.has(im.id)) im.bbox = im.bbox.map((v, k) => +(v + (k % 2 ? dy : dx)).toFixed(2));
  renderPage(sel.page);
}
export function applyToSelection(fn: (s: Stroke) => void) {
  // color and width: strokes only
  const hit = sel.page < 0 ? [] : S.INK.pages[sel.page].strokes.filter((s) => sel.ids.has(s.id));
  if (!hit.length) return false;
  snapshot(sel.page);
  hit.forEach(fn);
  renderPage(sel.page);
  return true;
}
/** The image that is the whole selection, if one is: it gets resize handles. */
export function soleImage() {
  if (sel.page < 0 || sel.ids.size !== 1) return null;
  const [id] = sel.ids;
  return imagesOf(sel.page).find((im) => im.id === id) || null;
}
export function select(pi: number, ids: string[], add?: boolean) {
  if (!add || sel.page !== pi) sel = { page: pi, ids: new Set() };
  for (const id of ids) sel.ids.add(id);
  renderSelection();
}
// One save at a time: two requests in flight could land in either order, and the older body would win.
let queue: Promise<boolean> = Promise.resolve(true);
export let saving = false;
// A page read may reach the server after our save, before the new version reaches us.
export const pendingSave = () => queue;
export let lastSaveFailed = false; // the server didn't take the latest save: nothing is known to reach it
export function save(): Promise<boolean> {
  queue = queue.then(saveNow);
  return queue;
}

// The server takes a save only over the version our ink came from (meta.version), so a copy that fell behind,
// one kept on this device for offline reading or a second device, never silently overwrites newer ink.
let reloadAfterSave = false;
let conflict: string | null = null; // the server's version, when it refused ours
const CONFLICT = "changed elsewhere: not saved · Save replaces edited pages, reload drops your changes";
/** The Save button and Ctrl+S: after a conflict, asks whether to overwrite the server's newer ink. */
export async function saveExplicit() {
  if (conflict !== null) {
    if (
      !confirm(
        "This note changed elsewhere. Replace the pages you edited and reload the note? Changes made elsewhere on those pages will be lost.",
      )
    )
      return;
    reloadAfterSave = true;
    S.META.version = conflict;
    conflict = null;
  }
  await save();
}

async function saveNow() {
  if (conflict !== null) {
    status(CONFLICT, true);
    return false;
  }
  if (!dirty) {
    status("saved"); // nothing new, or an earlier queued save already sent it
    return true;
  }
  const at = edits;
  saving = true;
  try {
    const request = saveRequest();
    const r = await fetch("ink/pages", request);
    if (r.status === 409) {
      conflict = ((await r.json()) as { version: string }).version;
      lastSaveFailed = true;
      status(CONFLICT, true);
      return false;
    }
    if (!r.ok) throw new Error(String(r.status));
    S.META.version = ((await r.json()) as { version?: string }).version;
    await rememberSaved(request.body, request.headers["If-Match"]).catch(() => {});
  } catch {
    lastSaveFailed = true;
    status(navigator.onLine ? "save failed" : "offline · not saved yet", !navigator.onLine);
    return false;
  } finally {
    saving = false;
  }
  lastSaveFailed = false;
  if (at === edits) {
    saved();
    setDirty(false);
    if (reloadAfterSave) location.reload();
  } // else a newer edit is still unsaved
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
  try {
    await loadAll();
  } catch {
    status("snap failed: couldn't load the whole note");
    return;
  }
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
  markDirty(-1);
  S.INK = j.ink;
  sel.ids.clear();
  S.INK.pages.forEach((_, i) => {
    renderPage(i);
  });
  setDirty(true);
  status(j.msg + " · unsaved");
}
