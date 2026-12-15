// Where pages sit when a note shows two pages side by side (see twopage.ts for the setting itself).
// Pages pair like a printed book: page 1 alone on the right, then 2 and 3, 4 and 5. Printed textbooks put odd
// pages on the right, so their PDFs come out as the printed spreads. One page per row is the default layout.

/** Pages before the first pair: 1 puts page 1 alone on the right, like a cover. */
const LEAD = 1;

let on = false;
/** Whether the note shows two pages per row now. */
export const spreadOn = () => on;
export function setSpread(two: boolean) {
  on = two;
  document.body.classList.toggle("spread", two);
}

/** The column page i takes in two-page rows: 0 left, 1 right. CSS places it there (`.page.right`). */
export const sideOf = (i: number) => (i + LEAD) % 2;
/** The column page i is in now. */
export const colOf = (i: number) => (on ? sideOf(i) : 0);
export const cols = () => (on ? 2 : 1);
const rowOf = (i: number) => (on ? Math.floor((i + LEAD) / 2) : i);
const firstOf = (row: number) => (on ? Math.max(0, 2 * row - LEAD) : row);
/** The pages in page i's row, left to right. */
export function rowPages(i: number, count: number): number[] {
  const first = firstOf(rowOf(i)),
    out = [first];
  for (let k = first + 1; k < count && rowOf(k) === rowOf(i); k++) out.push(k);
  return out;
}
/** The first page of the row `dir` rows away from page i's, within the note. */
export function rowStep(i: number, dir: number, count: number) {
  const last = rowOf(count - 1);
  return firstOf(Math.max(0, Math.min(last, rowOf(i) + dir)));
}

/** The space between pages side by side, in CSS px (`--gap` on #pages). */
export function gap() {
  const root = document.getElementById("pages");
  return root ? parseFloat(getComputedStyle(root).getPropertyValue("--gap")) || 0 : 0;
}
/** How wide a row of pages w px wide is. */
export const rowWidth = (w: number, columns = cols()) => columns * w + (columns - 1) * gap();
/** The page width at which one row fills `free` px. */
export const pageWidthFor = (free: number, columns = cols()) => (free - (columns - 1) * gap()) / columns;
/** The left edge and width of page i's row in client px, from the page's own box. */
export function rowBox(i: number, r: DOMRect) {
  return { left: r.left - colOf(i) * (r.width + gap()), width: rowWidth(r.width) };
}
