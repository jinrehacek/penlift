// The library page: the user's folders and notes as cards, upload by button or drop (folders included), moving
// cards between folders by drag or menu, and the card menus.
import { $, csrf, formatBytes, logout, type Me, me, post, registerServiceWorker } from "./common";

interface NoteCard {
  id: string;
  name: string;
  modified: number;
  folder: string | null;
  pages?: number;
  strokes?: number;
}

interface Folder {
  id: string;
  name: string;
  parent: string | null;
}

/** A card being dragged onto a folder: its kind and id travel in the drag data under this type. */
const CARD = "application/x-penlift-card";
interface Dragged {
  kind: "note" | "folder";
  id: string;
}

/** Selected notes in the order they were picked, which is the order Join puts them in. */
let picked: string[] = [];
let NOTES: NoteCard[] = [];
let FOLDERS: Folder[] = [];
let ME: Me = { accounts: false };
/** The folder on screen, null for the top level. Kept in the URL, so Back and reload return to it. */
let here: string | null = new URLSearchParams(location.search).get("folder");
let toastTimer = 0;
const toast = (t: string, ms = 3000): void => {
  $("#toast").textContent = t;
  clearTimeout(toastTimer);
  if (ms)
    toastTimer = window.setTimeout(() => {
      $("#toast").textContent = "";
    }, ms);
};

function ago(t: number): string {
  const s = Date.now() / 1000 - t;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} d ago`;
  return new Date(t * 1000).toLocaleDateString();
}

const folderById = (id: string | null): Folder | undefined => FOLDERS.find((f) => f.id === id);

/** The folder and the ones above it, top level first. */
function trail(id: string | null): Folder[] {
  const out: Folder[] = [];
  for (let f = folderById(id); f && out.length <= FOLDERS.length; f = folderById(f.parent)) out.unshift(f);
  return out;
}

/** Every folder in tree order with its depth, skipping `without` and what it contains. */
function tree(without?: string): [Folder, number][] {
  const out: [Folder, number][] = [];
  const walk = (parent: string | null, depth: number): void => {
    for (const f of FOLDERS) {
      if (f.parent !== parent || f.id === without) continue;
      out.push([f, depth]);
      walk(f.id, depth + 1);
    }
  };
  walk(null, 0);
  return out;
}

async function load(): Promise<void> {
  const [notes, folders] = await Promise.all([fetch("/api/notes"), fetch("/api/folders")]);
  NOTES = (await notes.json()) as NoteCard[];
  FOLDERS = ((await folders.json()) as Folder[]).sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { numeric: true }),
  );
  if (here && !folderById(here)) go(null, true);
  render();
}

async function loadAccount(): Promise<void> {
  ME = await me();
  const box = $("#account");
  if (!ME.accounts || !ME.user) return;
  box.hidden = false;
  $("#who").textContent = ME.user.email;
  if (ME.quota) {
    const used = ME.usage ?? 0;
    $("#usage").textContent = `${formatBytes(used)} of ${formatBytes(ME.quota)}`;
    $<HTMLElement>("#usagebar span").style.width = `${Math.min(100, (100 * used) / ME.quota)}%`;
  }
}

/** Opens a folder (null: the top level) and records it in the history. */
function go(id: string | null, replace = false): void {
  here = id;
  const url = id ? `/?folder=${encodeURIComponent(id)}` : "/";
  if (replace) history.replaceState(null, "", url);
  else history.pushState(null, "", url);
  $<HTMLInputElement>("#q").value = "";
  render();
}

addEventListener("popstate", () => {
  here = new URLSearchParams(location.search).get("folder");
  render();
});

function render(): void {
  const q = $<HTMLInputElement>("#q").value.trim().toLowerCase();
  renderCrumbs();
  renderPicked();
  // a search looks through every folder; otherwise only what sits in the open one
  const folders = q
    ? FOLDERS.filter((f) => f.name.toLowerCase().includes(q))
    : FOLDERS.filter((f) => f.parent === here);
  const notes = q ? NOTES.filter((n) => n.name.toLowerCase().includes(q)) : NOTES.filter((n) => n.folder === here);
  $("#folders").replaceChildren(...folders.map(folderCard));
  const grid = $("#grid");
  grid.replaceChildren();
  if (!notes.length && !folders.length) {
    const e = document.createElement("div");
    e.className = "empty";
    e.innerHTML = q
      ? "<b>No notes match</b>"
      : here
        ? "<b>This folder is empty</b>Drop notes or folders of them here, or drag notes onto the folder."
        : "<b>No notes yet</b>Drop Samsung Notes .sdocx exports, PDFs or whole folders of them here, or use Upload.";
    grid.appendChild(e);
    return;
  }
  for (const n of notes) grid.appendChild(noteCard(n, q !== ""));
}

// ---------------- selection, joining and taking pages out ----------------
function pick(id: string): void {
  picked = picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id];
  render();
}

function renderPicked(): void {
  picked = picked.filter((id) => NOTES.some((n) => n.id === id)); // deleted meanwhile
  document.body.classList.toggle("picking", picked.length > 0);
  $("#picked").hidden = !picked.length;
  $("#pickcount").textContent = `${picked.length} selected`;
  $<HTMLButtonElement>("#join").disabled = picked.length < 2;
}

const noteById = (id: string): NoteCard | undefined => NOTES.find((n) => n.id === id);

/** Asks the server for a new note made of these parts, in the open folder. Resolves with its id. */
async function compose(parts: { note: string; pages?: number[] }[], name: string, folder = here): Promise<string> {
  const r = await post("/api/compose", JSON.stringify({ parts, name, folder }));
  if (!r.ok) {
    let m = "could not make the note";
    try {
      m = ((await r.json()) as { error?: string }).error || m;
    } catch {}
    throw new Error(m);
  }
  return ((await r.json()) as { id: string }).id;
}

async function join(): Promise<void> {
  const notes = picked.map(noteById).filter((n): n is NoteCard => !!n);
  const name = prompt(`Join ${notes.length} notes, in the order picked, into a new note named`, notes[0]?.name ?? "");
  if (name === null) return;
  toast(`joining ${notes.length} notes…`, 0);
  try {
    await compose(
      notes.map((n) => ({ note: n.id })),
      name,
    );
    picked = [];
    toast(`made “${name || notes[0]?.name}”`);
  } catch (e) {
    toast(e instanceof Error ? e.message : "join failed", 6000);
  }
  await load();
  await loadAccount();
}

/** "1-3, 7, 9-" as 0-based page indices, in the order written; null if it names no page or one past the end. */
function parsePages(text: string, count: number): number[] | null {
  const out: number[] = [];
  for (const raw of text.split(",")) {
    const part = raw.trim();
    if (!part) continue;
    const m = part.match(/^(\d*)\s*[-–]\s*(\d*)$/) ?? part.match(/^(\d+)()$/);
    if (!m) return null;
    const a = m[1] ? Number(m[1]) : 1;
    const b = part.includes("-") || part.includes("–") ? (m[2] ? Number(m[2]) : count) : a;
    if (a < 1 || b > count || a > b) return null;
    for (let p = a; p <= b; p++) out.push(p - 1);
  }
  return out.length ? out : null;
}

async function takePages(n: NoteCard): Promise<void> {
  const count = n.pages ?? 0;
  const text = prompt(`Pages of “${n.name}” to copy into a new note (1–${count}), e.g. 1-3, 7`);
  if (!text) return;
  const pages = parsePages(text, count);
  if (!pages) {
    toast(`no such pages: “${text}” (the note has ${count})`, 6000);
    return;
  }
  toast("copying pages…", 0);
  try {
    await compose([{ note: n.id, pages }], `${n.name} (p. ${text.replace(/\s+/g, "")})`);
    toast("made a new note from those pages");
  } catch (e) {
    toast(e instanceof Error ? e.message : "could not copy the pages", 6000);
  }
  await load();
  await loadAccount();
}

interface Chapter {
  title: string;
  level: number;
  page: number;
  end: number;
}

/** One note per chapter, in a new folder named after the note. Uses the outermost bookmark level that has more
 * than one chapter, and keeps pages before the first chapter as their own note. */
async function splitByChapters(n: NoteCard): Promise<void> {
  const r = await fetch(`/n/${n.id}/chapters`);
  const all = r.ok ? ((await r.json()) as Chapter[]) : [];
  const levels = [...new Set(all.map((c) => c.level))].sort((a, b) => a - b);
  const level = levels.find((l) => all.filter((c) => c.level === l).length > 1);
  if (level === undefined) {
    toast("this note has no chapters to split by", 6000);
    return;
  }
  const chapters = all.filter((c) => c.level === level);
  const parts: [string, number[]][] = [];
  const first = chapters[0]?.page ?? 0;
  if (first > 0) parts.push(["Front matter", [...Array(first).keys()]]);
  for (const c of chapters)
    parts.push([c.title || "Untitled", Array.from({ length: c.end - c.page }, (_, i) => c.page + i)]);
  if (!confirm(`Copy “${n.name}” into ${parts.length} notes, one per chapter, in a new folder?`)) return;
  const folder = await newFolder(n.name, here);
  if (!folder) {
    toast("could not make the folder", 6000);
    return;
  }
  let done = 0;
  try {
    // The library lists the newest note first, so the last chapter is made first and the first chapter last:
    // the folder then reads in the book's order. The numbers keep that order clear once notes get edited.
    const width = String(parts.length).length;
    for (let i = parts.length - 1; i >= 0; i--) {
      const [title, pages] = parts[i] ?? ["", []];
      toast(`splitting: ${done} of ${parts.length} done`, 0);
      await compose([{ note: n.id, pages }], `${String(i + 1).padStart(width, "0")} ${title}`, folder);
      done++;
    }
    toast(`split into ${done} notes`);
  } catch (e) {
    toast(`${e instanceof Error ? e.message : "split failed"} after ${done} of ${parts.length}`, 8000);
  }
  await load();
  await loadAccount();
}

function renderCrumbs(): void {
  const nav = $("#crumbs");
  nav.replaceChildren();
  const crumb = (label: string, id: string | null): void => {
    if (nav.childElementCount) {
      const s = document.createElement("span");
      s.className = "sep";
      s.textContent = "›";
      nav.appendChild(s);
    }
    const b = document.createElement("button");
    b.textContent = label;
    b.onclick = () => go(id);
    dropTarget(b, id);
    nav.appendChild(b);
  };
  crumb("All notes", null);
  for (const f of trail(here)) crumb(f.name, f.id);
}

const FOLDER_ICON = `<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2z"/></svg>`;
const MORE = `<button class="more" title="More"><svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>`;

function folderCard(f: Folder): HTMLElement {
  const a = document.createElement("a");
  a.className = "folder";
  a.href = `/?folder=${encodeURIComponent(f.id)}`;
  a.innerHTML = `${FOLDER_ICON}<div class="meta"><div class="name"></div><div class="sub"></div></div>${MORE}`;
  $(".name", a).textContent = f.name;
  a.title = trail(f.id)
    .map((t) => t.name)
    .join(" › ");
  const notes = NOTES.filter((n) => n.folder === f.id).length;
  const subs = FOLDERS.filter((g) => g.parent === f.id).length;
  const bits: string[] = [];
  if (notes) bits.push(`${notes} ${notes === 1 ? "note" : "notes"}`);
  if (subs) bits.push(`${subs} ${subs === 1 ? "folder" : "folders"}`);
  $(".sub", a).textContent = bits.join(" · ") || "empty";
  a.onclick = (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return; // let the browser open a new tab
    e.preventDefault();
    go(f.id);
  };
  $<HTMLButtonElement>(".more", a).onclick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    folderMenu(e.currentTarget as HTMLElement, f);
  };
  draggable(a, { kind: "folder", id: f.id });
  dropTarget(a, f.id);
  return a;
}

function noteCard(n: NoteCard, showFolder: boolean): HTMLElement {
  const a = document.createElement("a");
  a.className = "card";
  a.href = `/n/${n.id}/`;
  a.innerHTML = `<div class="thumb"></div><div class="meta"><div class="name"></div><div class="sub"></div></div>${MORE}<button class="pick" title="Select"></button>`;
  const order = picked.indexOf(n.id);
  if (order >= 0) {
    a.classList.add("picked");
    $(".pick", a).textContent = String(order + 1);
  }
  $<HTMLButtonElement>(".pick", a).onclick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    pick(n.id);
  };
  a.addEventListener("click", (e) => {
    // with a selection going, a click (or Ctrl/Shift+click at any time) adds or removes a card
    if (!picked.length && !e.shiftKey && !e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    pick(n.id);
  });
  $(".thumb", a).style.backgroundImage = `url(/api/notes/${n.id}/thumb.png)`;
  $(".name", a).textContent = n.name;
  a.title = n.name;
  const bits: string[] = [];
  if (showFolder && n.folder) bits.push(folderById(n.folder)?.name ?? "");
  if (n.pages) bits.push(`${n.pages} pages`);
  if (n.strokes) bits.push(`${n.strokes} strokes`);
  bits.push(ago(n.modified));
  $(".sub", a).textContent = bits.join(" · ");
  $<HTMLButtonElement>(".more", a).onclick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    noteMenu(e.currentTarget as HTMLElement, n);
  };
  draggable(a, { kind: "note", id: n.id });
  return a;
}

// ---------------- moving cards ----------------
function draggable(el: HTMLElement, what: Dragged): void {
  el.draggable = true;
  el.addEventListener("dragstart", (e) => {
    e.dataTransfer?.setData(CARD, JSON.stringify(what));
    if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
  });
}

function dropTarget(el: HTMLElement, folder: string | null): void {
  const carries = (e: DragEvent): boolean => !!e.dataTransfer && [...e.dataTransfer.types].includes(CARD);
  el.addEventListener("dragover", (e) => {
    if (!carries(e)) return;
    e.preventDefault();
    e.stopPropagation();
    el.classList.add("target");
  });
  el.addEventListener("dragleave", () => el.classList.remove("target"));
  el.addEventListener("drop", (e) => {
    if (!carries(e)) return;
    e.preventDefault();
    e.stopPropagation();
    el.classList.remove("target");
    try {
      void move(JSON.parse(e.dataTransfer?.getData(CARD) ?? "") as Dragged, folder);
    } catch {}
  });
}

async function move(what: Dragged, folder: string | null): Promise<void> {
  // The id may come from drag data, which another page can set: only a card of this library gets a request.
  const id = what.kind === "note" ? NOTES.find((n) => n.id === what.id)?.id : folderById(what.id)?.id;
  if (!id || (what.kind === "folder" && id === folder)) return;
  const r =
    what.kind === "note"
      ? await post(`/api/notes/${id}/move`, JSON.stringify({ folder }))
      : await post(`/api/folders/${id}/move`, JSON.stringify({ parent: folder }));
  if (!r.ok) toast(what.kind === "folder" ? "a folder can't go inside itself" : "move failed");
  await load();
}

/** A menu of the folders to move something into. */
function moveMenu(anchor: HTMLElement, what: Dragged, from: string | null): void {
  const items: MenuItem[] = [["All notes (top level)", () => move(what, null), from === null ? "disabled" : undefined]];
  for (const [f, depth] of tree(what.kind === "folder" ? what.id : undefined))
    items.push([`${" ".repeat(depth + 1)}${f.name}`, () => move(what, f.id), f.id === from ? "disabled" : undefined]);
  showMenu(anchor, items);
}

// ---------------- menus ----------------
type MenuItem = [string, () => void | Promise<void>, ("danger" | "disabled")?];

function closeMenu(): void {
  for (const m of document.querySelectorAll(".menu")) m.remove();
}

function showMenu(anchor: HTMLElement, items: MenuItem[]): void {
  closeMenu();
  const m = document.createElement("div");
  m.className = "menu";
  for (const [label, fn, cls] of items) {
    const b = document.createElement("button");
    b.textContent = label;
    if (cls === "disabled") b.disabled = true;
    else if (cls) b.className = cls;
    b.onclick = (e) => {
      e.stopPropagation();
      closeMenu();
      void fn();
    };
    m.appendChild(b);
  }
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect();
  m.style.top = `${Math.max(8, Math.min(r.bottom + 6, innerHeight - m.offsetHeight - 8))}px`;
  m.style.left = `${Math.max(8, Math.min(innerWidth - m.offsetWidth - 8, r.right - m.offsetWidth))}px`;
}

function noteMenu(btn: HTMLElement, n: NoteCard): void {
  const trashNote = ME.accounts
    ? `Delete “${n.name}”? This can't be undone.`
    : `Delete “${n.name}”? It moves to the library's trash folder.`;
  showMenu(btn, [
    [
      "Open",
      () => {
        location.href = `/n/${n.id}/`;
      },
    ],
    ["Export PDF", () => exportNote(n)],
    [
      "Rename",
      async () => {
        const name = prompt("Name", n.name);
        if (!name || name === n.name) return;
        await post(`/api/notes/${n.id}/rename`, JSON.stringify({ name }));
        await load();
      },
    ],
    ["Move to…", () => moveMenu(btn, { kind: "note", id: n.id }, n.folder)],
    ["Select", () => pick(n.id)],
    ["New note from pages…", () => takePages(n)],
    ["Split by chapters", () => splitByChapters(n)],
    [
      "Delete",
      async () => {
        if (!confirm(trashNote)) return;
        await post(`/api/notes/${n.id}/delete`);
        toast(ME.accounts ? "deleted" : "moved to trash");
        await load();
        await loadAccount();
      },
      "danger",
    ],
  ]);
}

function folderMenu(btn: HTMLElement, f: Folder): void {
  const into = folderById(f.parent)?.name ?? "All notes";
  showMenu(btn, [
    ["Open", () => go(f.id)],
    [
      "Rename",
      async () => {
        const name = prompt("Folder name", f.name);
        if (!name || name === f.name) return;
        await post(`/api/folders/${f.id}/rename`, JSON.stringify({ name }));
        await load();
      },
    ],
    ["Move to…", () => moveMenu(btn, { kind: "folder", id: f.id }, f.parent)],
    [
      "Delete folder",
      async () => {
        if (!confirm(`Delete the folder “${f.name}”? Its notes and folders move to “${into}”.`)) return;
        await post(`/api/folders/${f.id}/delete`);
        await load();
      },
      "danger",
    ],
  ]);
}

addEventListener("click", (e) => {
  if (!(e.target instanceof Element) || !e.target.closest(".menu")) closeMenu();
});

async function newFolder(name: string, parent: string | null): Promise<string | null> {
  const r = await post("/api/folders", JSON.stringify({ name, parent }));
  return r.ok ? ((await r.json()) as { id: string }).id : null;
}

async function exportNote(n: NoteCard): Promise<void> {
  toast(`exporting “${n.name}”…`, 0);
  const r = await post(`/n/${n.id}/export`, "{}");
  if (!r.ok) {
    toast("export failed");
    return;
  }
  const j = (await r.json()) as { url: string; name: string };
  const a = document.createElement("a");
  a.href = `/n/${n.id}/${j.url}`;
  a.download = j.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(`downloaded ${j.name}`);
}

// ---------------- upload ----------------
/** A file to upload and the folders it sat in, relative to what the user dropped or picked. */
interface Pending {
  file: File;
  dirs: string[];
}

const NOTE_FILE = /\.(sdocx|pdf)$/i;
const AT_ONCE = 3; // the worker decodes a handful of files at a time; the rest wait here rather than time out

/** Walks dropped folders. The entries must have been taken from the drop event before its first await. */
async function collect(entries: FileSystemEntry[], dirs: string[] = []): Promise<Pending[]> {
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
async function makeFolders(items: Pending[], dest: string | null): Promise<Map<string, string | null>> {
  const ids = new Map<string, string | null>([["", dest]]);
  for (const { dirs } of items)
    for (let i = 1; i <= dirs.length; i++) {
      const key = dirs.slice(0, i).join("/");
      if (ids.has(key)) continue;
      const parent = ids.get(dirs.slice(0, i - 1).join("/")) ?? null;
      const name = folderName(dirs[i - 1] ?? "");
      const existing = FOLDERS.find((f) => f.parent === parent && f.name === name);
      const id = existing?.id ?? (await newFolder(name, parent));
      if (!id) throw new Error(`could not make the folder “${name}”`);
      ids.set(key, id);
    }
  return ids;
}

function placeholder(f: File): HTMLElement {
  const card = document.createElement("div");
  card.className = "card uploading";
  card.innerHTML = `<div class="thumb">waiting…</div><div class="bar"></div><div class="meta"><div class="name"></div><div class="sub">${(f.size / 1e6).toFixed(1)} MB</div></div>`;
  $(".name", card).textContent = f.name;
  const grid = $("#grid");
  grid.querySelector(".empty")?.remove();
  grid.prepend(card);
  return card;
}

/** Sends one file; resolves with the server's error message, or null when it became a note. */
function send(f: File, folder: string | null, card: HTMLElement | null): Promise<string | null> {
  return new Promise((done) => {
    const x = new XMLHttpRequest();
    x.open("POST", "/api/upload");
    x.setRequestHeader("X-Filename", encodeURIComponent(f.name));
    x.setRequestHeader("X-CSRFToken", csrf());
    if (folder) x.setRequestHeader("X-Folder", folder);
    if (card) $(".thumb", card).textContent = "uploading…";
    x.upload.onprogress = (e) => {
      if (card && e.lengthComputable) $(".bar", card).style.width = `${(100 * e.loaded) / e.total}%`;
    };
    x.upload.onload = () => {
      if (card) $(".thumb", card).textContent = "decoding…";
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

/** Uploads into `dest`, the folder that was open when the user dropped or picked the files: reading a big
 * dropped folder takes a while, and the user may open another one meanwhile. */
async function upload(all: Pending[], dest: string | null): Promise<void> {
  const ok = all.filter((p) => NOTE_FILE.test(p.file.name));
  const skipped = all.length - ok.length;
  if (!ok.length) {
    toast("only .sdocx and .pdf files");
    return;
  }
  let ids: Map<string, string | null>;
  try {
    ids = await makeFolders(ok, dest);
  } catch (e) {
    toast(e instanceof Error ? e.message : "upload failed", 6000);
    return;
  }
  if (ids.size > 1) await load(); // show the new folders while their notes upload
  // files for the open folder get a card each; the ones going into subfolders only count in the toast
  const queue = ok.map((p) => ({ ...p, card: p.dirs.length || dest !== here ? null : placeholder(p.file) }));
  const failed: string[] = [];
  let finished = 0;
  const progress = (): void => {
    if (ok.length > 1) toast(`uploading: ${finished} of ${ok.length} done`, 0);
  };
  progress();
  const lane = async (): Promise<void> => {
    for (let p = queue.shift(); p; p = queue.shift()) {
      const error = await send(p.file, ids.get(p.dirs.join("/")) ?? null, p.card);
      if (error) failed.push(`${p.file.name}: ${error}`);
      finished++;
      progress();
    }
  };
  await Promise.all(Array.from({ length: Math.min(AT_ONCE, ok.length) }, lane));
  const notes: string[] = [];
  if (failed.length === 1) notes.push(failed[0] ?? "");
  else if (failed.length) notes.push(`${failed.length} files failed, first: ${failed[0]}`);
  if (skipped)
    notes.push(`skipped ${skipped === 1 ? "1 file that isn't" : `${skipped} files that aren't`} .sdocx or .pdf`);
  if (notes.length) toast(notes.join("; "), 8000);
  else if (ok.length > 1) toast(`added ${ok.length} notes`);
  else $("#toast").textContent = "";
  await load();
  await loadAccount();
}

const loose = (files: FileList | File[]): Pending[] => [...files].map((file) => ({ file, dirs: [] }));

const fileInput = $<HTMLInputElement>("#file");
const dirInput = $<HTMLInputElement>("#dir");
$("#up").onclick = (e) => {
  e.stopPropagation();
  showMenu($("#up"), [
    ["Files…", () => fileInput.click()],
    ["Folder…", () => dirInput.click()],
  ]);
};
fileInput.onchange = () => {
  if (fileInput.files) void upload(loose(fileInput.files), here);
  fileInput.value = "";
};
dirInput.onchange = () => {
  // webkitRelativePath is "Picked/sub/file.pdf": the picked folder and the ones under it
  const items = [...(dirInput.files ?? [])].map((file) => ({
    file,
    dirs: file.webkitRelativePath.split("/").slice(0, -1),
  }));
  dirInput.value = "";
  if (items.length) void upload(items, here);
};
$("#newfolder").onclick = async () => {
  const name = prompt("Folder name");
  if (!name?.trim()) return;
  if (!(await newFolder(name, here))) toast("could not make the folder");
  await load();
};
$("#q").oninput = render;
$("#join").onclick = () => void join();
$("#pickmove").onclick = (e) => {
  e.stopPropagation();
  const items: MenuItem[] = [["All notes (top level)", () => moveMany(null)]];
  for (const [f, depth] of tree()) items.push([`${"\u2003".repeat(depth + 1)}${f.name}`, () => moveMany(f.id)]);
  showMenu($("#pickmove"), items);
};
$("#pickclear").onclick = () => {
  picked = [];
  render();
};
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && picked.length) {
    picked = [];
    render();
  }
});
async function moveMany(folder: string | null): Promise<void> {
  for (const id of picked) await post(`/api/notes/${id}/move`, JSON.stringify({ folder }));
  picked = [];
  await load();
}
$("#logout").onclick = () => void logout();
const carriesFiles = (e: DragEvent): boolean => !!e.dataTransfer && [...e.dataTransfer.types].includes("Files");
let depth = 0;
addEventListener("dragenter", (e) => {
  if (carriesFiles(e)) {
    depth++;
    document.body.classList.add("dragging");
  }
});
addEventListener("dragleave", (e) => {
  if (carriesFiles(e) && --depth <= 0) {
    depth = 0;
    document.body.classList.remove("dragging");
  }
});
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => {
  e.preventDefault();
  depth = 0;
  document.body.classList.remove("dragging");
  if (!carriesFiles(e) || !e.dataTransfer) return; // a card dropped outside any folder
  // Take the entries now: the drop's item list is emptied once this handler returns.
  const entries = [...e.dataTransfer.items]
    .map((it) => (it.kind === "file" ? it.webkitGetAsEntry() : null))
    .filter((it): it is FileSystemEntry => it !== null);
  const dest = here;
  if (entries.length)
    void collect(entries).then(
      (items) => upload(items, dest),
      () => toast("could not read the dropped folder", 6000),
    );
  else void upload(loose(e.dataTransfer.files), dest);
});
registerServiceWorker();
void loadAccount();
void load();
