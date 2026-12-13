// The loading screen in editor.html: it covers the editor from the first paint until the first page in view has
// drawn its background, or turns into an error with a way out when the note can't load. CSS keeps its animation
// hidden for the first 200 ms, so a fast open shows only the background color.
import { $ } from "../common";
import { S } from "./state";
import type { Page } from "./types";

const screen = () => document.getElementById("loading");

/** The note's name, once its meta has arrived. */
export function loadingName(name: string) {
  const s = screen();
  if (s) $(".ld-name", s).textContent = name;
}

const painted = new Set<Page>();
const inView = (pg: Page) => {
  const r = pg.div.getBoundingClientRect();
  return r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
};

/** A page finished drawing (or failed to). The screen goes once a page in view has. */
export function pagePainted(pg: Page) {
  if (!screen()) return;
  painted.add(pg);
  recheck();
}

// The view can still scroll under the screen, onto a page that drew earlier while out of view: check those again.
addEventListener("scroll", recheck, { passive: true });
addEventListener("resize", recheck);

function recheck() {
  const s = screen();
  if (!s || s.classList.contains("failed") || s.classList.contains("done")) return;
  if (![...painted].some(inView)) return;
  removeEventListener("scroll", recheck);
  removeEventListener("resize", recheck);
  painted.clear();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) s.remove();
  else {
    s.classList.add("done"); // fades out over the page; removed so the loop stops animating
    setTimeout(() => s.remove(), 200);
  }
}

/** The note or its PDF couldn't load: the screen says so instead of waiting forever. */
export function loadFailed() {
  const s = screen();
  if (!s || s.classList.contains("done")) return; // already open: the status line tells of later failures
  s.classList.add("failed");
  s.setAttribute("role", "alert");
  if (!navigator.onLine) $(".ld-why", s).textContent = "This device is offline. Connect and try again.";
  $(".ld-home", s).hidden = S.META ? !S.META.library : false; // `penlift edit` has no library
  $(".ld-retry", s).onclick = () => location.reload();
}
