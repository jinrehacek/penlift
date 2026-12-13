// Shared by every page: the CSRF token, typed fetch helpers and the account state.

/** The CSRF token from the cookie the page came with; the server refuses writes without it. */
export const csrf = (): string => document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)?.[1] ?? "";

export const post = (url: string, body?: BodyInit | null): Promise<Response> =>
  fetch(url, { method: "POST", body: body ?? null, headers: { "X-CSRFToken": csrf() } });

/** querySelector that throws instead of returning null: the pages' own elements are always there. */
export function $<T extends Element = HTMLElement>(q: string, root: ParentNode = document): T {
  const el = root.querySelector<T>(q);
  if (!el) throw new Error(`missing element ${q}`);
  return el;
}

export interface Me {
  accounts: boolean;
  user?: { email: string; admin: boolean; password?: boolean; providers?: string[] } | null;
  usage?: number;
  quota?: number;
}

export async function me(): Promise<Me> {
  const r = await fetch("/api/account");
  return r.ok ? ((await r.json()) as Me) : { accounts: false };
}

/** Removes everything the service worker cached, so the next person on this device sees nothing of ours. */
export async function clearCaches(): Promise<void> {
  if (!("caches" in window)) return;
  const keys = await caches.keys();
  await Promise.all(keys.map((k) => caches.delete(k)));
}

export async function logout(): Promise<void> {
  await fetch("/_allauth/browser/v1/auth/session", { method: "DELETE", headers: { "X-CSRFToken": csrf() } });
  await clearCaches();
  location.href = "/login";
}

export function formatBytes(n: number): string {
  if (n < 1024 * 1024) return `${Math.ceil(n / 1024)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function registerServiceWorker(): void {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
}

/** What the editor does with changes the user hasn't saved: save them a moment after each edit, ask on
 * leaving the note, or neither. Kept in the user's settings, so it follows them to every device. */
export type UnsavedPref = "autosave" | "ask" | "discard";
export const UNSAVED_DEFAULT: UnsavedPref = "autosave";

/** Changes some of the user's settings. The server stores the whole object, so read it first and keep the rest;
 * if it can't be read, write nothing rather than replace it with the patch alone. Within one page the changes
 * apply in order; two tabs changing settings at the same moment can still race. */
let settingsQueue: Promise<boolean> = Promise.resolve(true);
export function updateSettings(patch: Record<string, unknown>): Promise<boolean> {
  // one read-and-write at a time, or two quick changes would both read the old object and one would be lost
  settingsQueue = settingsQueue.then(() => writeSettings(patch));
  return settingsQueue;
}
async function writeSettings(patch: Record<string, unknown>): Promise<boolean> {
  try {
    const r = await fetch("/api/settings");
    if (!r.ok) return false;
    const current = (await r.json()) as Record<string, unknown>;
    return (await post("/api/settings", JSON.stringify({ ...current, ...patch }))).ok;
  } catch {
    return false;
  }
}
