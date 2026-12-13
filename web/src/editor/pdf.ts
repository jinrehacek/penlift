// Page backgrounds: PDF.js renders the note's background PDF in the browser, fetching only the byte ranges the
// pages near the view need. Each page shows one transparent canvas (highlights sit under it, see applyMarkerLook),
// sharpened in the same resolution steps as zoom changes and given back when the page leaves the view's margin.

import type { PDFDocumentLoadingTask, PDFDocumentProxy, RenderTask } from "pdfjs-dist";
import * as pdfjs from "pdfjs-dist";
import { drag } from "./input";
import { loadFailed, pagePainted } from "./loading";
import { status } from "./state";
import type { Page } from "./types";

const ASSETS = "/static/pdfjs/";
const CHUNK = 65536;
const MAX_PIXELS = 16_777_216; // tablet browsers fail on larger canvases; past this the page is upscaled
const PARALLEL = 2;
pdfjs.GlobalWorkerOptions.workerSrc = `${ASSETS}pdf.worker.min.mjs`;

let doc: Promise<PDFDocumentProxy> | null = null;
let loading: PDFDocumentLoadingTask | null = null;
let failed = false;

function fail(why: unknown) {
  if (failed) return;
  failed = true;
  console.error("background", why);
  status("couldn't load the page backgrounds; reload to try again", true);
  loadFailed();
  void loading?.destroy(); // pending pages reject instead of waiting for data that won't come
}

async function fetchRange(url: string, begin: number, end: number): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    try {
      const r = await fetch(url, { headers: { Range: `bytes=${begin}-${end - 1}` } });
      if (r.status === 206) return r;
      throw new Error(`HTTP ${r.status}`); // a login page or an error is not a piece of the PDF
    } catch (e) {
      if (attempt) throw e;
    }
  }
}

// Left to itself, PDF.js opens with a plain GET of the whole file and aborts it once the headers show range
// support, wasting whatever arrived by then. This transport starts with one range request, which also gives the
// file's length.
async function transport(url: string) {
  const first = await fetchRange(url, 0, CHUNK);
  const length = Number(first.headers.get("Content-Range")?.split("/")[1]);
  if (!(length > 0)) throw new Error("no length in Content-Range");
  const t = new pdfjs.PDFDataRangeTransport(length, new Uint8Array(await first.arrayBuffer()));
  t.requestDataRange = (begin: number, end: number) => {
    fetchRange(url, begin, end)
      .then((r) => r.arrayBuffer())
      .then((buf) => t.onDataRange(begin, new Uint8Array(buf)))
      .catch(fail); // PDF.js has no way to hear of a failed range: stop instead of waiting forever
  };
  return t;
}

export function openBackground(url: string) {
  doc = transport(url).then((range) => {
    loading = pdfjs.getDocument({
      range,
      disableAutoFetch: true, // only what visible pages need, no background download of the rest
      disableStream: true,
      rangeChunkSize: CHUNK,
      cMapUrl: `${ASSETS}cmaps/`,
      cMapPacked: true,
      standardFontDataUrl: `${ASSETS}standard_fonts/`,
      wasmUrl: `${ASSETS}wasm/`,
      iccUrl: `${ASSETS}iccs/`,
    });
    return loading.promise;
  });
  doc.catch(fail);
}

// a pen stroke, lasso or drag owns the main thread: renders wait for it to end
const busy = () => drag !== null;
const afterInput = (fn: () => void) => {
  const wait = () => (busy() ? setTimeout(wait, 50) : fn());
  wait();
};

const wanted = new Map<Page, number>(); // page -> resolution to draw it at
let running = 0;
let pumpWaiting = false;

/** Draw pg at `dpi` unless it already shows that or more. */
export function requestBackground(pg: Page, dpi: number) {
  if (failed || dpi <= Math.max(pg.dpi, pg.loading || 0)) return;
  if (pg.task) pg.task.cancel(); // a sharper render replaces the one in flight
  wanted.set(pg, dpi);
  pump();
}

/** The page left the view's margin: stop its render and give its canvas back. */
export function dropBackground(pg: Page) {
  wanted.delete(pg);
  pg.task?.cancel();
  if (pg.dpi) {
    swap(pg, blankCanvas());
    pg.dpi = 0;
  }
}

/** An empty background: zero pixels, unlike a new canvas's default 300 × 150. */
export function blankCanvas() {
  const cv = document.createElement("canvas");
  cv.className = "bg";
  cv.width = cv.height = 0;
  return cv;
}

function swap(pg: Page, cv: HTMLCanvasElement) {
  const old = pg.img;
  old.replaceWith(cv); // same place among the layers, so the marker order holds
  old.width = old.height = 0;
  pg.img = cv;
}

function pump() {
  if (pumpWaiting) return;
  if (busy()) {
    pumpWaiting = true;
    afterInput(() => {
      pumpWaiting = false;
      pump();
    });
    return;
  }
  const mid = innerHeight / 2;
  while (running < PARALLEL && wanted.size) {
    // the page nearest the middle of the view first, so a jump draws its target before the neighbors
    let best: [Page, number] | null = null,
      bd = Infinity;
    for (const entry of wanted) {
      const r = entry[0].div.getBoundingClientRect();
      const d = Math.abs((r.top + r.bottom) / 2 - mid);
      if (d < bd) [best, bd] = [entry, d];
    }
    if (!best) break;
    wanted.delete(best[0]);
    void render(...best);
  }
}

async function render(pg: Page, dpi: number) {
  running++;
  pg.loading = dpi;
  let task: RenderTask | null = null;
  try {
    if (!doc) return;
    const page = await (await doc).getPage(pg.i + 1);
    if (!pg.near) return;
    const base = page.getViewport({ scale: 1 });
    const scale = Math.min(dpi / 72, Math.sqrt(MAX_PIXELS / (base.width * base.height)));
    const viewport = page.getViewport({ scale });
    const cv = document.createElement("canvas");
    cv.className = "bg";
    cv.width = Math.floor(viewport.width);
    cv.height = Math.floor(viewport.height);
    // Make the context with alpha first: PDF.js asks for an opaque one (alpha: false), and the transparent
    // background then comes out black wherever the page draws nothing. A canvas keeps its first context, so
    // PDF.js gets this one back.
    cv.getContext("2d", { alpha: true });
    task = page.render({ canvas: cv, viewport, background: "rgba(0,0,0,0)" });
    task.onContinue = (next: () => void) => afterInput(next); // yield to the pen between slices
    pg.task = task;
    await task.promise;
    if (pg.near) {
      swap(pg, cv);
      pg.dpi = dpi;
      pagePainted(pg);
    } else cv.width = cv.height = 0;
  } catch (e) {
    if (!(e instanceof pdfjs.RenderingCancelledException) && !failed) {
      console.error("page", pg.i + 1, e); // one broken page leaves the others working
      status(`couldn't draw page ${pg.i + 1}`, true);
      pagePainted(pg); // the note is open, with this page blank: the status line says why
    }
  } finally {
    running--;
    if (pg.task === task) pg.task = null;
    if (pg.loading === dpi) pg.loading = 0;
    pump();
  }
}
