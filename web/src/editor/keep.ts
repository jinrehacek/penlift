// "Keep offline" in the editor's settings menu: the same copy the library's card menu keeps (see offline.ts).
import { formatBytes } from "../common";
import { drop, keep, keptInfo, offlineSupported } from "../offline";
import { NOTE_CACHE, NOTE_ID } from "../offline-keys";
import { S, status } from "./state";

const id = location.pathname.split("/")[2] ?? "";
export const offlineHere = { available: false, kept: false };

/** Learns whether this note is kept; a kept copy of an older background PDF is brought up to date. */
export async function initKeep(library: boolean, bg: string) {
  if (!library || !offlineSupported() || !NOTE_ID.test(id)) return;
  offlineHere.available = true;
  const info = await keptInfo(id);
  offlineHere.kept = !!info;
  const v = new URL(bg, location.href).searchParams.get("v") ?? "";
  if (info && info.v !== v && navigator.onLine) void keep(id, info.modified).catch(() => {});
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

/** After the server took a save: the kept copy gets the same ink, so reading it offline later shows this session
 * and a save from it doesn't look like a change made elsewhere. `body` is the JSON the server took. */
export function rememberSaved(body: string) {
  if (!offlineHere.kept) return;
  const json = `{"meta":${JSON.stringify(S.META)},"ink":${body}}`;
  void caches
    .open(NOTE_CACHE + id)
    .then((c) => c.put(`/n/${id}/ink`, new Response(json, { headers: { "Content-Type": "application/json" } })));
}
