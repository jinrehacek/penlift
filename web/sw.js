// Minimal service worker: makes the app installable and keeps the app shell available offline.
// Notes, page images and saves always go to the server (network first, never served stale).
const SHELL = "penlift-shell-v1";
const ASSETS = ["/icon.svg", "/icon-192.png", "/icon-512.png", "/manifest.webmanifest"];
self.addEventListener("install", (e) => e.waitUntil(caches.open(SHELL).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(
  caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== SHELL).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (ASSETS.includes(u.pathname)) { e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request))); return; }
  if (e.request.mode === "navigate") {  // pages: network first, cached copy when offline
    e.respondWith(fetch(e.request).then((r) => { const c = r.clone(); caches.open(SHELL).then((k) => k.put(e.request, c)); return r; })
      .catch(() => caches.match(e.request)));
  }
});
