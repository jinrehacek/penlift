// "Keep offline" in the editor's settings menu: the same copy the library's card menu keeps (see offline.ts).
import { formatBytes } from "../common";
import { drop, keep, keptInfo, offlineSupported } from "../offline";
import { NOTE_CACHE, NOTE_ID } from "../offline-keys";
import { S, status } from "./state";
import type { Ink, Meta } from "./types";

const id = location.pathname.split("/")[2] ?? "";
export const offlineHere = { available: false, kept: false };

/** Learns whether this note is kept; a kept copy of an older background PDF is brought up to date. */
export async function initKeep(library: boolean, bg: string) {
  if (!library || !offlineSupported() || !NOTE_ID.test(id)) return;
  offlineHere.available = true;
  const info = await keptInfo(id);
  offlineHere.kept = !!info;
  const v = new URL(bg, location.href).searchParams.get("v") ?? "";
  if (!info || !navigator.onLine) return;
  if (info.v !== v) void keep(id, info.modified).catch(() => {});
  else {
    const held = await caches.match("ink", { cacheName: NOTE_CACHE + id });
    if (held?.headers.get("X-Ink-Version") !== S.META.version) void fetch("ink").catch(() => {});
  }
}

export async function toggleKept() {
  if (offlineHere.kept) {
    await drop(id);
    offlineHere.kept = false;
    status("removed the offline copy");
    return;
  }
  status("keeping this note on this device…", true);
  try {
    // modified 0: the library refreshes the copy once on its next visit, which is cheap without the PDF
    const k = await keep(id, 0, (done, total) =>
      status(`keeping offline · ${total ? `${Math.round((100 * done) / total)}%` : formatBytes(done)}`, true),
    );
    offlineHere.kept = true;
    status(`opens without a connection now · ${formatBytes(k.bytes)}`);
  } catch {
    status("couldn't keep this note offline; check the connection", true);
  }
}

export async function cachedInk() {
  if (!offlineSupported() || !NOTE_ID.test(id)) return null;
  const held = await caches.match("ink", { cacheName: NOTE_CACHE + id });
  return held ? ((await held.json()) as { meta: Meta; ink: Ink }) : null;
}

// A kept copy must stay complete. Apply the exact patch that landed, never the editor's empty placeholders.
export async function rememberSaved(body: string, previous: string) {
  if (!offlineHere.kept) return;
  const held = await cachedInk();
  if (!held || held.meta.version !== previous) {
    await fetch("ink"); // the service worker refreshes the full copy
    return;
  }
  const patch = JSON.parse(body) as Pick<Ink, "snap"> & { pages: Record<number, Ink["pages"][number]> };
  Object.assign(held.ink.pages, patch.pages);
  if ("snap" in patch) held.ink.snap = patch.snap;
  const cache = await caches.open(NOTE_CACHE + id);
  await cache.put(
    "ink",
    Response.json({ meta: S.META, ink: held.ink }, { headers: { "X-Ink-Version": S.META.version ?? "" } }),
  );
}
