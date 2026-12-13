// The editor's keyboard layouts, chosen in Settings.
// Standard: tools on their initials (V L P H E), W F T fit width, page and text.
// Home row: every key within reach of resting hands, one key per action, Shift for the bigger or reverse
// version of the same key. The left hand edits: favorite pens on the number row, the tools on Q W E R T in
// toolbar order, Z undo (Shift+Z redo), X delete, C chapters, D the dock (Shift+D focus mode hides the toolbar too). The right hand moves and looks:
// h j k l like the arrow keys (Shift+H/L first and last page), - and = zoom out
// and in, M steps through fit width, page and text, [ and ] go to the previous and next chapter.
import { SETTINGS } from "./tools";
import type { FitMode, Tool } from "./types";

export type KeyScheme = "standard" | "home";
export const keyScheme = (): KeyScheme => (SETTINGS.keys === "home" ? "home" : "standard");

const TOOL_KEYS: Record<KeyScheme, Record<Tool, string>> = {
  standard: { select: "v", lasso: "l", pen: "p", highlighter: "h", eraser: "e" },
  home: { select: "q", lasso: "w", pen: "e", highlighter: "r", eraser: "t" },
};
export const HOME_ARROWS: Record<string, string> = { h: "arrowleft", j: "arrowdown", k: "arrowup", l: "arrowright" };

export function toolForKey(k: string): Tool | undefined {
  const hit = (Object.entries(TOOL_KEYS[keyScheme()]) as [Tool, string][]).find(([, key]) => key === k);
  return hit?.[0];
}
/** The key of a fit mode, as menus show it. */
export const fitKey = (mode: FitMode) => (keyScheme() === "home" ? "M" : { width: "W", page: "F", text: "T" }[mode]);

/** Puts the current layout's keys into the tool buttons' tooltips: "Pen (P)" becomes "Pen (E)" on the home row. */
export function labelToolKeys() {
  for (const b of document.querySelectorAll<HTMLElement>("[data-tool]")) {
    b.dataset.title ??= b.title;
    const key = TOOL_KEYS[keyScheme()][b.dataset.tool as Tool].toUpperCase();
    b.title = b.dataset.title.replace(/\([A-Z]\)/, `(${key})`);
  }
}

const TOOL_NAMES: [Tool, string][] = [
  ["select", "Select and move"],
  ["lasso", "Lasso select"],
  ["pen", "Pen"],
  ["highlighter", "Highlighter"],
  ["eraser", "Stroke eraser"],
];
type Sheet = [string, [string, string][]][];
/** Every command and its keys in the current layout, grouped like a menu bar. */
export function keySheet(): Sheet {
  const home = keyScheme() === "home";
  const tools = TOOL_KEYS[keyScheme()];
  return [
    [
      "Tools",
      [...TOOL_NAMES.map((t): [string, string] => [t[1], tools[t[0]].toUpperCase()]), ["Favorite pens", "1 – 8"]],
    ],
    [
      "Edit",
      [
        ["Undo", home ? "Z or Ctrl+Z" : "Ctrl+Z"],
        ["Redo", home ? "Shift+Z or Ctrl+Shift+Z" : "Ctrl+Shift+Z or Ctrl+Y"],
        ["Delete the selection", home ? "X or Del" : "Del"],
        ["Move the selection (Shift: 10×)", home ? "H J K L or arrows" : "Arrows"],
        ["Select everything on the page", "Ctrl+A"],
        ["Clear the selection", "Esc"],
        ["Save", "Ctrl+S"],
      ],
    ],
    [
      "Go",
      home
        ? [
            ["Previous or next page", "H L"],
            ["First or last page", "Shift+H Shift+L"],
            ["Scroll", "J K"],
            ["Previous or next chapter", "[ ]"],
            ["Find in text", "Ctrl+F"],
            ["Next or previous hit", "Enter Shift+Enter or F3"],
          ]
        : [
            ["Previous or next page", "← → or PgUp PgDn"],
            ["Previous or next chapter", "[ ]"],
            ["Find in text", "Ctrl+F"],
            ["Next or previous hit", "Enter Shift+Enter or F3"],
          ],
    ],
    [
      "View",
      [
        ["Zoom out or in", "− ="],
        ...(home
          ? ([["Fit width, page, text in turn", "M"]] as [string, string][])
          : ([
              ["Fit width", "W"],
              ["Fit page", "F"],
              ["Fit text", "T"],
            ] as [string, string][])),
        ["Chapters list", "C"],
        ["Favorite pens dock", "D"],
        ["Focus: hide toolbar and dock", "Shift+D"],
        ["This list", "?"],
      ],
    ],
  ];
}
