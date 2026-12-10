// biome-ignore-all lint/complexity/useOptionalChain: code moved as is from editor.html
// biome-ignore-all lint/style/noNonNullAssertion: values the inline script also took as present: set by init(), or checked by the caller
// biome-ignore-all lint/style/useTemplate: code moved as is from editor.html
// The note editor: loads the ink and page images, then wires the toolbar, pointer input and keyboard.
// Event wiring happens here, in the order the old inline script ran it, after every module has loaded.
import { $, registerServiceWorker } from "../common";
import { exportPdf, goPage, initToc, tocCurrent, toggleToc } from "./chapters";
import { bindColorPicker, buildSwatches } from "./colors";
import {
  applyToSelection,
  deleteSelection,
  moveSelection,
  openSnapMenu,
  redoStack,
  save,
  sel,
  select,
  swap,
  undoStack,
} from "./edits";
import { imagesOf } from "./geometry";
import { shotDrop, shotInkChanged, shotQueueAdd } from "./inkshot";
import { drag, onDown, onMove, onUp, PALM_MS, penLast, stopFling } from "./input";
import { isFitKey, keyScheme, toolForKey, VI_ARROWS } from "./keys";
import { bindPanels, layoutPanels } from "./panels";
import { liveInit, RAW, renderPage } from "./render";
import { el, pages, S, status, width } from "./state";
import { addFav, applyMarkerLook, FAVS, loadSettings, markFav, openSettingsMenu, setTool, tool, useFav } from "./tools";
import type { Ink, Meta, Tool } from "./types";
import { guardLink } from "./unsaved";
import {
  anchorAt,
  loadTextbox,
  onPinch,
  openZoomMenu,
  setZoom,
  sharpen,
  zoom,
  zoomMode,
  zoomStep,
  zoomTo,
} from "./zoom";

async function init() {
  const r = (await (await fetch("ink")).json()) as { ink: Ink; meta: Meta };
  S.INK = r.ink;
  S.META = r.meta;
  S.PW = S.INK.page_w;
  if (S.META.library) $("#home").hidden = false;
  guardLink($<HTMLAnchorElement>("#home"));
  loadSettings();
  document.title = S.META.name.replace(/\.ink\.json$/, "") + " – Penlift";
  const root = $("#pages"),
    jump = $<HTMLInputElement>("#jump");
  const io = new IntersectionObserver(
    (es) =>
      es.forEach((en) => {
        const pg = pages.find((p) => p.div === en.target)!;
        pg.near = en.isIntersecting;
        if (pg.near) {
          sharpen(pg);
          if (!pg.shot) shotQueueAdd(pg);
        } else shotDrop(pg);
      }),
    { rootMargin: "1500px" },
  );
  S.META.sizes.forEach((b, i) => {
    const h = (S.PW * (b[3] - b[1])) / (b[2] - b[0]);
    const div = document.createElement("div");
    div.className = "page";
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
    const img = document.createElement("img");
    img.alt = "";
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
    io.observe(div);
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
    renderPage(i);
  });
  jump.max = String(pages.length);
  jump.value = String(1);
  $("#pagecount").textContent = "/ " + pages.length;
  jump.onchange = () => {
    const n = Math.max(1, Math.min(pages.length, parseInt(jump.value, 10) || 1));
    const r = pages[n - 1].div.getBoundingClientRect();
    scrollBy(0, r.top - 70);
    jump.blur();
  };
  jump.onkeydown = (e) => {
    if (e.key === "Escape") jump.blur();
  };
  jump.onfocus = () => jump.select();
  try {
    if (localStorage.getItem("dock") === "0") document.body.classList.add("nodock");
  } catch {}
  liveInit();
  buildSwatches();
  setTool("select");
  setZoom(zoom);
  status("loaded");
  loadTextbox();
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
        if (document.activeElement !== jump)
          jump.value = String(pages.indexOf(anchorAt(innerWidth / 2, innerHeight / 3).pg) + 1);
        tocCurrent();
      });
    },
    { passive: true },
  );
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
addEventListener("resize", () => {
  if (zoomMode) zoomTo(zoomMode);
});
$("#save").onclick = save;
$("#snap").onclick = openSnapMenu;
$("#export").onclick = () => exportPdf(null);
$("#favadd").onclick = addFav;
$("#tocbtn").onclick = toggleToc;
$("#setbtn").onclick = openSettingsMenu;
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
addEventListener("keydown", (e) => {
  if ((e.target as HTMLElement).tagName === "INPUT" || (e.target as HTMLElement).tagName === "SELECT") return;
  if ($<HTMLDialogElement>("#leavedlg").open) return; // the dialog takes the keys; Escape closes it
  let k = e.key.toLowerCase();
  const mod = e.ctrlKey || e.metaKey;
  // vi layout: h j k l are the arrow keys, for nudging a selection and for paging and scrolling
  const viMove = keyScheme() === "vi" && !mod && !e.altKey && k in VI_ARROWS;
  if (viMove) k = VI_ARROWS[k];
  if (mod && (k === "=" || k === "+")) {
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
  else if (!mod && k === "w" && isFitKey(e.shiftKey)) zoomTo("width");
  else if (!mod && k === "f") zoomTo("page");
  else if (!mod && k === "t" && isFitKey(e.shiftKey)) zoomTo("text");
  else if (!mod && /^[1-8]$/.test(k) && FAVS[+k - 1]) useFav(FAVS[+k - 1]);
  else if (mod && k === "z") {
    e.preventDefault();
    e.shiftKey ? swap(redoStack, undoStack) : swap(undoStack, redoStack);
  } else if (mod && k === "y") {
    e.preventDefault();
    swap(redoStack, undoStack);
  } else if (mod && k === "s") {
    e.preventDefault();
    save();
  } else if (mod && k === "a" && sel.page >= 0) {
    e.preventDefault();
    select(
      sel.page,
      [...S.INK.pages[sel.page].strokes, ...imagesOf(sel.page)].map((x) => x.id),
    );
  } else if (k === "delete" || k === "backspace") deleteSelection();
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
  } else if (viMove) {
    // j and k: scroll like the arrow keys, which the browser does by itself
    e.preventDefault();
    scrollBy(0, k === "arrowdown" ? 80 : -80);
  } else if (!mod && toolForKey(k)) setTool(toolForKey(k)!);
  else if (!mod && k === "c") toggleToc();
  else if (!mod && k === "d") {
    const off = document.body.classList.toggle("nodock");
    try {
      localStorage.setItem("dock", off ? "0" : "1");
    } catch {}
    layoutPanels();
  }
});
registerServiceWorker();
init();
