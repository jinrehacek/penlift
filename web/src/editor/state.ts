// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// Shared state and small helpers every part of the editor uses.
// State that only one module writes lives in that module as an exported `let` (imports see its current
// value); the loaded note, which init() and text snap both replace, lives on S.
import { $ } from "../common";
import { CH, tocCounts } from "./chapters";
import { redoStack, sel, undoStack } from "./edits";
import type { Ink, Meta, Page } from "./types";
import { scheduleAutosave } from "./unsaved";

export const NS = "http://www.w3.org/2000/svg";
export const PEN_GAIN = 0.45,
  PRESSURE_MIX = 0.5,
  CONCEPTS_RANGE = 0.12,
  HL_CORNER = 0.18,
  HL_EXTEND = 0.25;
export const FOUNTAIN_OUTLINE_STEP = 0.5;
/** Width factor of a pen stroke drawn here, at pressure p. "Write like Samsung Notes" is the fit to Samsung's PDF
 * export. "Write like Concepts" is concepts-viewer's rule: at most 12% either side of the Samsung rule's width at
 * half pressure, so a typical stroke keeps its weight. Concepts strokes store the factors in `wf`. */
export function penFactor(p: number, concepts: boolean) {
  if (!concepts) return PEN_GAIN * (1 - PRESSURE_MIX + PRESSURE_MIX * p);
  return PEN_GAIN * (1 - PRESSURE_MIX / 2) * (1 + CONCEPTS_RANGE * (2 * Math.min(p, 1) - 1));
}
/** "Write like Concepts" also smooths like concepts-viewer (streamline 0.3): each saved point goes this far from the
 * previous one toward the pen, which takes out jitter and trails the pen by about a third of a report's step. The
 * stroke still ends where the pen lifted. `?smooth=0` in the editor URL turns it off, to compare. */
export const STREAMLINE = new URLSearchParams(location.search).get("smooth") === "0" ? 1 : 0.15 + (1 - 0.3) * 0.85;
export const HL_TURN_EXTEND = 0.4;
export const DEFAULT_COLORS = [
  "#001176",
  "#000e62",
  "#138416",
  "#d41111",
  "#e3620e",
  "#000000",
  "#ff9e61",
  "#fcf519",
  "#9eff66",
  "#ffb3fc",
];
/** ink json, meta (sizes), page width units: undefined until init() loads the note */
export const S = {} as { INK: Ink; META: Meta; PW: number };
export const pages: Page[] = []; // {div, svg, gHl, gImg, gPen, gUi, h}
export const width: Record<string, number> = { pen: 6.8, highlighter: 36 };
export let dirty = false;
/** Counts edits, so a save that returns after a newer edit doesn't mark that edit as saved. */
export let edits = 0;
export const el = <K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, unknown> = {},
  parent?: Element | null,
): SVGElementTagNameMap[K] => {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, String(attrs[k]));
  if (parent) parent.appendChild(e);
  return e;
};
let statusTimer = 0;
export const status = (t: string, sticky = false) => {
  const e = $("#status");
  e.textContent = t;
  e.classList.toggle("dirty", dirty);
  clearTimeout(statusTimer);
  if (!sticky && !dirty)
    statusTimer = setTimeout(() => {
      e.textContent = "";
    }, 2500);
};
export function refreshButtons() {
  $<HTMLButtonElement>("#undo").disabled = !undoStack.length;
  $<HTMLButtonElement>("#redo").disabled = !redoStack.length;
  $<HTMLButtonElement>("#del").disabled = !sel.ids.size;
  const mode = snapMode();
  $("#snap").classList.toggle("on", !!mode);
  $("#snap").title =
    "Text snap: " +
    (({ lines: "straight lines", smart: "smart (experimental)" } as Record<string, string>)[mode as string] || "off");
}
export const setDirty = (d: boolean) => {
  dirty = d;
  if (d) {
    edits++;
    scheduleAutosave();
  }
  status(d ? "unsaved changes" : "saved");
  refreshButtons();
  if (CH.length) tocCounts();
};
// text snap modes: off | "lines" (straight single-line highlights) | "smart" (also scribbles over
// formulas and blocks of text, experimental). Switching mode unsnaps, then snaps with the new mode.
export const snapMode = () => (S.INK && S.INK.snap === true ? "lines" : (S.INK && S.INK.snap) || false);
