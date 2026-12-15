// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
import { $, post } from "../common";
import { save } from "./edits";
import { bbox } from "./geometry";
import { isLoaded, SUMMARY } from "./inkload";
import { layoutPanels, OCC } from "./panels";
import { dirty, pages, S, status } from "./state";
import { readingAt, reveal, turnTarget } from "./twopage";
import type { Chapter } from "./types";

// ---------- chapters sidebar ----------
export let CH: Chapter[] = [];
const EXPORT_ICON = '<svg viewBox="0 0 24 24"><path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/></svg>';
export async function initToc() {
  try {
    CH = (await (await fetch("chapters")).json()) as Chapter[];
  } catch {
    CH = [];
  }
  const list = $("#toc .list");
  list.replaceChildren();
  $("#tocbtn").hidden = !CH.length; // no bookmarks: no chapters button, no sidebar
  if (!CH.length) {
    document.body.classList.remove("toc-open");
    return;
  }
  for (const c of CH) {
    const row = document.createElement("div");
    row.className = "row l" + Math.min(c.level, 3);
    row.style.paddingLeft = 6 + 12 * c.level + "px";
    row.title = c.path;
    row.innerHTML =
      `<span class="t"></span><span class="pg">${c.page + 1}</span><span class="n"></span>` +
      `<button class="ex" title="Export this chapter as PDF">${EXPORT_ICON}</button>`;
    row.querySelector(".t")!.textContent = c.title;
    row.onclick = () => goTo(c);
    row.querySelector<HTMLButtonElement>(".ex")!.onclick = (e) => {
      e.stopPropagation();
      exportPdf(c);
    };
    c.row = row;
    list.appendChild(row);
  }
  tocCounts();
  try {
    if (localStorage.getItem("toc") === "1") document.body.classList.add("toc-open");
  } catch {}
  layoutPanels();
}
export function tocCounts() {
  // a stroke belongs to the chapter whose heading is the last one above the stroke's top edge
  const pos: number[] = [];
  S.INK.pages.forEach((p, i) => {
    if (isLoaded(i)) for (const s of p.strokes) pos.push(i + bbox(s)[1] / pages[i].h);
    else for (const y of SUMMARY.tops[i] || []) pos.push(i + y / pages[i].h);
  });
  CH.forEach((c, k) => {
    const start = c.page + (c.y || 0);
    const nx = CH.slice(k + 1).find((d) => d.level <= c.level);
    const end = nx ? nx.page + (nx.y || 0) : Infinity;
    let n = 0;
    for (const v of pos) if (v >= start && v < end) n++;
    const b = c.row && c.row.querySelector<HTMLElement>(".n");
    if (b) {
      b.textContent = String(n);
      b.classList.toggle("zero", !n);
      b.title = n + " strokes";
    }
  });
}
// previous / next page: snap the page top just under the panels; two pages side by side turn together
export function goPage(dir: number) {
  const a = readingAt(OCC.top + 30),
    i = pages.indexOf(a.pg);
  const r = a.pg.div.getBoundingClientRect();
  // if the current page's top is above the view, "previous" first returns to its top
  const target = dir < 0 && r.top < OCC.top - 4 ? i : turnTarget(i, dir);
  reveal(pages[target], 0, OCC.top + 4);
}
export function goToPage(i: number) {
  reveal(pages[Math.max(0, Math.min(pages.length - 1, i))], 0, OCC.top + 4);
}
// The chapter last jumped to, while the view stays where the jump left it. Beside another page, a heading at the
// top of the view can sit on the right page, which the reading line doesn't count as reached.
let jumped: { k: number; x: number; y: number } | null = null;
function goTo(c: Chapter) {
  reveal(pages[c.page], c.y || 0, OCC.top + 16);
  jumped = { k: CH.indexOf(c), x: scrollX, y: scrollY };
}
const stillJumped = () => (jumped && jumped.x === scrollX && jumped.y === scrollY ? jumped.k : null);
/** The chapter the reader is in: the last heading above a line near the top of the view. */
function currentChapter() {
  const k = stillJumped();
  if (k !== null) return k;
  const a = readingAt(OCC.top + 30),
    at = pages.indexOf(a.pg) + a.fy;
  let cur = -1;
  CH.forEach((c, i) => {
    if (c.page + (c.y || 0) <= at + 0.001) cur = i;
  });
  return cur;
}
export function goChapter(dir: number) {
  if (!CH.length) return;
  const i = currentChapter();
  const c = CH[Math.max(0, Math.min(CH.length - 1, dir > 0 ? i + 1 : i - 1))];
  goTo(c);
}
export function tocCurrent() {
  if (!CH.length) return;
  const a = readingAt(90),
    at = pages.indexOf(a.pg) + a.fy,
    k = stillJumped();
  let cur: Chapter | null = k === null ? null : CH[k];
  if (k === null) for (const c of CH) if (c.page + (c.y || 0) <= at + 0.001) cur = c;
  for (const c of CH) c.row!.classList.toggle("cur", c === cur);
  if (cur && document.body.classList.contains("toc-open")) cur.row!.scrollIntoView({ block: "nearest" });
}
export function toggleToc() {
  if (!CH.length) return;
  const on = document.body.classList.toggle("toc-open");
  $("#tocbtn").classList.toggle("on", on);
  try {
    localStorage.setItem("toc", on ? "1" : "0");
  } catch {}
  layoutPanels(); // the list may sit beside the page, which then moves over
  tocCurrent();
}
export async function exportPdf(chapter: Chapter | null) {
  if (dirty && !(await save())) return;
  status(chapter ? `exporting “${chapter.title}”…` : "exporting…", true);
  const r = await post("export", JSON.stringify({ chapter: chapter ? chapter.index : null }));
  if (!r.ok) {
    status("export failed", true);
    return;
  }
  const j = (await r.json()) as { download?: boolean; url: string; name: string; pdf: string };
  if (j.download) {
    const a = document.createElement("a");
    a.href = j.url;
    a.download = j.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    status("downloaded " + j.name);
  } else status("exported → " + j.pdf, true);
}
