// Render benchmark page. Lays pages out like the editor (900 px wide at 100%, an IntersectionObserver with a
// 1500 px margin, the same resolution tiers as zoom.ts sharpen()) and swaps only the renderer:
//   ?mode=png&base=<penlift note URL>&sizes=<json>   Poppler page images from the server, as the editor loads them
//   ?mode=pdfjs&pdf=<pdf URL>&sizes=<json>           PDF.js in the browser, fetching the PDF with range requests
// window.bench exposes the timings to the driver.
import * as pdfjs from "/pdfjs/build/pdf.min.mjs";

const q = new URLSearchParams(location.search);
const mode = q.get("mode");
const WIDTH = 900; // CSS px, the editor's 100% zoom
const DPIS = [144, 216, 300, 432, 600, 864];
const bench = (window.bench = { ready: {}, requested: {}, errors: [], done: false });

function tier(wpt) {
  const need = (WIDTH * (window.devicePixelRatio || 1)) / (wpt / 72);
  return DPIS.find((d) => d >= need) || DPIS[DPIS.length - 1];
}
const mark = (i) =>
  requestAnimationFrame(() => {
    if (!(i in bench.ready)) bench.ready[i] = performance.now();
  });

let doc = null;
if (mode === "pdfjs") {
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdfjs/build/pdf.worker.min.mjs";
  const chunk = Number(q.get("chunk") || 65536);
  // Left to itself, PDF.js opens with a plain GET of the whole file and aborts it once the headers show range
  // support; whatever arrived by then is wasted. Our own transport starts with one range request instead, which
  // also tells the file's length.
  const transport = async (url) => {
    const r = await fetch(url, { headers: { Range: `bytes=0-${chunk - 1}` } });
    const length = Number(r.headers.get("Content-Range").split("/")[1]);
    const t = new pdfjs.PDFDataRangeTransport(length, new Uint8Array(await r.arrayBuffer()));
    t.requestDataRange = (begin, end) =>
      fetch(url, { headers: { Range: `bytes=${begin}-${end - 1}` } })
        .then((res) => res.arrayBuffer())
        .then((buf) => t.onDataRange(begin, new Uint8Array(buf)))
        .catch((e) => bench.errors.push(`range ${begin}: ${e}`));
    return t;
  };
  // started before the sizes arrive, as the editor would start it beside its ink request
  const source = q.get("probe") === "1" ? Promise.resolve({ url: q.get("pdf") }) : transport(q.get("pdf")).then((range) => ({ range }));
  doc = source.then((src) => pdfjs.getDocument({
    ...src,
    disableAutoFetch: true, // only the ranges a rendered page needs, no background download of the rest
    disableStream: true,
    rangeChunkSize: chunk,
    cMapUrl: "/pdfjs/cmaps/",
    cMapPacked: true,
    standardFontDataUrl: "/pdfjs/standard_fonts/",
    wasmUrl: "/pdfjs/wasm/",
    iccUrl: "/pdfjs/iccs/",
  }).promise);
  doc.catch((e) => bench.errors.push(String(e)));
}

const pages = [];
async function draw(pg) {
  const dpi = tier(pg.wpt);
  if (pg.dpi >= dpi || pg.loading) return;
  pg.loading = true;
  let cancelled = false;
  bench.requested[pg.i] ??= performance.now();
  try {
    if (mode === "png") {
      const im = new Image();
      im.src = `${q.get("base")}bg/${pg.i}.png?dpi=${dpi}`;
      await im.decode();
      pg.div.querySelector("img, canvas")?.remove();
      pg.div.appendChild(im);
    } else {
      const page = await (await doc).getPage(pg.i + 1);
      if (!pg.near) return; // scrolled away while the page loaded; drawn again if it comes back
      const viewport = page.getViewport({ scale: dpi / 72 });
      const canvas = document.createElement("canvas");
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      pg.task = page.render({ canvas, viewport });
      await pg.task.promise;
      pg.task = null;
      pg.div.querySelector("img, canvas")?.remove();
      pg.div.appendChild(canvas);
      page.cleanup();
    }
    pg.dpi = dpi;
    mark(pg.i);
  } catch (e) {
    cancelled = e?.name === "RenderingCancelledException";
    if (!cancelled) bench.errors.push(`page ${pg.i}: ${e}`);
  } finally {
    pg.loading = false;
    if (cancelled && pg.near) draw(pg); // came back while a cancelled render unwound
  }
}

// PDF.js: a page that leaves the margin stops rendering and gives its canvas back; the editor keeps its images
function drop(pg) {
  if (mode !== "pdfjs") return;
  pg.task?.cancel();
  const c = pg.div.querySelector("canvas");
  if (c) {
    c.width = c.height = 0;
    c.remove();
    pg.dpi = 0;
  }
}

const sizes = await (await fetch(q.get("sizes"))).json();
const io = new IntersectionObserver(
  (es) =>
    es.forEach((en) => {
      const pg = pages[Number(en.target.dataset.i)];
      pg.near = en.isIntersecting;
      if (pg.near) draw(pg);
      else drop(pg);
    }),
  { rootMargin: "1500px" },
);
const root = document.getElementById("pages");
sizes.forEach((b, i) => {
  const div = document.createElement("div");
  div.className = "page";
  div.dataset.i = i;
  div.style.aspectRatio = `${b[2] - b[0]} / ${b[3] - b[1]}`;
  root.appendChild(div);
  pages.push({ div, i, wpt: b[2] - b[0], dpi: 0, near: false, loading: false, task: null });
  io.observe(div);
});

// a chapter jump: the target page's top just under the toolbar, as goToPage() does
bench.jump = (i) => {
  bench.jumpAt = performance.now();
  scrollBy(0, pages[i].div.getBoundingClientRect().top - 74);
};
bench.pages = pages.length;
bench.done = true;

// readout for trying it by hand: first page, last jump, pages drawn, document bytes
if (!navigator.webdriver) {
  const hud = document.createElement("div");
  hud.style.cssText =
    "position:fixed;top:8px;left:8px;z-index:9;font:13px/1.5 system-ui;color:#eee;background:#000c;padding:8px 10px;border-radius:6px;white-space:pre";
  const bar = document.createElement("div");
  bar.style.cssText = "display:flex;gap:4px;margin-top:6px";
  for (const f of [0, 0.25, 0.5, 0.75, 0.97]) {
    const b = document.createElement("button");
    b.textContent = `${Math.round(f * 100)}%`;
    b.onclick = () => bench.jump(Math.round(f * (pages.length - 1)));
    bar.appendChild(b);
  }
  const text = document.createElement("div");
  hud.append(text, bar);
  document.body.appendChild(hud);
  const jumpTarget = () => {
    const y = 74;
    return pages.find((p) => p.div.getBoundingClientRect().bottom > y)?.i ?? 0;
  };
  setInterval(() => {
    const t = jumpTarget();
    const bytes = performance
      .getEntriesByType("resource")
      .filter((e) => /\/doc\/.*\.pdf|\/bg\//.test(e.name))
      .reduce((s, e) => s + e.transferSize, 0);
    const jump = bench.jumpAt && bench.ready[bench.lastJump] ? bench.ready[bench.lastJump] - bench.jumpAt : null;
    text.textContent = [
      `${mode === "png" ? "Poppler PNG" : "PDF.js"} · ${pages.length} pages · dpr ${devicePixelRatio}`,
      `first page  ${bench.ready[0] ? Math.round(bench.ready[0]) + " ms" : "…"}`,
      `last jump   ${jump == null ? (bench.jumpAt ? "…" : "–") : Math.round(jump) + " ms"}`,
      `at page ${t + 1} · drawn ${Object.keys(bench.ready).length}`,
      `fetched ${(bytes / 1e6).toFixed(1)} MB`,
    ].join("\n");
  }, 250);
  const jump = bench.jump;
  bench.jump = (i) => {
    bench.lastJump = i;
    jump(i);
  };
}
