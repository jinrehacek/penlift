// Find in the note's PDF text: Ctrl+F opens a bar with the hits as a list; the hits are marked on the pages.
// The server searches (see src/find.py): the browser never holds the whole text of a 1,500-page book.
import { $ } from "../common";
import { dirty, el, pages, S, status } from "./state";

type Hit = { page: number; rects: number[][]; before: string; match: string; after: string };

const DEBOUNCE_MS = 250;
const SLOW_MS = 1500;
const SLOW_TEXT = "reading the text for search…";
let hits: Hit[] = [];
let cur = -1;
let asked = ""; // the query the hits belong to
let timer = 0;
let seq = 0; // a newer query wins over an older reply that arrives late
let busy = false; // a search is in flight
let queued: string | null = null; // the query to send when it returns

const bar = () => $("#find");
const input = () => $<HTMLInputElement>("#findq");

export const findOpen = () => !bar().hidden;

export function openFind() {
  bar().hidden = false;
  $("#findbtn").classList.add("on");
  input().focus();
  input().select();
}

export function closeFind() {
  bar().hidden = true;
  $("#findbtn").classList.remove("on");
  clearTimeout(timer);
  seq++;
  queued = null;
  hits = [];
  cur = -1;
  asked = "";
  mark();
  input().blur();
}

export const toggleFind = () => (findOpen() ? closeFind() : openFind());

function run(q: string) {
  ++seq;
  asked = q;
  queued = null;
  if (!q) {
    show([], false);
    return;
  }
  $("#findcount").textContent = "…";
  // one search at a time: the server answers each, even after the browser stops waiting, and the first search
  // of a long book takes a server thread for most of a minute. The newest query waits for the reply instead.
  if (busy) queued = q;
  else send(q);
}

async function send(q: string) {
  const mine = seq;
  busy = true;
  // the first search of a note reads all its text, which takes a while for a long book
  const slow = window.setTimeout(() => mine === seq && status(SLOW_TEXT, true), SLOW_MS);
  let r: { hits: Hit[]; more: boolean } | null = null;
  let failed = "";
  try {
    const res = await fetch(`find?q=${encodeURIComponent(q)}`);
    if (res.ok) r = await res.json();
    else failed = res.status === 400 ? "too long" : "failed";
  } catch {
    failed = "offline";
  } finally {
    busy = false;
    clearTimeout(slow);
    if ($("#status").textContent === SLOW_TEXT) status(dirty ? "unsaved changes" : "");
  }
  if (queued !== null) {
    const next = queued;
    queued = null;
    send(next);
  } else if (mine === seq) {
    if (r) show(r.hits, r.more);
    else $("#findcount").textContent = failed;
  }
}

function show(found: Hit[], more: boolean) {
  hits = found;
  // start at the first hit at or after the page in view
  const here = pages.findIndex((p) => p.div.getBoundingClientRect().bottom > innerHeight / 3);
  cur = hits.length
    ? Math.max(
        0,
        hits.findIndex((h) => h.page >= here),
      )
    : -1;
  const list = $("#findlist");
  list.replaceChildren();
  hits.forEach((h, i) => {
    const row = document.createElement("button");
    row.className = "hit";
    const pg = document.createElement("span");
    pg.className = "pg";
    pg.textContent = String(h.page + 1);
    const t = document.createElement("span");
    t.className = "t";
    const b = document.createElement("b");
    b.textContent = h.match;
    t.append(h.before ? `…${h.before} ` : "", b, h.after ? ` ${h.after}…` : "");
    row.append(t, pg);
    row.onclick = () => go(i);
    list.appendChild(row);
  });
  if (more) {
    const note = document.createElement("div");
    note.className = "more";
    note.textContent = `Showing the first ${hits.length}. Type more words to narrow it down.`;
    list.appendChild(note);
  }
  mark();
  count(more);
  if (cur >= 0) go(cur);
}

function count(more = false) {
  $("#findcount").textContent = !asked ? "" : hits.length ? `${cur + 1} / ${hits.length}${more ? "+" : ""}` : "none";
}

/** Draws every hit on its page, the current one stronger, under the ink. */
function mark() {
  for (const pg of pages) pg.svg.querySelector("g.find")?.remove();
  const by = new Map<number, Hit[]>();
  for (const h of hits) by.set(h.page, [...(by.get(h.page) || []), h]);
  for (const [p, list] of by) {
    const pg = pages[p];
    if (!pg) continue;
    const k = S.PW / pg.wpt; // PDF points to page units
    const g = el("g", { class: "find" });
    pg.svg.prepend(g); // over the page image, which may be opaque, and under the ink
    for (const h of list)
      for (const [x0, y0, x1, y1] of h.rects)
        el(
          "rect",
          {
            x: x0 * k - 1,
            y: y0 * k - 1,
            width: (x1 - x0) * k + 2,
            height: (y1 - y0) * k + 2,
            rx: 2,
            class: hits.indexOf(h) === cur ? "cur" : "",
          },
          g,
        );
  }
}

/** Makes hit i the current one and scrolls it to a third of the way down the view. */
function go(i: number) {
  if (!hits.length) return;
  cur = (i + hits.length) % hits.length;
  const h = hits[cur],
    pg = pages[h.page];
  if (!pg) return;
  mark();
  count();
  const rows = $("#findlist").children;
  for (let j = 0; j < hits.length; j++) rows[j].classList.toggle("cur", j === cur);
  rows[cur].scrollIntoView({ block: "nearest" });
  const k = S.PW / pg.wpt,
    r = pg.div.getBoundingClientRect(),
    s = r.width / S.PW; // page units to screen pixels
  const [x0, y0, x1] = h.rects[0];
  const y = r.top + y0 * k * s,
    xl = r.left + x0 * k * s,
    xr = r.left + x1 * k * s;
  const dx = xl < 0 ? xl - 40 : xr > innerWidth ? xr - innerWidth + 40 : 0;
  scrollBy(dx, y - innerHeight / 3);
}

export function bindFind() {
  const q = input();
  q.oninput = () => {
    clearTimeout(timer);
    timer = window.setTimeout(() => run(q.value.trim()), DEBOUNCE_MS);
  };
  q.onkeydown = (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      closeFind();
    } else if (e.key === "Enter") {
      e.preventDefault();
      // Enter right after typing searches at once instead of waiting out the debounce
      if (q.value.trim() !== asked) {
        clearTimeout(timer);
        run(q.value.trim());
      } else go(cur + (e.shiftKey ? -1 : 1));
    }
  };
  $("#findprev").onclick = () => go(cur - 1);
  $("#findnext").onclick = () => go(cur + 1);
  $("#findclose").onclick = closeFind;
  $("#findbtn").onclick = toggleFind;
}

/** F3 and Shift+F3, and Ctrl+G, step through the hits while the bar is open, even with the field unfocused. */
export function findStep(back: boolean) {
  if (findOpen()) go(cur + (back ? -1 : 1));
}
