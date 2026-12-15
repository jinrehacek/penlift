// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
// The note editor: loads the ink and page images, then wires the toolbar, pointer input and keyboard.
// Event wiring happens here, in the order the old inline script ran it, after every module has loaded.
import { $, registerServiceWorker } from "../common";
import { exportPdf, goChapter, goPage, goToPage, initToc, tocCurrent, toggleToc } from "./chapters";
import { bindColorPicker, buildSwatches } from "./colors";
import {
  applyToSelection,
  deleteSelection,
  moveSelection,
  openSnapMenu,
  pendingSave,
  redoStack,
  saveExplicit,
  sel,
  select,
  swap,
  undoStack,
} from "./edits";
import { bindFind, closeFind, findOpen, findStep, openFind } from "./find";
import { imagesOf } from "./geometry";
import { ensure, openInk, VersionChanged } from "./inkload";
import { shotDrop, shotInkChanged, shotQueueAdd } from "./inkshot";
import { drag, onDown, onMove, onUp, PALM_MS, penLast, stopFling } from "./input";
import { initKeep } from "./keep";
import { HOME_ARROWS, keyScheme, keySheet, toolForKey } from "./keys";
import { loadFailed, loadingName } from "./loading";
import { bindPanels, layoutPanels, OCC, toggleFocus } from "./panels";
import { blankCanvas, dropBackground, openBackground } from "./pdf";
import { liveInit, RAW, renderInk } from "./render";
import { sideOf } from "./spread";
import { el, pages, S, status, width } from "./state";
import { addFav, applyMarkerLook, FAVS, loadSettings, markFav, openSettingsMenu, setTool, tool, useFav } from "./tools";
import { applySpread, readingAt, reveal } from "./twopage";
import type { FitMode, Tool } from "./types";
import { guardLink } from "./unsaved";
import { loadTextbox, onPinch, openZoomMenu, setZoom, sharpen, zoom, zoomMode, zoomStep, zoomTo } from "./zoom";

async function init() {
  await openInk();
  openBackground(S.META.bg);
  void initKeep(!!S.META.library, S.META.bg);
  S.PW = S.INK.page_w;
  if (S.META.library) $("#home").hidden = false;
  guardLink($<HTMLAnchorElement>("#home"));
  loadSettings();
  document.title = S.META.name.replace(/\.ink\.json$/, "") + " – Penlift";
  loadingName(S.META.name.replace(/\.ink\.json$/, ""));
  const root = $("#pages"),
    jump = $<HTMLInputElement>("#jump");
  const drawn = new Set<number>();
  const showing = new Set<number>();
  async function showInk(i: number) {
    if (drawn.has(i) || showing.has(i)) return;
    showing.add(i);
    const version = S.META.version;
    try {
      await ensure(i);
      if (pages[i].near) {
        renderInk(i);
        drawn.add(i);
      }
    } catch (error) {
      if (!pages[i].near) return;
      if (error instanceof VersionChanged) {
        await pendingSave();
        if (version === S.META.version) {
          status("note changed elsewhere · reload to see the new ink", true);
          return;
        }
      } else status("couldn't load ink on page " + (i + 1) + " · retrying");
      setTimeout(
        () => {
          if (pages[i].near) void showInk(i);
        },
        error instanceof VersionChanged ? 0 : 3000,
      );
    } finally {
      showing.delete(i);
    }
  }
  const io = new IntersectionObserver(
    (es) =>
      es.forEach((en) => {
        const pg = pages[Number(en.target.id.slice(1)) - 1];
        pg.near = en.isIntersecting;
        if (pg.near) {
          void showInk(pg.i);
          sharpen(pg);
          if (!pg.shot) shotQueueAdd(pg);
        } else {
          shotDrop(pg);
          dropBackground(pg);
        }
      }),
    { rootMargin: "1500px" },
  );
  S.META.sizes.forEach((b, i) => {
    const h = (S.PW * (b[3] - b[1])) / (b[2] - b[0]);
    const div = document.createElement("div");
    div.className = sideOf(i) ? "page right" : "page"; // its column when two pages sit side by side
    div.style.aspectRatio = `${b[2] - b[0]} / ${b[3] - b[1]}`;
    div.id = "p" + (i + 1);
    if (S.INK.pages[i] && S.INK.pages[i].paper) div.style.background = S.INK.pages[i].paper; // paper notes: under the highlights
    const num = document.createElement("div");
    num.className = "num";
    num.textContent = String(i + 1);
    div.appendChild(num);
    const paper = S.INK.pages[i] && S.INK.pages[i].paper;
    const under = el("svg", { viewBox: `0 0 ${S.PW} ${h}`, class: "under" });
    div.appendChild(under);
    const img = blankCanvas(); // the background, drawn by pdf.ts
    div.appendChild(img);
    const svg = el("svg", { viewBox: `0 0 ${S.PW} ${h}` });
    // paper pages: an opaque paper-colored copy of every highlight, under the highlights (see applyMarkerLook)
    const gPaper = paper ? el("g", { stroke: paper }, under) : null;
    const gHl = el("g", {}, under),
      gImg = el("g", {}, svg),
      gPen = el("g", { class: "ink" }, svg),
      gUi = el("g", {}, svg);
    div.appendChild(svg);
    root.appendChild(div);
    pages.push({ div, svg, gHl, gImg, gPen, gUi, h, i, dpi: 0, wpt: b[2] - b[0], near: false, under, img, gPaper });
    new MutationObserver((recs) => shotInkChanged(pages[i], recs)).observe(gPen, {
      childList: true,
      subtree: true,
      attributes: true,
    });
    applyMarkerLook(pages[i]);
    svg.addEventListener("pointerdown", (e) => onDown(i, e));
    svg.addEventListener("pointermove", (e) => onMove(i, e));
    if (RAW)
      svg.addEventListener("pointerrawupdate", (e) => {
        if (drag && drag.kind === "draw") onMove(i, e as PointerEvent);
      });
    svg.addEventListener("pointerup", (e) => onUp(i, e));
    svg.addEventListener("pointercancel", (e) => onUp(i, e));
  });
  jump.max = String(pages.length);
  jump.value = String(1);
  $("#pagecount").textContent = "/ " + pages.length;
  jump.onchange = () => {
    const n = Math.max(1, Math.min(pages.length, parseInt(jump.value, 10) || 1));
    reveal(pages[n - 1], 0, 70);
    jump.blur();
  };
  jump.onkeydown = (e) => {
    if (e.key === "Escape") jump.blur();
  };
  jump.onfocus = () => jump.select();
  try {
    if (localStorage.getItem("dock") === "0") document.body.classList.add("nodock");
    if (localStorage.getItem("focus") === "1") document.body.classList.add("focus");
  } catch {}
  liveInit();
  buildSwatches();
  setTool("select");
  setZoom(zoom);
  applySpread(); // before resume(): the saved place is found in the layout the note opens with
  status(
    document.body.classList.contains("focus")
      ? "focus mode · point at the edge for the toolbar, Shift+D brings it back"
      : "loaded · press ? for keyboard shortcuts",
  );
  loadTextbox();
  requestAnimationFrame(() => {
    const first = resume();
    // Request the saved page before the observer can queue neighbours in DOM order.
    first.near = true;
    void showInk(first.i);
    sharpen(first);
    for (const pg of pages) io.observe(pg.div);
  });
  initToc().then(() => {
    $("#tocbtn").classList.toggle("on", document.body.classList.contains("toc-open"));
    tocCurrent();
  });
  $<HTMLInputElement>("#wval").value = $<HTMLInputElement>("#width").value = String(width.pen);
  let ticking = false;
  addEventListener(
    "scroll",
    () => {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(() => {
        ticking = false;
        if (document.activeElement !== jump) jump.value = String(pages.indexOf(readingAt(innerHeight / 3).pg) + 1);
        tocCurrent();
      });
      clearTimeout(keepTimer);
      keepTimer = window.setTimeout(keepPlace, KEEP_MS);
    },
    { passive: true },
  );
}
// ---------- reopening a note returns to where the reader left it, per note and per browser ----------
const KEEP_MS = 400;
let keepTimer = 0;
const placeKey = () => "pos:" + location.pathname;
function keepPlace() {
  if (!pages.length) return;
  const a = readingAt(OCC.top + 4);
  try {
    localStorage.setItem(placeKey(), JSON.stringify({ page: pages.indexOf(a.pg), fy: Math.max(0, a.fy) }));
  } catch {}
}
function resume() {
  let at: { page: number; fy: number } | null = null;
  try {
    at = JSON.parse(localStorage.getItem(placeKey()) || "null");
  } catch {}
  if (!at || !(at.page > 0 || at.fy > 0)) return pages[0];
  const pg = pages[Math.max(0, Math.min(pages.length - 1, at.page | 0))];
  reveal(pg, Math.min(1, at.fy), OCC.top + 4);
  return pg;
}
// the width slider's change handler; typing a width in #wval calls it with the number
function widthChanged(typed: unknown) {
  const v = typeof typed === "number" ? typed : parseFloat($<HTMLInputElement>("#width").value);
  if (!(v > 0)) return;
  if (
    !applyToSelection((s) => {
      s.width = v;
    }) &&
    width[tool] !== undefined
  )
    width[tool] = v;
  markFav();
}

bindColorPicker();
document.querySelectorAll<HTMLElement>("[data-tool]").forEach((b) => {
  b.onclick = () => setTool(b.dataset.tool as Tool);
});
$("#width").oninput = () => {
  $<HTMLInputElement>("#wval").value = $<HTMLInputElement>("#width").value;
};
// typed width: Enter or leaving the field applies it (same as releasing the slider)
$("#wval").onchange = () => {
  const v = Math.max(0.5, Math.min(200, parseFloat($<HTMLInputElement>("#wval").value) || 0));
  if (!v) return;
  $<HTMLInputElement>("#wval").value = String(v);
  $<HTMLInputElement>("#width").value = String(Math.min(60, v));
  widthChanged(v);
};
$("#wval").onkeydown = (e) => {
  if (e.key === "Enter" || e.key === "Escape") $("#wval").blur();
};
$("#wval").onfocus = () => $<HTMLInputElement>("#wval").select();
$("#width").onchange = widthChanged;
$("#undo").onclick = () => swap(undoStack, redoStack);
$("#redo").onclick = () => swap(redoStack, undoStack);
$("#del").onclick = deleteSelection;
$("#zin").onclick = () => zoomStep(1);
$("#zout").onclick = () => zoomStep(-1);
$("#zlabel").onclick = (e) => {
  e.stopPropagation();
  $("#zmenu").classList.contains("open") ? $("#zmenu").classList.remove("open") : openZoomMenu();
};
addEventListener("click", (e) => {
  if (!(e.target as Element).closest("#zmenu")) $("#zmenu").classList.remove("open");
});
$("#save").onclick = () => void saveExplicit();
$("#snap").onclick = openSnapMenu;
$("#export").onclick = () => exportPdf(null);
$("#favadd").onclick = addFav;
$("#tocbtn").onclick = toggleToc;
$("#setbtn").onclick = openSettingsMenu;
bindFind();
bindPanels();

addEventListener(
  "wheel",
  (e) => {
    stopFling();
    if (e.ctrlKey) onPinch(e);
  },
  { passive: false },
);
// a pen's barrel button can arrive as a right-click; a long press with a finger as a context menu
addEventListener("contextmenu", (e) => {
  if (
    (e.target as Element).closest(".page") &&
    ((e as PointerEvent).pointerType === "pen" ||
      (e as PointerEvent).pointerType === "touch" ||
      performance.now() - penLast < PALM_MS)
  )
    e.preventDefault();
});
// home-row layout: M steps through the fit modes
const FITS: FitMode[] = ["width", "page", "text"];
const nextFit = () => FITS[(FITS.indexOf(zoomMode as FitMode) + 1) % FITS.length];
function showKeys() {
  const d = $<HTMLDialogElement>("#keysdlg"),
    body = $("#keysbody", d);
  body.replaceChildren();
  for (const [group, rows] of keySheet()) {
    const sec = document.createElement("section");
    const h = document.createElement("h3");
    h.textContent = group;
    sec.appendChild(h);
    for (const [what, keys] of rows) {
      const row = document.createElement("div");
      row.className = "krow";
      const a = document.createElement("span"),
        b = document.createElement("kbd");
      a.textContent = what;
      b.textContent = keys;
      row.append(a, b);
      sec.appendChild(row);
    }
    body.appendChild(sec);
  }
  d.showModal();
}
$("#keysclose").onclick = () => $<HTMLDialogElement>("#keysdlg").close();
$("#keysdlg").addEventListener("click", (e) => {
  if (e.target === e.currentTarget) (e.currentTarget as HTMLDialogElement).close(); // a click on the backdrop
});
// j and k scroll at a steady speed for as long as the key is held, the way the browser scrolls for the arrow
// keys. A page can't press a real arrow key, and the browser's own smooth scrollBy restarts its ease-in on
// every auto-repeat, which stuttered between 3 and 21 px a frame; this keeps an even 18.
const GLIDE_SPEED = 1100; // px per second, reached after GLIDE_RAMP ms; a tap moves gently, a hold speeds up
const GLIDE_RAMP = 250;
const GLIDE_EASE = 120; // ms to slow to a stop once the key is up
const GLIDE_TAP = 12; // px a tap covers before it starts to slow, about 40 in all like an arrow tap
let glide: { dir: number; start: number; last: number; moved: number; held: boolean; ease: number } | null = null;
function glideStart(dir: number) {
  if (glide && glide.dir === dir) {
    glide.held = true;
    glide.ease = 0;
    return;
  }
  const first = !glide;
  const now = performance.now();
  glide = { dir, start: now, last: now, moved: 0, held: true, ease: 0 };
  if (first) requestAnimationFrame(glideStep);
}
function glideStep(now: number) {
  const g = glide;
  if (!g) return;
  if (!g.held && !g.ease && g.moved >= GLIDE_TAP) g.ease = now;
  const slow = g.ease ? 1 - (now - g.ease) / GLIDE_EASE : 1;
  if (slow <= 0) {
    glide = null;
    return;
  }
  const speed = GLIDE_SPEED * Math.min(1, 0.3 + (0.7 * (now - g.start)) / GLIDE_RAMP) * slow;
  const dy = (Math.max(0, Math.min(50, now - g.last)) / 1000) * speed;
  g.last = now;
  scrollBy(0, g.dir * dy);
  g.moved += dy;
  requestAnimationFrame(glideStep);
}
const glideStop = () => {
  if (glide) glide.held = false;
};
addEventListener("keyup", (e) => {
  // only the key that drives the glide stops it: releasing j while k is already held keeps k going
  const dir = { j: 1, k: -1 }[e.key.toLowerCase()];
  if (dir && glide?.dir === dir) glideStop();
});
addEventListener("blur", glideStop);
addEventListener("keydown", (e) => {
  const findKey = (e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "f";
  if (findKey && !document.querySelector("dialog[open]")) {
    e.preventDefault(); // the browser's own find can't see the page text: it is drawn on a canvas
    openFind();
    return;
  }
  if (e.key === "F3" || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g")) {
    if (findOpen()) {
      e.preventDefault();
      findStep(e.shiftKey);
    }
    return;
  }
  if ((e.target as HTMLElement).tagName === "INPUT" || (e.target as HTMLElement).tagName === "SELECT") return;
  if (document.querySelector("dialog[open]")) return; // an open dialog takes the keys; Escape closes it
  let k = e.key.toLowerCase();
  const mod = e.ctrlKey || e.metaKey;
  const home = keyScheme() === "home" && !e.altKey;
  // home-row layout: h j k l are the arrow keys; Shift is the bigger move
  const homeMove = home && !mod && k in HOME_ARROWS;
  if (homeMove) k = HOME_ARROWS[k];
  if (e.key === "?") showKeys();
  else if (homeMove && e.shiftKey && !sel.ids.size && (k === "arrowleft" || k === "arrowright")) {
    // Shift+H and Shift+L: first and last page
    e.preventDefault();
    goToPage(k === "arrowleft" ? 0 : pages.length - 1);
  } else if (home && !mod && k === "z") e.shiftKey ? swap(redoStack, undoStack) : swap(undoStack, redoStack);
  else if (home && !mod && k === "x") deleteSelection();
  else if (home && !mod && k === "m") zoomTo(nextFit());
  else if (!mod && (e.key === "[" || e.key === "]")) goChapter(e.key === "]" ? 1 : -1);
  else if (mod && (k === "=" || k === "+")) {
    e.preventDefault();
    zoomStep(1);
  } else if (mod && k === "-") {
    e.preventDefault();
    zoomStep(-1);
  } else if (mod && k === "0") {
    e.preventDefault();
    zoomTo("width");
  } else if (!mod && (k === "+" || k === "=")) zoomStep(1);
  else if (!mod && k === "-") zoomStep(-1);
  else if (!home && !mod && k === "w") zoomTo("width");
  else if (!home && !mod && k === "f") zoomTo("page");
  else if (!home && !mod && k === "t") zoomTo("text");
  else if (!mod && /^[1-8]$/.test(k) && FAVS[+k - 1]) useFav(FAVS[+k - 1]);
  else if (mod && k === "z") {
    e.preventDefault();
    e.shiftKey ? swap(redoStack, undoStack) : swap(undoStack, redoStack);
  } else if (mod && k === "y") {
    e.preventDefault();
    swap(redoStack, undoStack);
  } else if (mod && k === "s") {
    e.preventDefault();
    void saveExplicit();
  } else if (mod && k === "a" && sel.page >= 0) {
    e.preventDefault();
    select(
      sel.page,
      [...S.INK.pages[sel.page].strokes, ...imagesOf(sel.page)].map((x) => x.id),
    );
  } else if (k === "delete" || k === "backspace") deleteSelection();
  else if (k === "escape" && findOpen() && !sel.ids.size) closeFind();
  else if (k === "escape") {
    select(-1, []);
    $("#cpop").classList.remove("open");
  } else if (k.startsWith("arrow") && sel.ids.size) {
    // with a selection: nudge it
    e.preventDefault();
    const st = e.shiftKey ? 10 : 1;
    moveSelection(
      k === "arrowleft" ? -st : k === "arrowright" ? st : 0,
      k === "arrowup" ? -st : k === "arrowdown" ? st : 0,
    );
  } else if (k === "arrowleft" || k === "arrowright" || k === "pageup" || k === "pagedown") {
    // otherwise: page turn
    e.preventDefault();
    goPage(k === "arrowleft" || k === "pageup" ? -1 : 1);
  } else if (homeMove) {
    // j and k: glide like the browser's own arrow keys; the key's auto-repeat adds nothing
    e.preventDefault();
    if (!e.repeat) glideStart(k === "arrowdown" ? 1 : -1);
  } else if (!mod && toolForKey(k)) setTool(toolForKey(k)!);
  else if (!mod && k === "c") toggleToc();
  else if (!mod && k === "d" && e.shiftKey) {
    toggleFocus();
    status(
      document.body.classList.contains("focus")
        ? "focus mode · Shift+D or the edge brings the toolbar back"
        : "toolbar back",
    );
  } else if (!mod && k === "d") {
    const off = document.body.classList.toggle("nodock");
    try {
      localStorage.setItem("dock", off ? "0" : "1");
    } catch {}
    layoutPanels();
  }
});
registerServiceWorker();
init().catch((e) => {
  console.error("init", e);
  loadFailed();
});
