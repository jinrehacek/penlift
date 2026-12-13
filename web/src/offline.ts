// Notes kept on this device for reading without a connection. Keeping a note downloads, into its own cache, the
// editor page, the ink, chapters, text column, images, thumbnail and the whole background PDF. The service
// worker (sw.ts) answers from that cache when the network fails, and cuts the PDF into the byte ranges PDF.js
// asks for. The page does the downloading, not the service worker, which the browser may stop at any time.
// Logging out or deleting the account deletes every cache, kept notes included.
import { type Kept, manifestKey, NOTE_CACHE, NOTE_ID, pdfKey, SHELL } from "./offline-keys";

export type { Kept };

export const offlineSupported = (): boolean => "caches" in window && "serviceWorker" in navigator;

export async function keptIds(): Promise<Set<string>> {
  if (!offlineSupported()) return new Set();
  const names = await caches.keys();
  return new Set(names.filter((k) => k.startsWith(NOTE_CACHE)).map((k) => k.slice(NOTE_CACHE.length)));
}

export async function keptInfo(id: string): Promise<Kept | null> {
  if (!offlineSupported() || !(await caches.has(NOTE_CACHE + id))) return null;
  const r = await (await caches.open(NOTE_CACHE + id)).match(manifestKey(id));
  return r ? ((await r.json()) as Kept) : null;
}

/** How many notes this device keeps and the bytes they take, by the notes' own records. */
export async function keptUsage(): Promise<{ notes: number; bytes: number }> {
  let bytes = 0;
  const ids = await keptIds();
  for (const id of ids) bytes += (await keptInfo(id))?.bytes ?? 0;
  return { notes: ids.size, bytes };
}

export async function drop(id: string): Promise<void> {
  if (offlineSupported()) await caches.delete(NOTE_CACHE + id);
}

async function fetchOk(url: string): Promise<Response> {
  const r = await fetch(url, { cache: "no-store" });
  // a redirect means the login page answered, and an error page isn't the file
  if (!r.ok || r.redirected) throw new Error(`${url}: HTTP ${r.status}`);
  return r;
}

/** Whatever the editor and the library load that isn't a note: their pages, scripts, PDF.js with all its data
 * (fonts and decoders a page never needed online may be needed offline), and the user's settings. */
async function keepShell(): Promise<void> {
  const shell = await caches.open(SHELL);
  const assets = (await (await fetchOk("/static/offline-assets.json")).json()) as string[];
  const queue = ["/", "/api/notes", "/api/folders", "/api/account", "/api/settings", ...assets];
  const worker = async () => {
    for (let url = queue.shift(); url; url = queue.shift()) {
      if (url.startsWith("/static/pdfjs/") && (await shell.match(url))) continue; // the rest may be newer
      await shell.put(url, await fetchOk(url));
    }
  };
  await Promise.all(Array.from({ length: 6 }, worker));
}

/** Reads a response whole, reporting bytes as they arrive. */
async function download(r: Response, progress?: (done: number, total: number) => void): Promise<Blob> {
  const total = Number(r.headers.get("Content-Length")) || 0;
  if (!r.body || !progress) return r.blob();
  const reader = r.body.getReader();
  const parts: Uint8Array[] = [];
  let done = 0;
  for (;;) {
    const { done: end, value } = await reader.read();
    if (end) break;
    parts.push(value);
    done += value.byteLength;
    progress(done, total);
  }
  return new Blob(parts as BlobPart[], { type: r.headers.get("Content-Type") ?? "application/pdf" });
}

interface InkPayload {
  meta: { bg: string };
  ink: { pages: { images?: { file: string }[] }[] };
}

/** Keeps a note on this device, or brings a kept one up to date: everything but the PDF is fetched again, and
 * the PDF only when its version changed. `modified` is the library listing's. */
export async function keep(
  id: string,
  modified: number,
  progress?: (done: number, total: number) => void,
): Promise<Kept> {
  if (!offlineSupported() || !NOTE_ID.test(id)) throw new Error("offline copies need a newer browser");
  void navigator.storage?.persist?.(); // ask the browser not to clear kept notes when space runs low
  const fresh = !(await caches.has(NOTE_CACHE + id));
  const before = fresh ? null : await keptInfo(id);
  try {
    await keepShell();
    const cache = await caches.open(NOTE_CACHE + id);
    const base = `/n/${id}/`;
    const inkResponse = await fetchOk(`${base}ink`);
    const payload = (await inkResponse.clone().json()) as InkPayload;
    const bg = new URL(payload.meta.bg, location.origin + base);
    const v = bg.searchParams.get("v") ?? "";
    let bytes = 0;
    const put = async (url: string, r: Response) => {
      const blob = await r.blob();
      bytes += blob.size;
      await cache.put(url, new Response(blob, { headers: r.headers }));
    };
    await put(`${base}ink`, inkResponse);
    const images = payload.ink.pages.flatMap((p) => p.images ?? []).map((im) => `${base}img/${im.file}`);
    for (const url of [base, `${base}chapters`, `${base}textbox`, `/api/notes/${id}/thumb.png`, ...images]) {
      await put(url, await fetchOk(url));
    }
    const key = pdfKey(id, v);
    const held = await cache.match(key);
    if (held && before?.v === v) bytes += (await held.blob()).size;
    else {
      const blob = await download(await fetchOk(bg.pathname + bg.search), progress);
      await cache.put(key, new Response(blob, { headers: { "Content-Type": "application/pdf" } }));
      bytes += blob.size;
      if (before && before.v !== v) await cache.delete(pdfKey(id, before.v));
    }
    const kept: Kept = { id, modified, bytes, v };
    await cache.put(
      manifestKey(id),
      new Response(JSON.stringify(kept), { headers: { "Content-Type": "application/json" } }),
    );
    return kept;
  } catch (e) {
    if (fresh) await drop(id); // half a note would show blank pages offline
    throw e;
  }
}

/** After the library loads online: drops kept notes the server no longer lists (deleted, or moved to another
 * account), and refreshes those whose ink changed since they were kept. */
export async function syncKept(listing: { id: string; modified: number }[]): Promise<void> {
  const byId = new Map(listing.map((n) => [n.id, n.modified]));
  for (const id of await keptIds()) {
    const modified = byId.get(id);
    if (modified === undefined) await drop(id);
    else if ((await keptInfo(id))?.modified !== modified) await keep(id, modified).catch(() => {});
  }
}
