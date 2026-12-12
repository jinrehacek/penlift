import { csrf, post } from "../common";
export type Destination = string | null;
export interface NoteCard {
  id: string;
  name: string;
  source: string;
  modified: number;
  folder: string | null;
  pages?: number;
  strokes?: number;
}

export interface Folder {
  id: string;
  name: string;
  parent: string | null;
  created?: number;
  color?: string;
}

export const byName = (a: { name: string }, b: { name: string }) =>
  a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" });
export function pathTo(folders: Folder[], id: Destination) {
  const path: Folder[] = [];
  for (let f = folders.find((f) => f.id === id); f && path.length < folders.length; ) {
    path.unshift(f);
    const parent = f.parent;
    f = folders.find((candidate) => candidate.id === parent);
  }
  return path;
}
export async function request(url: string, data?: object) {
  const r = await (data ? post(url, JSON.stringify(data)) : fetch(url));
  if (!r.ok) {
    const error = (await r.json().catch(() => ({}))) as { error?: string };
    throw new Error(error.error || (r.status === 401 ? "Sign in again to continue." : "Request failed. Try again."));
  }
  return r;
}
export async function read<T>(url: string, data?: object): Promise<T> {
  return (await request(url, data)).json();
}
export async function newFolder(name: string, parent: Destination) {
  return (await read<{ id: string }>("/api/folders", { name, parent })).id;
}
export function download(href: string, name: string) {
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
}
export async function combine(
  parts: { note: string; pages?: number[] }[],
  name: string,
  folder: Destination,
  pdf = false,
) {
  const r = await request("/api/compose", { parts, name, folder, download: pdf });
  if (pdf) {
    const url = URL.createObjectURL(await r.blob());
    download(url, `${name}.pdf`);
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
}
/** "1-3, 7, 9-" as 0-based page indices, in the order written; null if it names no page or one past the end. */
export function parsePages(text: string, count: number): number[] | null {
  const out: number[] = [];
  for (const raw of text.split(",")) {
    const part = raw.trim();
    if (!part) continue;
    const m = part.match(/^(\d*)\s*[-–]\s*(\d*)$/) ?? part.match(/^(\d+)()$/);
    if (!m) return null;
    const a = m[1] ? Number(m[1]) : 1;
    const b = part.includes("-") || part.includes("–") ? (m[2] ? Number(m[2]) : count) : a;
    if (part === "-" || part === "–" || out.length + b - a + 1 > 10000 || a < 1 || b > count || a > b) return null;
    for (let p = a; p <= b; p++) out.push(p - 1);
  }
  return out.length ? out : null;
}

interface Chapter {
  title: string;
  level: number;
  page: number;
  end: number;
}

export async function chapters(id: string) {
  const all = await read<Chapter[]>(`/n/${id}/chapters`);
  const levels = [...new Set(all.map((c) => c.level))].sort((a, b) => a - b);
  const level = levels.find((l) => all.filter((c) => c.level === l).length > 1);
  if (level === undefined) {
    return [];
  }
  const chapters = all.filter((c) => c.level === level);
  const parts: [string, number[]][] = [];
  const first = chapters[0]?.page ?? 0;
  if (first > 0) parts.push(["Front matter", [...Array(first).keys()]]);
  for (const c of chapters)
    parts.push([c.title || "Untitled", Array.from({ length: c.end - c.page }, (_, i) => c.page + i)]);
  return parts;
}
/** A file to upload and the folders it sat in, relative to what the user dropped or picked. */
export interface Pending {
  file: File;
  dirs: string[];
}

const NOTE_FILE = /\.(sdocx|pdf)$/i;
const AT_ONCE = 3; // the worker decodes a handful of files at a time; the rest wait here rather than time out

/** Walks dropped folders. The entries must have been taken from the drop event before its first await. */
export async function collect(entries: FileSystemEntry[], dirs: string[] = []): Promise<Pending[]> {
  const out: Pending[] = [];
  for (const entry of entries) {
    if (entry.isFile) {
      const file = await new Promise<File>((ok, fail) => (entry as FileSystemFileEntry).file(ok, fail));
      out.push({ file, dirs });
    } else if (entry.isDirectory) {
      const reader = (entry as FileSystemDirectoryEntry).createReader();
      const children: FileSystemEntry[] = [];
      for (;;) {
        // each call hands back the next batch (about 100), then an empty one
        const batch = await new Promise<FileSystemEntry[]>((ok, fail) => reader.readEntries(ok, fail));
        if (!batch.length) break;
        children.push(...batch);
      }
      out.push(...(await collect(children, [...dirs, entry.name])));
    }
  }
  return out;
}

/** A folder name as the server stores it (library.folder_name): whitespace collapsed, at most 200 characters. */
const folderName = (s: string): string =>
  [...s.split(/\s+/).filter(Boolean).join(" ")].slice(0, 200).join("") || "Folder";

/** The folder for each dropped path, made under `dest`. A folder of the same name is reused, so dropping more
 * lectures into "Lectures" adds to it. */
async function makeFolders(
  folders: Folder[],
  items: Pending[],
  dest: string | null,
): Promise<Map<string, string | null>> {
  const ids = new Map<string, string | null>([["", dest]]);
  for (const { dirs } of items)
    for (let i = 1; i <= dirs.length; i++) {
      const key = dirs.slice(0, i).join("/");
      if (ids.has(key)) continue;
      const parent = ids.get(dirs.slice(0, i - 1).join("/")) ?? null;
      const name = folderName(dirs[i - 1] ?? "");
      const existing = folders.find((f) => f.parent === parent && f.name === name);
      const id = existing?.id ?? (await newFolder(name, parent));
      if (!id) throw new Error(`could not make the folder “${name}”`);
      if (!existing) folders.push({ name, parent, id });
      ids.set(key, id);
    }
  return ids;
}

/** Sends one file; resolves with the server's error message, or null when it became a note. */
function send(f: File, folder: string | null, progress: (fraction: number) => void): Promise<string | null> {
  return new Promise((done) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/upload");
    x.setRequestHeader("X-Filename", encodeURIComponent(f.name));
    x.setRequestHeader("X-CSRFToken", csrf());
    if (folder) x.setRequestHeader("X-Folder", folder);

    x.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(e.loaded / e.total);
    };
    x.upload.onload = () => {
      progress(1);
    };
    x.onload = () => {
      if (x.status === 200) return done(null);
      let m = "upload failed";
      try {
        m = (JSON.parse(x.responseText) as { error?: string }).error || m;
      } catch {}
      done(m);
    };
    x.onerror = () => done("upload failed");
    x.send(f);
  });
}

export async function upload(all: Pending[], dest: Destination, folders: Folder[], report: (text: string) => void) {
  const queue = all.filter((p) => NOTE_FILE.test(p.file.name));
  const total = queue.length;
  const skipped = all.length - total;
  if (!total) throw new Error("No PDF or Samsung Notes files found.");
  const ids = await makeFolders([...folders], queue, dest);
  const errors: string[] = [];
  let done = 0;
  async function lane() {
    for (let item = queue.shift(); item; item = queue.shift()) {
      const file = item.file;
      report(`Importing ${done + 1} of ${total} · ${file.name}`);
      const error = await send(file, ids.get(item.dirs.join("/")) ?? null, (fraction) => {
        report(
          `${done} of ${total} imported · ${file.name} · ${fraction === 1 ? "Processing…" : `${Math.floor(fraction * 100)}%`}`,
        );
      });
      if (error) errors.push(`${file.name} · ${error}`);
      done++;
    }
  }
  await Promise.all(Array.from({ length: Math.min(AT_ONCE, total) }, lane));
  return [`Imported ${done - errors.length} of ${total}`, skipped ? `Skipped ${skipped} unsupported` : "", ...errors]
    .filter(Boolean)
    .join(" · ");
}
