// Cache names and keys that the pages (offline.ts) and the service worker (sw.ts) share. No DOM types here:
// the service worker compiles against the WebWorker library.

/** The app shell, the static files and the last library listing. A new name drops the old copy. */
export const SHELL = "penlift-shell-v3";
/** One cache per note kept on this device: the cache existing is what "kept" means. */
export const NOTE_CACHE = "penlift-note-";
export const NOTE_ID = /^[A-Za-z0-9_-]{12}$/;

/** The kept note's own record: when its ink last changed on the server, its size and the PDF version held. */
export const manifestKey = (id: string) => `/n/${id}/offline.json`;
/** The background PDF, held under its version, not its file name: the viewing copy (view.pdf) and the original
 * (bg.pdf) of one version show the same pages, and the server switches between them. */
export const pdfKey = (id: string, v: string) => `/n/${id}/offline.pdf?v=${encodeURIComponent(v)}`;

export interface Kept {
  id: string;
  /** the listing's `modified` when it was saved: a newer one means the ink changed elsewhere */
  modified: number;
  /** bytes held, PDF included */
  bytes: number;
  /** the background PDF's version */
  v: string;
}
