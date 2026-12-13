// The outline reserves each page's space. Only the saved page and pages near the viewport need paths.
import { csrf } from "../common";
import { cachedInk } from "./keep";
import { S } from "./state";
import type { Ink, InkOutline, InkPage, Meta } from "./types";

export let SUMMARY: Pick<InkOutline, "colors" | "tops"> = { colors: {}, tops: [] };
const loaded = new Set<number>();
export const isLoaded = (i: number) => loaded.has(i);

export async function openInk() {
  let response: Response;
  try {
    response = await fetch("ink/outline");
  } catch (error) {
    const held = await cachedInk();
    if (!held) throw error;
    S.META = held.meta;
    S.INK = held.ink;
    S.INK.pages.forEach((p, i) => {
      loaded.add(i);
      for (const s of p.strokes) SUMMARY.colors[s.color] = (SUMMARY.colors[s.color] ?? 0) + 1;
    });
    return;
  }
  if (!response.ok) throw new Error(String(response.status));
  const o = (await response.json()) as InkOutline;
  S.META = o.meta;
  S.INK = { ...o.ink, pages: o.ink.pages.map((p) => ({ ...p, strokes: [] })) };
  SUMMARY = { colors: o.colors, tops: o.tops };
}

function take(i: number, page: InkPage) {
  if (loaded.has(i)) return; // a second response must never replace a local edit
  S.INK.pages[i] = page;
  loaded.add(i);
}

export class VersionChanged extends Error {}

export async function ensure(i: number) {
  if (isLoaded(i)) return;
  const version = S.META.version;
  let r: Response;
  try {
    r = await fetch(`ink/pages?page=${i}`, { headers: { "If-Match": version ?? "" } });
  } catch (error) {
    // The connection dropped after opening a kept note.
    const held = await cachedInk();
    if (!held || held.meta.version !== S.META.version) throw error;
    held.ink.pages.forEach((p, k) => {
      take(k, p);
    });
    return;
  }
  if (r.status === 409) throw new VersionChanged();
  if (!r.ok) throw new Error(String(r.status));
  take(i, (await r.json()) as InkPage);
}

// Changing text snap is a whole-note operation. Keep unsaved pages when filling the gaps.
export async function loadAll() {
  if (loaded.size === S.INK.pages.length) return;
  const r = await fetch("ink");
  if (!r.ok) throw new Error(String(r.status));
  const { meta, ink } = (await r.json()) as { meta: Meta; ink: Ink };
  if (meta.version !== S.META.version || ink.pages.length !== S.INK.pages.length) throw new VersionChanged();
  ink.pages.forEach((p, i) => {
    take(i, p);
  });
}

let snapChanged = false;
const changed = new Set<number>();
export function markDirty(i: number) {
  if (i >= 0) {
    changed.add(i);
    return;
  }
  snapChanged = true;
  for (const k of S.INK.pages.keys()) changed.add(k);
}

export function saveRequest() {
  const pages = Object.fromEntries(
    [...changed].map((i) => {
      if (!isLoaded(i)) throw new Error("Cannot save an unloaded page");
      return [i, S.INK.pages[i]];
    }),
  );
  return {
    method: "POST",
    headers: { "X-CSRFToken": csrf(), "If-Match": S.META.version ?? "" },
    body: JSON.stringify({ pages, snap: snapChanged ? S.INK.snap : undefined }),
  };
}

export function saved() {
  changed.clear();
  snapChanged = false;
}
