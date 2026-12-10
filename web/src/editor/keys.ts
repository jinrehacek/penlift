// The editor's keyboard layouts, chosen in Settings. Standard: tools on their initials (V L P H E).
// Vi: h j k l act as the arrow keys, and the tools sit on Q W E R T in toolbar order, under the left hand;
// fit width and fit text, which use W and T in the standard layout, move to Shift+W and Shift+T.
import { SETTINGS } from "./tools";
import type { Tool } from "./types";

export type KeyScheme = "standard" | "vi";
export const keyScheme = (): KeyScheme => (SETTINGS.keys === "vi" ? "vi" : "standard");

const TOOL_KEYS: Record<KeyScheme, Record<Tool, string>> = {
  standard: { select: "v", lasso: "l", pen: "p", highlighter: "h", eraser: "e" },
  vi: { select: "q", lasso: "w", pen: "e", highlighter: "r", eraser: "t" },
};
// keys every layout also takes, where they don't clash
const ALIASES: Record<KeyScheme, Record<string, Tool>> = { standard: {}, vi: { v: "select", p: "pen" } };
export const VI_ARROWS: Record<string, string> = { h: "arrowleft", j: "arrowdown", k: "arrowup", l: "arrowright" };

export function toolForKey(k: string): Tool | undefined {
  const s = keyScheme();
  const hit = (Object.entries(TOOL_KEYS[s]) as [Tool, string][]).find(([, key]) => key === k);
  return hit ? hit[0] : ALIASES[s][k];
}
/** The key that fits width or text, as the zoom menu shows it. */
export const fitKey = (k: "W" | "T") => (keyScheme() === "vi" ? "Shift+" + k : k);
/** Whether a press of w or t means a fit-zoom (and not a tool) in the current layout. */
export const isFitKey = (shift: boolean) => keyScheme() !== "vi" || shift;

/** Puts the current layout's keys into the tool buttons' tooltips: "Pen (P)" becomes "Pen (E)" in vi. */
export function labelToolKeys() {
  for (const b of document.querySelectorAll<HTMLElement>("[data-tool]")) {
    b.dataset.title ??= b.title;
    const key = TOOL_KEYS[keyScheme()][b.dataset.tool as Tool].toUpperCase();
    b.title = b.dataset.title.replace(/\([A-Z]\)/, `(${key})`);
  }
}
