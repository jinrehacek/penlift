// "Two pages side by side": an opt-in layout for one note in this browser, like the reading place. A window too
// narrow for two readable pages shows one page and keeps the setting, so a wider window brings the pair back.
import { SIDES } from "./panels";
import { cols, pageWidthFor, rowBox, rowPages, rowStep, rowWidth, setSpread, spreadOn } from "./spread";
import { pages, status } from "./state";
import type { Anchor, Page } from "./types";
import { anchorAt, freeWidth, zoom, zoomMode, zoomTo } from "./zoom";

/** Narrower pages than this don't fit two to a row; most phones and tablets held upright show one page. */
export const SPREAD_MIN_PAGE = 420;
const key = () => `spread:${location.pathname}`;
let wanted = false;
try {
  wanted = localStorage.getItem(key()) === "1";
} catch {}
export const spreadWanted = () => wanted;
const roomForTwo = () => pageWidthFor(freeWidth(), 2) >= SPREAD_MIN_PAGE;

/** The zoom before two pages switched to fit page, restored when the note goes back to one page. */
let before: number | null = null;
/** The place the last switch kept. A pair is read from its left page, so a tablet turned there and back would end a
 * page early; while that place is still where the switch put it, the next switch keeps it. */
let kept: Anchor | null = null;
const stillThere = (a: Anchor) => {
  const r = a.pg.div.getBoundingClientRect();
  return Math.abs(r.top + a.fy * r.height - a.cy) < 2;
};

/** The reader's place, to hold through a change of layout: the point a third down the view, as the page box counts
 * it (the top line can fall between rows), or the place the last switch kept while it is still there. */
export function placeNow(): Anchor | null {
  if (!pages.length) return null;
  return kept && stillThere(kept) ? kept : readingAt(innerHeight / 3);
}

/** Shows one or two pages per row as the setting and the window allow, keeping the reader's place, or `place` when
 * the caller took it before changing the layout itself. Returns false when the layout stays as it was. */
export function applySpread(place?: Anchor | null): boolean {
  const two = wanted && roomForTwo();
  if (two === spreadOn()) return false;
  const at = place === undefined ? placeNow() : place;
  setSpread(two);
  if (two && !zoomMode && rowWidth(zoom) > freeWidth()) {
    // the opening 100% would cut the pair off at the side: show the whole pair instead
    before = zoom;
    void zoomTo("page");
  } else if (!two && before !== null && zoomMode === "page") void zoomTo(before);
  else if (zoomMode) void zoomTo(zoomMode);
  if (!two) before = null;
  if (at) {
    reveal(at.pg, at.fy, at.cy);
    kept = at;
  }
  return true;
}

/** Scrolls so the point `fy` down page pg sits at client y `y`, and with two pages, the page is in view sideways. */
export function reveal(pg: Page, fy: number, y: number) {
  const r = pg.div.getBoundingClientRect();
  let dx = 0;
  if (spreadOn()) {
    const left = SIDES.left,
      right = document.documentElement.clientWidth - SIDES.right;
    if (r.left < left || r.width > right - left) dx = r.left - left;
    else if (r.right > right) dx = r.right - right;
  }
  scrollBy(dx, r.top + fy * r.height - y);
}

/** Whether page i's row of two fits across the view, so the reader sees both pages without scrolling sideways. */
const pairInView = (i: number) =>
  cols() > 1 &&
  rowBox(i, pages[i].div.getBoundingClientRect()).width <=
    document.documentElement.clientWidth - SIDES.left - SIDES.right;

/** Where the reader is at client y: the page and the point on it. A pair in view is read left page first, so the
 * left page holds the line wherever the pointer column falls, unless the line is already below that page. */
export function readingAt(y: number): Anchor {
  const a = anchorAt(innerWidth / 2, y),
    first = rowPages(a.pg.i, pages.length)[0];
  if (first === a.pg.i || !pairInView(a.pg.i)) return a;
  const pg = pages[first],
    r = pg.div.getBoundingClientRect();
  if (y > r.bottom) return a;
  return { pg, fx: (a.cx - r.left) / r.width, fy: (y - r.top) / r.height, cx: a.cx, cy: y };
}

/** The page a page turn from page i goes to: the next row when the whole row is in view, else the next page. */
export function turnTarget(i: number, dir: number) {
  if (pairInView(i)) return rowStep(i, dir, pages.length);
  return Math.max(0, Math.min(pages.length - 1, i + dir));
}

/** The settings menu item. */
export function spreadMenuItem(close: () => void) {
  const b = document.createElement("button");
  b.innerHTML = `<span>${wanted ? "✓ " : ""}Two pages side by side</span><kbd>this note</kbd>`;
  b.title = "Pages pair like a printed book: page 1 alone, then 2 and 3. A narrow window shows one page.";
  b.onclick = () => {
    close();
    wanted = !wanted;
    try {
      if (wanted) localStorage.setItem(key(), "1");
      else localStorage.removeItem(key());
    } catch {}
    applySpread();
    status(!wanted ? "one page at a time" : spreadOn() ? "two pages side by side" : "two pages need a wider window");
  };
  return b;
}
