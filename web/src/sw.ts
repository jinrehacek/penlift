// The service worker: makes the app installable, keeps the app shell available offline, and serves the notes
// kept on this device (offline.ts downloads them) when the network fails.
// Notes that aren't kept always go to the server. A kept note's ink, chapters and text column come from the
// network first and refresh the kept copy; its images and PDF come from the kept copy, since their URLs change
// whenever their content does. Logging out deletes every cache from the page (common.ts).
import { manifestKey, NOTE_CACHE, NOTE_ID, pdfKey, SHELL } from "./offline-keys";

declare const self: ServiceWorkerGlobalScope;

const ASSETS = ["/icon.svg", "/icon-192.png", "/icon-512.png", "/manifest.webmanifest"];
// what the library and the editor load besides notes; kept only while some note is kept
const SHARED = new Set(["/api/notes", "/api/folders", "/api/settings", "/api/account"]);

self.addEventListener("install", (e) => {
  e.waitUntil(
    caches
      .open(SHELL)
      .then((c) => c.addAll(ASSETS))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((ks) =>
        Promise.all(ks.filter((k) => !k.startsWith(NOTE_CACHE) && k !== SHELL).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  );
});

const anyKept = async () => (await caches.keys()).some((k) => k.startsWith(NOTE_CACHE));

/** Network first; a good answer refreshes the copy in `cache`, a failed request gets that copy, or what
 * `offline` makes instead. */
async function networkFirst(
  request: Request,
  cache: string,
  key: string = request.url,
  offline?: () => Promise<Response>,
): Promise<Response> {
  try {
    const r = await fetch(request);
    // a redirect (to the login page) or an error isn't the resource
    if (r.ok && !r.redirected) {
      const copy = r.clone();
      void caches.open(cache).then((c) => c.put(key, copy));
    }
    return r;
  } catch (e) {
    if (offline) return offline();
    const held = await (await caches.open(cache)).match(key);
    if (held) return held;
    throw e;
  }
}

/** The listing while offline: only the notes this device keeps. */
async function keptListing(): Promise<Response> {
  const held = await (await caches.open(SHELL)).match("/api/notes");
  if (!held) return Response.error();
  const kept = new Set(
    (await caches.keys()).filter((k) => k.startsWith(NOTE_CACHE)).map((k) => k.slice(NOTE_CACHE.length)),
  );
  const notes = ((await held.json()) as { id: string }[]).filter((n) => kept.has(n.id));
  return new Response(JSON.stringify(notes), { headers: { "Content-Type": "application/json" } });
}

const RANGE = /^bytes=(\d*)-(\d*)$/;

/** Cuts the bytes a Range header asks for out of a kept PDF, as the server would (views._ranged). */
async function ranged(held: Response, range: string | null): Promise<Response> {
  const blob = await held.blob();
  const size = blob.size;
  const headers = { "Content-Type": "application/pdf", "Accept-Ranges": "bytes" };
  const m = RANGE.exec(range ?? "");
  if (!m || !(m[1] || m[2])) return new Response(blob, { headers: { ...headers, "Content-Length": String(size) } });
  let start: number;
  let end: number;
  if (m[1]) {
    start = Number(m[1]);
    end = Math.min(m[2] ? Number(m[2]) : size - 1, size - 1);
  } else {
    start = Math.max(0, size - Number(m[2]));
    end = size - 1;
  }
  if (start >= size || start > end)
    return new Response(null, { status: 416, headers: { "Content-Range": `bytes */${size}` } });
  return new Response(blob.slice(start, end + 1), {
    status: 206,
    headers: {
      ...headers,
      "Content-Length": String(end - start + 1),
      "Content-Range": `bytes ${start}-${end}/${size}`,
    },
  });
}

async function fromKeptNote(request: Request, id: string, rest: string): Promise<Response> {
  const name = NOTE_CACHE + id;
  if (!(await caches.has(name))) return fetch(request);
  const cache = await caches.open(name);
  const url = new URL(request.url);
  if (rest === "bg.pdf" || rest === "view.pdf") {
    const held = await cache.match(pdfKey(id, url.searchParams.get("v") ?? ""));
    return held ? ranged(held, request.headers.get("Range")) : fetch(request);
  }
  if (rest.startsWith("img/")) return (await cache.match(url.pathname)) ?? fetch(request);
  if (rest === "ink" || rest === "chapters" || rest === "textbox") {
    return networkFirst(request, name, url.pathname);
  }
  return fetch(request);
}

self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (ASSETS.includes(u.pathname)) {
    e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request)));
    return;
  }
  const note = /^\/n\/([^/]+)\/(.+)$/.exec(u.pathname);
  if (note && NOTE_ID.test(note[1]) && u.pathname !== manifestKey(note[1])) {
    e.respondWith(fromKeptNote(e.request, note[1], note[2]));
    return;
  }
  const thumb = /^\/api\/notes\/([^/]+)\/thumb\.png$/.exec(u.pathname);
  if (thumb && NOTE_ID.test(thumb[1])) {
    const name = NOTE_CACHE + thumb[1];
    e.respondWith(
      caches.has(name).then((kept) => (kept ? networkFirst(e.request, name, u.pathname) : fetch(e.request))),
    );
    return;
  }
  if (SHARED.has(u.pathname) && !u.search) {
    e.respondWith(
      anyKept().then((kept) => {
        if (!kept) return fetch(e.request);
        return networkFirst(e.request, SHELL, u.pathname, u.pathname === "/api/notes" ? keptListing : undefined);
      }),
    );
    return;
  }
  // pages and their scripts: network first, cached copy when offline
  if (e.request.mode === "navigate" || u.pathname.startsWith("/static/")) {
    e.respondWith(
      fetch(e.request)
        .then((r) => {
          if (r.ok && !r.redirected) {
            const c = r.clone();
            void caches.open(SHELL).then((k) => k.put(e.request, c));
          }
          return r;
        })
        .catch(() => caches.match(e.request).then((r) => r || Response.error())),
    );
  }
});
