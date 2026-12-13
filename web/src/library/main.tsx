import * as Drop from "@radix-ui/react-dropdown-menu";
import {
  ArrowDownWideNarrow,
  Check,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CloudDownload,
  CloudOff,
  CloudUpload,
  Copy,
  FileDown,
  FileUp,
  FolderInput,
  FolderOpen,
  FolderPlus,
  FolderUp,
  House,
  Layers,
  LayoutGrid,
  List,
  LogOut,
  Pencil,
  Scissors,
  Search,
  Settings,
  Shield,
  SquareArrowOutUpRight,
  Trash2,
  Upload,
  UserRound,
  X,
} from "lucide-react";
import { type DragEvent, type PointerEvent, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { formatBytes, logout, type Me, me, registerServiceWorker } from "../common";
import { drop as dropKept, keep, keptIds, keptUsage, offlineSupported, syncKept } from "../offline";
import { type Action, Actions, type Entry, endpoint, FolderArt, isNote, move, type Task, TaskDialog } from "./actions";
import {
  byName,
  collect,
  type Destination,
  type Folder as Directory,
  download,
  type NoteCard,
  type Pending,
  pathTo,
  read,
  request,
  upload,
} from "./files";

const locationFolder = () => new URLSearchParams(location.search).get("folder");
const folderUrl = (id: Destination) => (id ? `/?folder=${encodeURIComponent(id)}` : "/");
const artOf = (id: string) => document.querySelector(`[data-pick="${CSS.escape(id)}"] :is(.thumb, .folder-icon)`);
/** What follows the pointer while notes or folders are moved. The gallery stacks the moved items' own art, one
 * layer per item up to three, with the grabbed one on top; the list shows a small label. */
function dragGhost(source: HTMLElement, items: Entry[], grid: boolean) {
  const ghost = document.createElement("div");
  const art = source.querySelector(".thumb, .folder-icon")?.cloneNode(true);
  if (grid) {
    ghost.className = "drag-card";
    const grabbed = source.closest<HTMLElement>("[data-pick]")?.dataset.pick;
    const ids = [grabbed, ...items.map((i) => i.id).filter((id) => id !== grabbed)].slice(0, 3);
    ids.forEach((id, i) => {
      const layer = document.createElement("div");
      layer.className = "layer";
      layer.style.cssText = `z-index:${3 - i};transform:translate(${i * 7}px,${i * 7}px) rotate(${i * 2.5}deg)`;
      const copy = id ? artOf(id)?.cloneNode(true) : undefined;
      if (copy) layer.append(copy);
      ghost.append(layer);
    });
    if (items.length > 1) {
      const count = document.createElement("span");
      count.textContent = String(items.length);
      ghost.append(count);
    }
  } else {
    ghost.className = "drag-ghost";
    if (art) ghost.append(art);
    const label = document.createElement("span");
    label.textContent = items.length > 1 ? `${items.length} items` : (items[0]?.name ?? "");
    ghost.append(label);
  }
  document.body.append(ghost);
  return ghost;
}
// Blocked site storage throws on access; view and sort choices are conveniences, so the library works without them.
function stored(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function store(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {}
}
const SORTS = { recent: "Newest first", oldest: "Oldest first", name: "Name" } as const;
type Sort = keyof typeof SORTS;
const date = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
type Notice = { text: string; keep: boolean };

function AccountMenu({ account }: { account: Me }) {
  const user = account.user;
  if (!user) return null;
  const used = account.usage ?? 0;
  const quota = account.quota || 1;
  return (
    <Drop.Root>
      <Drop.Trigger className="avatar" aria-label={`Account: ${user.email}`} title={user.email}>
        {user.email.slice(0, 1).toUpperCase()}
      </Drop.Trigger>
      <Drop.Portal>
        <Drop.Content className="menu account" align="end" sideOffset={6} collisionPadding={8}>
          <div className="who">
            <strong>{user.email}</strong>
            <div className={used >= quota ? "meter full" : "meter"}>
              <span style={{ width: `${Math.min(100, (100 * used) / quota)}%` }} />
            </div>
            <small>
              {formatBytes(used)} of {formatBytes(quota)} used
            </small>
          </div>
          <Drop.Separator className="separator" />
          <Drop.Item className="item" onSelect={() => location.assign("/account")}>
            <UserRound />
            Account
          </Drop.Item>
          {user.admin && (
            <Drop.Item className="item" onSelect={() => location.assign("/admin/")}>
              <Shield />
              Server admin
            </Drop.Item>
          )}
          <Drop.Item className="item" onSelect={() => void logout()}>
            <LogOut />
            Log out
          </Drop.Item>
        </Drop.Content>
      </Drop.Portal>
    </Drop.Root>
  );
}

function App() {
  const [notes, setNotes] = useState<NoteCard[]>([]);
  const [folders, setFolders] = useState<Directory[]>([]);
  const [account, setAccount] = useState<Me>({ accounts: false });
  const [here, setHere] = useState(locationFolder);
  const [query, search] = useState("");
  const [ready, setReady] = useState(false);
  const [sort, setSortState] = useState<Sort>(() => {
    const saved = stored("librarySort");
    return saved && saved in SORTS ? (saved as Sort) : "recent";
  });
  const [grid, setGrid] = useState(() => stored("libraryView") !== "list");
  const [selected, select] = useState<string[]>([]);
  const [task, setTask] = useState<Task>();
  const [notice, setNotice] = useState<Notice>();
  const [progress, setProgress] = useState("");
  const [kept, setKept] = useState<Set<string>>(new Set());
  const [online, setOnline] = useState(() => navigator.onLine);
  const [dropping, highlight] = useState(false);
  const [box, setBox] = useState<DOMRect>();
  const files = useRef<HTMLInputElement>(null),
    directory = useRef<HTMLInputElement>(null);
  const anchor = useRef<string | null>(null);
  const moved = useRef(false);
  const generation = useRef(0);
  const importing = useRef(false);
  const path = pathTo(folders, here);
  const title = path.at(-1)?.name ?? "Library";
  const term = query.trim().toLowerCase();
  const subfolders = folders.filter((f) => (term ? f.name.toLowerCase().includes(term) : f.parent === here));
  const rows = notes.filter((n) => (term ? n.name.toLowerCase().includes(term) : n.folder === here));
  if (sort === "name") rows.sort(byName);
  if (sort === "oldest") rows.reverse();
  // folders come from the server by name; the date sorts go by when each was made
  if (sort !== "name") subfolders.sort((a, b) => ((b.created ?? 0) - (a.created ?? 0)) * (sort === "oldest" ? -1 : 1));
  const entries: Entry[] = [...subfolders, ...rows];
  const visible = entries.map((e) => e.id);
  const picked = [...folders, ...notes].filter((e) => selected.includes(e.id));
  const pickedNotes = picked.filter(isNote);
  const noteIds = rows.map((n) => n.id);
  const full = noteIds.length > 0 && noteIds.every((id) => selected.includes(id));
  const notify = useCallback((text: string, keep = false) => setNotice(text ? { text, keep } : undefined), []);
  useEffect(() => {
    if (!notice || notice.keep) return;
    const timer = setTimeout(() => setNotice(undefined), 5000);
    return () => clearTimeout(timer);
  }, [notice]);
  const refresh = useCallback(async () => {
    const token = ++generation.current;
    try {
      const [list, dirs, info] = await Promise.all([
        read<NoteCard[]>("/api/notes"),
        read<Directory[]>("/api/folders"),
        me(),
      ]);
      if (token !== generation.current) return;
      setKept(await keptIds());
      if (navigator.onLine) void syncKept(list).then(async () => setKept(await keptIds()));
      setNotes(list);
      setFolders(dirs.sort(byName));
      setAccount(info);
      setReady(true);
      select((prev) => prev.filter((id) => list.some((n) => n.id === id) || dirs.some((f) => f.id === id)));
      const active = locationFolder();
      if (active && !dirs.some((f) => f.id === active)) {
        history.replaceState(null, "", "/");
        setHere(null);
      }
    } catch {
      notify("Couldn’t load the library. Reload to try again.", true);
    }
  }, [notify]);
  const go = useCallback((id: Destination, push = true) => {
    if (push) history.pushState(null, "", folderUrl(id));
    setHere(id);
    search("");
    window.scrollTo(0, 0);
  }, []);
  useEffect(() => {
    void refresh();
    const back = () => go(locationFolder(), false);
    const up = () => {
      setOnline(true);
      void refresh();
    };
    const down = () => setOnline(false);
    window.addEventListener("popstate", back);
    window.addEventListener("online", up);
    window.addEventListener("offline", down);
    return () => {
      window.removeEventListener("popstate", back);
      window.removeEventListener("online", up);
      window.removeEventListener("offline", down);
    };
  }, [refresh, go]);
  async function keepNote(item: NoteCard) {
    const what = `Keeping “${item.name}” on this device`;
    setProgress(`${what}…`);
    try {
      const k = await keep(item.id, item.modified, (done, total) =>
        setProgress(`${what} · ${total ? `${Math.round((100 * done) / total)}%` : formatBytes(done)}`),
      );
      const all = await keptUsage();
      setKept(await keptIds());
      notify(
        `“${item.name}” opens without a connection now (${formatBytes(k.bytes)}).` +
          (all.notes > 1 ? ` ${all.notes} kept notes use ${formatBytes(all.bytes)}.` : ""),
      );
    } catch {
      notify(`Couldn’t keep “${item.name}” on this device. Check the connection and try again.`, true);
    } finally {
      setProgress("");
    }
  }
  async function unkeep(item: NoteCard) {
    await dropKept(item.id);
    setKept(await keptIds());
    notify(`Removed the offline copy of “${item.name}”.`);
  }
  function setSort(value: string) {
    if (!(value in SORTS)) return;
    setSortState(value as Sort);
    store("librarySort", value);
  }
  function view(asGrid: boolean) {
    setGrid(asGrid);
    store("libraryView", asGrid ? "grid" : "list");
  }
  function all() {
    select(full ? selected.filter((id) => !noteIds.includes(id)) : [...new Set([...selected, ...noteIds])]);
  }
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (task || e.target instanceof HTMLInputElement || document.querySelector('[role="menu"]')) return;
      if (e.key === "Escape") select([]);
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") {
        e.preventDefault();
        select(visible);
      }
    }
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  });
  function toggle(id: string, range = false) {
    const start = visible.indexOf(anchor.current ?? "");
    const end = visible.indexOf(id);
    if (range && start >= 0)
      select([...new Set([...selected, ...visible.slice(Math.min(start, end), Math.max(start, end) + 1)])]);
    else {
      anchor.current = id;
      select(selected.includes(id) ? selected.filter((v) => v !== id) : [...selected, id]);
    }
  }
  function rectangle(e: PointerEvent<HTMLElement>) {
    if (
      e.pointerType !== "mouse" ||
      e.button !== 0 ||
      (e.target as Element).closest("a,button,input,select,label,.entry,form")
    )
      return;
    const x = e.clientX,
      y = e.clientY;
    const base = e.ctrlKey || e.metaKey ? selected : [];
    const targets = [...document.querySelectorAll<HTMLElement>("[data-pick]")].map((el) => ({
      id: el.dataset.pick ?? "",
      rect: el.getBoundingClientRect(),
    }));
    function draw(ev: globalThis.PointerEvent) {
      const r = new DOMRect(
        Math.min(x, ev.clientX),
        Math.min(y, ev.clientY),
        Math.abs(x - ev.clientX),
        Math.abs(y - ev.clientY),
      );
      if (r.width + r.height < 5) return;
      setBox(r);
      select([
        ...new Set([
          ...base,
          ...targets
            .filter(({ rect: b }) => b.left <= r.right && b.right >= r.left && b.top <= r.bottom && b.bottom >= r.top)
            .map((t) => t.id),
        ]),
      ]);
    }
    function stop() {
      window.removeEventListener("pointermove", draw);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      setBox(undefined);
    }
    window.addEventListener("pointermove", draw);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  }
  async function ingest(items: Promise<Pending[]>) {
    if (importing.current) {
      notify("Wait for this import to finish.");
      return;
    }
    importing.current = true;
    notify("");
    const report = (msg: string) => setProgress(here ? `${title} · ${msg}` : msg);
    report("Reading files…");
    try {
      notify(await upload(await items, here, folders, report), true);
    } catch (e) {
      notify(e instanceof Error ? e.message : "Import failed.", true);
    } finally {
      importing.current = false;
      setProgress("");
      await refresh();
    }
  }
  function drop(e: DragEvent) {
    e.preventDefault();
    highlight(false);
    const dt = e.dataTransfer;
    if (task || !dt.types.includes("Files")) return;
    const entries = [...dt.items].map((it) => it.webkitGetAsEntry?.()).filter((v): v is FileSystemEntry => !!v);
    void ingest(entries.length ? collect(entries) : Promise.resolve([...dt.files].map((file) => ({ file, dirs: [] }))));
  }
  // Keep internal moves separate from OS file drops. Browsers can drag the thumbnail as a file,
  // and a browser's own link-drag gesture may take over before it reaches a folder.
  function beginMove(e: PointerEvent<HTMLAnchorElement>, items: Entry[]) {
    moved.current = false;
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    const source = e.currentTarget;
    const x = e.clientX,
      y = e.clientY;
    let hovered: HTMLElement | null = null;
    let ghost: HTMLElement | null = null;
    let frame = 0;
    let last = e.nativeEvent;
    // In the gallery the card sits under the pointer where it was grabbed, as if it were picked up.
    const held = source.querySelector(".paper, .folder-icon")?.getBoundingClientRect();
    const at = (v: number, lo = 0, size = 1) => Math.min(1, Math.max(0, (v - lo) / size));
    const grab =
      grid && held
        ? [at(x, held.left, held.width) * 96, (at(y, held.top, held.height) * 96 * held.height) / held.width]
        : [-14, -12];
    function track() {
      const { clientX, clientY } = last;
      const next = document.elementFromPoint(clientX, clientY)?.closest<HTMLElement>("[data-destination]") ?? null;
      const id = next?.dataset.destination || null;
      const invalid = items.some((item) => !isNote(item) && pathTo(folders, id).some((f) => f.id === item.id));
      hovered?.classList.remove("target");
      hovered = invalid ? null : next;
      hovered?.classList.add("target");
      const dy = clientY < 72 ? -12 : clientY > innerHeight - 48 ? 12 : 0;
      if (dy) {
        window.scrollBy(0, dy);
        frame = requestAnimationFrame(track);
      }
    }
    function update(ev: globalThis.PointerEvent) {
      if (!moved.current && Math.hypot(ev.clientX - x, ev.clientY - y) < 6) return;
      moved.current = true;
      source.classList.add("moving");
      if (items.length > 1) document.body.classList.add("moving-selection");
      ghost ??= dragGhost(source, items, grid);
      ghost.style.transform = `translate(${ev.clientX - (grab[0] ?? 0)}px, ${ev.clientY - (grab[1] ?? 0)}px)`;
      last = ev;
      cancelAnimationFrame(frame);
      track();
    }
    function stop() {
      cancelAnimationFrame(frame);
      source.classList.remove("moving");
      document.body.classList.remove("moving-selection");
      ghost?.remove();
      hovered?.classList.remove("target");
      window.removeEventListener("pointermove", update);
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", stop);
      window.removeEventListener("blur", stop);
      window.removeEventListener("keydown", cancel);
    }
    function cancel(ev: KeyboardEvent) {
      if (ev.key === "Escape") stop();
    }
    function release(ev: globalThis.PointerEvent) {
      if (moved.current) update(ev);
      stop();
      if (!hovered) return;
      const id = hovered.dataset.destination || null;
      void move(items, id)
        .then(() => {
          select([]);
          notify("Moved");
        })
        .catch((e) => notify(e.message, true))
        .finally(refresh);
    }
    window.addEventListener("pointermove", update);
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", stop);
    window.addEventListener("blur", stop);
    window.addEventListener("keydown", cancel);
  }
  async function exportPdf(n: NoteCard) {
    notify("Preparing PDF…", true);
    try {
      const data = await read<{ url: string; name: string }>(`/n/${n.id}/export`, {});
      download(`/n/${n.id}/${data.url}`, data.name);
      notify("");
    } catch {
      notify("Couldn’t export the PDF. Try again.", true);
    }
  }
  async function paint(folder: Directory, color: string) {
    try {
      await request(`${endpoint(folder)}/color`, { color });
    } catch (e) {
      notify(e instanceof Error ? e.message : "Couldn’t change the color.", true);
    }
    await refresh();
  }
  function entry(item: Entry) {
    const note = isNote(item);
    const href = note ? `/n/${item.id}/` : folderUrl(item.id);
    const checked = selected.includes(item.id);
    const items = checked ? picked : [item];
    const many = items.length > 1;
    const open: Action[] = [
      {
        label: note ? "Open" : "Open folder",
        icon: note ? SquareArrowOutUpRight : FolderOpen,
        run: () => {
          if (note) location.href = href;
          else go(item.id);
        },
      },
    ];
    if (note)
      open.push({
        label: "Open in new tab",
        icon: SquareArrowOutUpRight,
        run: () => window.open(href, "_blank", "noopener"),
      });
    if (note && offlineSupported())
      open.push(
        kept.has(item.id)
          ? { label: "Remove offline copy", icon: CloudOff, run: () => void unkeep(item) }
          : { label: "Keep offline", icon: CloudDownload, run: () => void keepNote(item) },
      );
    open.push({ label: checked ? "Deselect" : "Select", icon: CircleCheck, run: () => toggle(item.id) });
    const make: Action[] = [];
    if (note) {
      if (checked && pickedNotes.length > 1 && pickedNotes.length === picked.length)
        make.push({ label: "Combine documents", icon: Layers, run: () => setTask({ kind: "combine", items: picked }) });
      make.push(
        { label: "Export PDF", icon: FileDown, run: () => void exportPdf(item) },
        { label: "Copy pages", icon: Copy, run: () => setTask({ kind: "copy", item }) },
        { label: "Split by chapters", icon: Scissors, run: () => setTask({ kind: "split", item }) },
      );
    }
    const organize: Action[] = [
      { label: "Rename", icon: Pencil, run: () => setTask({ kind: "rename", item }) },
      {
        label: many ? `Move ${items.length} items` : "Move to…",
        icon: FolderInput,
        run: () => setTask({ kind: "move", items }),
      },
    ];
    const remove: Action[] = [
      {
        label: note ? "Delete note" : "Delete folder",
        icon: Trash2,
        danger: true,
        run: () => setTask({ kind: "delete", item }),
      },
    ];
    const count = note
      ? item.pages
      : notes.filter((n) => n.folder === item.id).length + folders.filter((f) => f.parent === item.id).length;
    const detail = `${count ?? 0} ${note ? "page" : "item"}${count === 1 ? "" : "s"}`;
    return (
      <div
        key={item.id}
        className={`entry ${note ? "note" : "folder"} ${checked ? "chosen" : ""}`}
        data-pick={item.id}
        data-destination={note ? undefined : item.id}
      >
        <Actions
          groups={[open, make, organize, remove]}
          colors={note ? undefined : { value: item.color ?? "", set: (c) => void paint(item, c) }}
          name={item.name}
        >
          <button
            type="button"
            className="pick"
            aria-label={`Select ${item.name}`}
            aria-pressed={checked}
            onClick={(e) => toggle(item.id, e.shiftKey)}
          >
            <span>
              <Check />
            </span>
          </button>
          <a
            href={href}
            draggable={false}
            onPointerDown={(e) => beginMove(e, items)}
            onKeyDown={(e) => {
              if (e.key === " ") {
                e.preventDefault();
                toggle(item.id, e.shiftKey);
              }
            }}
            onClick={(e) => {
              if (moved.current && e.detail) {
                e.preventDefault();
                return;
              }
              // Ctrl, Cmd or Shift select; while picking, a plain click on a note toggles it and a folder still opens
              if (e.shiftKey || e.ctrlKey || e.metaKey || (note && picked.length)) {
                e.preventDefault();
                toggle(item.id, e.shiftKey);
                return;
              }
              if (!note) {
                e.preventDefault();
                go(item.id);
              }
            }}
          >
            {note ? (
              <span className="paper">
                <img draggable={false} className="thumb" loading="lazy" src={`${endpoint(item)}/thumb.png`} alt="" />
              </span>
            ) : (
              <FolderArt color={item.color} />
            )}
            <div className="entry-name">
              {item.name}
              <small>
                {term && note ? `${pathTo(folders, item.folder).at(-1)?.name ?? "Library"} · ` : ""}
                {detail}
                {note && item.strokes ? ` · ${item.strokes} strokes` : ""}
                {note && kept.has(item.id) ? " · offline" : ""}
              </small>
            </div>
            {note && (
              <>
                <span className="kind">
                  {item.source === "source.sdocx" ? "Samsung Notes" : item.source === "source.pdf" ? "PDF" : "Penlift"}
                </span>
                <time>{date.format(item.modified * 1000)}</time>
              </>
            )}
          </a>
        </Actions>
      </div>
    );
  }
  function choose(list: FileList | null) {
    if (list?.length)
      void ingest(
        Promise.resolve([...list].map((file) => ({ file, dirs: file.webkitRelativePath.split("/").slice(0, -1) }))),
      );
  }
  const empty = !term && ready && !subfolders.length && !rows.length && !progress;
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: the whole page accepts file drops alongside keyboard-accessible pickers.
    <div
      className="workspace"
      onDragOver={(e) => {
        e.preventDefault();
        if (e.dataTransfer.types.includes("Files") && !task) highlight(true);
      }}
      onDragLeave={(e) => {
        if (!e.relatedTarget) highlight(false);
      }}
      onDrop={drop}
    >
      <header>
        <a className="brand" href="/">
          <img src="/icon.svg" width="32" height="32" alt="" />
          Penlift
        </a>
        <label className="search">
          <Search />
          <input
            type="search"
            aria-label="Search notes and folders"
            placeholder="Search notes and folders"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        <div className="flex items-center gap-2">
          <Drop.Root>
            <Drop.Trigger className="primary" disabled={!!progress}>
              <Upload />
              Import
              <ChevronDown className="chevron" />
            </Drop.Trigger>
            <Drop.Portal>
              <Drop.Content className="menu" align="end" sideOffset={6} collisionPadding={8}>
                <Drop.Item className="item" onSelect={() => files.current?.click()}>
                  <FileUp />
                  Files…
                </Drop.Item>
                <Drop.Item className="item" onSelect={() => directory.current?.click()}>
                  <FolderUp />
                  Folder…
                </Drop.Item>
                <Drop.Separator className="separator" />
                <p className="hint">
                  PDF and Samsung Notes (.sdocx).
                  <br />
                  Or drop them anywhere on this page.
                </p>
              </Drop.Content>
            </Drop.Portal>
          </Drop.Root>
          <a href="/settings" className="icon" aria-label="Settings" title="Settings">
            <Settings />
          </a>
          <AccountMenu account={account} />
        </div>
      </header>
      <input
        hidden
        ref={files}
        type="file"
        accept=".sdocx,.pdf"
        multiple
        onChange={(e) => {
          choose(e.target.files);
          e.target.value = "";
        }}
      />
      <input
        hidden
        ref={directory}
        type="file"
        {...{ webkitdirectory: "" }}
        multiple
        onChange={(e) => {
          choose(e.target.files);
          e.target.value = "";
        }}
      />
      <main className={selected.length ? "picking" : undefined} onPointerDown={rectangle}>
        <div className="toolbar">
          {(here || term) && (
            <nav aria-label="Folder path">
              {[null, ...path].map((f) => (
                <div key={f?.id ?? "root"} className="crumb">
                  <button
                    type="button"
                    data-destination={f?.id ?? ""}
                    aria-label={f ? undefined : "Library"}
                    title={f ? undefined : "Library"}
                    onClick={() => go(f?.id ?? null)}
                  >
                    {f ? f.name : <House />}
                  </button>
                  {(term || here !== (f?.id ?? null)) && <ChevronRight />}
                </div>
              ))}
              {term && <span className="crumb">Search results</span>}
            </nav>
          )}
          <div className="controls">
            <button
              type="button"
              className="quiet"
              aria-label="New folder"
              title="New folder"
              onClick={() => setTask({ kind: "new" })}
            >
              <FolderPlus />
              <span className="label">New folder</span>
            </button>
            <Drop.Root>
              <Drop.Trigger className="quiet sort" aria-label={`Sort: ${SORTS[sort]}`}>
                <ArrowDownWideNarrow />
                <span>{SORTS[sort]}</span>
                <ChevronDown className="chevron" />
              </Drop.Trigger>
              <Drop.Portal>
                <Drop.Content className="menu" align="end" sideOffset={4} collisionPadding={8}>
                  <Drop.RadioGroup value={sort} onValueChange={setSort}>
                    {Object.entries(SORTS).map(([value, label]) => (
                      <Drop.RadioItem key={value} value={value} className="item">
                        {label}
                        <Drop.ItemIndicator className="tick">
                          <Check />
                        </Drop.ItemIndicator>
                      </Drop.RadioItem>
                    ))}
                  </Drop.RadioGroup>
                </Drop.Content>
              </Drop.Portal>
            </Drop.Root>
            <fieldset className="segmented" aria-label="View">
              <button
                type="button"
                className="icon"
                aria-pressed={!grid}
                aria-label="List view"
                title="List view"
                onClick={() => view(false)}
              >
                <List />
              </button>
              <button
                type="button"
                className="icon"
                aria-pressed={grid}
                aria-label="Gallery view"
                title="Gallery view"
                onClick={() => view(true)}
              >
                <LayoutGrid />
              </button>
            </fieldset>
          </div>
        </div>
        {empty && (
          <div className="import">
            <CloudUpload />
            <strong>{here ? `Drop files or folders into ${title}` : "Drop files or folders here"}</strong>
            <p>Samsung Notes (.sdocx) and PDF files</p>
            <div className="flex flex-wrap gap-2 justify-center">
              <button type="button" className="secondary" onClick={() => files.current?.click()}>
                Choose files
              </button>
              <button type="button" className="secondary" onClick={() => directory.current?.click()}>
                Choose folder
              </button>
            </div>
          </div>
        )}
        {!online && (
          <p className="muted mt-4 flex items-center gap-2">
            <CloudOff size={16} aria-hidden="true" />
            Offline. Showing the notes kept on this device; changes need a connection.
          </p>
        )}
        {!ready && !notice && <p className="muted mt-8">Loading…</p>}
        {subfolders.length > 0 && (
          <section>
            <h2>Folders</h2>
            <div className={grid ? "folders gallery" : "folders rows"}>{subfolders.map(entry)}</div>
          </section>
        )}
        {ready && term && !subfolders.length && !rows.length && (
          <p className="my-12 muted">No matching notes or folders.</p>
        )}
        {rows.length > 0 && (
          <section>
            <div className="heading">
              <h2>
                Notes <span className="muted">{rows.length}</span>
              </h2>
              <button type="button" className="select-all" onClick={all}>
                {full ? "Deselect all" : "Select all"}
              </button>
            </div>
            <div className={grid ? "tiles" : "rows"}>{rows.map(entry)}</div>
          </section>
        )}
      </main>
      <div className="dock">
        {(progress || notice) && (
          <div className="toast" role="status">
            <span>{progress || notice?.text}</span>
            {!progress && (
              <button type="button" className="icon" aria-label="Dismiss" onClick={() => notify("")}>
                <X />
              </button>
            )}
          </div>
        )}
        {picked.length > 0 && (
          <div className="selection">
            <strong>{picked.length} selected</strong>
            <button type="button" className="quiet" onClick={() => setTask({ kind: "move", items: picked })}>
              <FolderInput />
              Move
            </button>
            <button
              type="button"
              className="primary"
              disabled={pickedNotes.length < 2 || pickedNotes.length !== picked.length}
              title={pickedNotes.length !== picked.length ? "Only notes can be combined" : undefined}
              onClick={() => setTask({ kind: "combine", items: picked })}
            >
              <Layers />
              Combine
            </button>
            <button type="button" className="icon" aria-label="Clear selection" onClick={() => select([])}>
              <X />
            </button>
          </div>
        )}
      </div>
      {dropping && <div className="drop">Drop into {title}</div>}
      {box && <div className="marquee" style={{ left: box.x, top: box.y, width: box.width, height: box.height }} />}
      {task && (
        <TaskDialog
          task={task}
          folders={folders}
          here={here}
          accounts={account.accounts}
          close={() => setTask(undefined)}
          refresh={refresh}
          finish={(msg) => {
            setTask(undefined);
            select([]);
            notify(msg);
          }}
        />
      )}
    </div>
  );
}
registerServiceWorker();
const root = document.getElementById("library");
if (root) createRoot(root).render(<App />);
