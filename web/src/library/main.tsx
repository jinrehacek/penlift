import {
  ArrowDownWideNarrow,
  Check,
  ChevronRight,
  CloudUpload,
  FolderPlus,
  LayoutGrid,
  List,
  Search,
  Settings,
  Upload,
  X,
} from "lucide-react";
import { type DragEvent, type PointerEvent, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { formatBytes, logout, type Me, me, registerServiceWorker } from "../common";
import { type Action, Actions, type Entry, endpoint, isNote, move, type Task, TaskDialog } from "./actions";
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
  upload,
} from "./files";

const locationFolder = () => new URLSearchParams(location.search).get("folder");
const folderUrl = (id: Destination) => (id ? `/?folder=${encodeURIComponent(id)}` : "/");
/** What follows the pointer while notes or a folder are moved: the thumbnail or folder icon and a label. */
function dragGhost(source: HTMLElement, items: Entry[]) {
  const ghost = document.createElement("div");
  ghost.className = "drag-ghost";
  const art = source.querySelector(".thumb, .folder-icon")?.cloneNode(true);
  if (art) ghost.append(art);
  const label = document.createElement("span");
  label.textContent = items.length > 1 ? `${items.length} notes` : (items[0]?.name ?? "");
  ghost.append(label);
  document.body.append(ghost);
  return ghost;
}
// Blocked site storage throws on access; the view choice is a convenience, so the library works without it.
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
const date = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
function App() {
  const [notes, setNotes] = useState<NoteCard[]>([]);
  const [folders, setFolders] = useState<Directory[]>([]);
  const [account, setAccount] = useState<Me>({ accounts: false });
  const [here, setHere] = useState(locationFolder);
  const [query, search] = useState("");
  const [ready, setReady] = useState(false);
  const [sort, setSort] = useState("recent");
  const [grid, setGrid] = useState(() => stored("libraryView") !== "list");
  const [selected, select] = useState<string[]>([]);
  const [task, setTask] = useState<Task>();
  const [notice, notify] = useState("");
  const [progress, setProgress] = useState("");
  const [dropping, highlight] = useState(false);
  const [importOpen, showImport] = useState(false);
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
  const picked = notes.filter((n) => selected.includes(n.id));
  const visible = rows.map((n) => n.id);
  const full = visible.length > 0 && visible.every((id) => selected.includes(id));
  const refresh = useCallback(async () => {
    const token = ++generation.current;
    try {
      const [list, dirs, info] = await Promise.all([
        read<NoteCard[]>("/api/notes"),
        read<Directory[]>("/api/folders"),
        me(),
      ]);
      if (token !== generation.current) return;
      setNotes(list);
      setFolders(dirs.sort(byName));
      setAccount(info);
      setReady(true);
      select((prev) => prev.filter((id) => list.some((n) => n.id === id)));
      const active = locationFolder();
      if (active && !dirs.some((f) => f.id === active)) {
        history.replaceState(null, "", "/");
        setHere(null);
      }
    } catch {
      notify("Couldn’t load the library. Reload to try again.");
    }
  }, []);
  const go = useCallback((id: Destination, push = true) => {
    if (push) history.pushState(null, "", folderUrl(id));
    setHere(id);
    search("");
    showImport(false);
    window.scrollTo(0, 0);
  }, []);
  useEffect(() => {
    void refresh();
    const back = () => go(locationFolder(), false);
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, [refresh, go]);
  function all() {
    select(full ? selected.filter((id) => !visible.includes(id)) : [...new Set([...selected, ...visible])]);
  }
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (task || e.target instanceof HTMLInputElement || document.querySelector('[role="menu"]')) return;
      if (e.key === "Escape") {
        select([]);
        showImport(false);
      }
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
    const targets = [...document.querySelectorAll<HTMLElement>("[data-note]")].map((el) => ({
      id: el.dataset.note ?? "",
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
    showImport(false);
    notify("");
    const report = (msg: string) => setProgress(`${title} · ${msg}`);
    report("Reading files…");
    try {
      notify(await upload(await items, here, folders, report));
    } catch (e) {
      notify(e instanceof Error ? e.message : "Import failed.");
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
      ghost ??= dragGhost(source, items);
      ghost.style.transform = `translate(${ev.clientX + 14}px, ${ev.clientY + 12}px)`;
      last = ev;
      cancelAnimationFrame(frame);
      track();
    }
    function stop() {
      cancelAnimationFrame(frame);
      source.classList.remove("moving");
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
        .catch((e) => notify(e.message))
        .finally(refresh);
    }
    window.addEventListener("pointermove", update);
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", stop);
    window.addEventListener("blur", stop);
    window.addEventListener("keydown", cancel);
  }
  async function exportPdf(n: NoteCard) {
    notify("Preparing PDF…");
    try {
      const data = await read<{ url: string; name: string }>(`/n/${n.id}/export`, {});
      download(`/n/${n.id}/${data.url}`, data.name);
      notify("");
    } catch {
      notify("Couldn’t export the PDF. Try again.");
    }
  }
  function entry(item: Entry) {
    const note = isNote(item);
    const href = note ? `/n/${item.id}/` : folderUrl(item.id);
    const checked = note && selected.includes(item.id);
    const items = checked ? picked : [item];
    const actions: Action[] = [
      {
        label: "Open",
        run: () => {
          if (note) location.href = href;
          else go(item.id);
        },
      },
    ];
    if (note) {
      actions.push(
        { label: "Open in new tab", run: () => window.open(href, "_blank", "noopener") },
        { label: checked ? "Deselect" : "Select", run: () => toggle(item.id) },
      );
      if (checked && picked.length > 1)
        actions.push({ label: "Combine documents", run: () => setTask({ kind: "combine", items: picked }) });
      actions.push(
        { label: "Export PDF", run: () => void exportPdf(item) },
        { label: "Copy pages", run: () => setTask({ kind: "copy", item }) },
        { label: "Split by chapters", run: () => setTask({ kind: "split", item }) },
      );
    }
    actions.push(
      { label: "Rename", run: () => setTask({ kind: "rename", item }) },
      {
        label: items.length > 1 ? `Move ${items.length} notes` : "Move to…",
        run: () => setTask({ kind: "move", items }),
      },
      { label: note ? "Delete note" : "Delete folder", run: () => setTask({ kind: "delete", item }) },
    );
    const count = note
      ? item.pages
      : notes.filter((n) => n.folder === item.id).length + folders.filter((f) => f.parent === item.id).length;
    const detail = `${count ?? 0} ${note ? "page" : "item"}${count === 1 ? "" : "s"}`;
    return (
      <div
        key={item.id}
        className={`entry ${note ? "note" : "folder"} ${checked ? "chosen" : ""}`}
        data-note={note ? item.id : undefined}
        data-destination={note ? undefined : item.id}
      >
        <Actions actions={actions} name={item.name}>
          {note && (
            <button
              type="button"
              className="pick"
              aria-label={`Select ${item.name}`}
              aria-pressed={checked}
              onClick={(e) => toggle(item.id, e.shiftKey)}
            >
              <span>{checked && <Check />}</span>
            </button>
          )}
          <a
            href={href}
            draggable={false}
            onPointerDown={(e) => beginMove(e, items)}
            onKeyDown={(e) => {
              if (note && e.key === " ") {
                e.preventDefault();
                toggle(item.id, e.shiftKey);
              }
            }}
            onClick={(e) => {
              if (moved.current && e.detail) {
                e.preventDefault();
                return;
              }
              if (note && (e.shiftKey || e.ctrlKey || e.metaKey || picked.length)) {
                e.preventDefault();
                toggle(item.id, e.shiftKey);
              }
              if (!note && !e.metaKey && !e.ctrlKey) {
                e.preventDefault();
                go(item.id);
              }
            }}
          >
            {note ? (
              <img draggable={false} className="thumb" loading="lazy" src={`${endpoint(item)}/thumb.png`} alt="" />
            ) : (
              <svg aria-hidden="true" className="folder-icon" viewBox="0 0 56 50">
                <path fill="#4389df" d="M2 9a5 5 0 0 1 5-5h11c5 0 5 6 10 6h21a5 5 0 0 1 5 5v25H2Z" />
                <path
                  fill="#a2cdf7"
                  d="M2 20a4 4 0 0 1 4-4h14c4 0 4-3 8-3h21a5 5 0 0 1 5 5v23a5 5 0 0 1-5 5H7a5 5 0 0 1-5-5Z"
                />
              </svg>
            )}
            <div className="entry-name">
              {item.name}
              <small>
                {term && note ? `${pathTo(folders, item.folder).at(-1)?.name ?? "Library"} · ` : ""}
                {detail}
                {note && item.strokes ? ` · ${item.strokes} strokes` : ""}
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
  const picker = (
    <div className="flex flex-wrap gap-2 justify-center">
      <button type="button" className="secondary" onClick={() => files.current?.click()}>
        Choose files
      </button>
      <button type="button" className="secondary" onClick={() => directory.current?.click()}>
        Choose folder
      </button>
    </div>
  );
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
            aria-label="Search library"
            placeholder="Search notes and folders"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        <div className="flex items-center gap-2">
          <button
            className="primary"
            type="button"
            disabled={!!progress}
            aria-expanded={importOpen}
            onClick={() => showImport(!importOpen)}
          >
            <Upload />
            Import
          </button>
          <a href="/settings" className="icon" aria-label="Settings" title="Settings">
            <Settings />
          </a>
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
      <main onPointerDown={rectangle}>
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <nav className="flex flex-wrap items-center min-w-0" aria-label="Folder path">
            {[null, ...path].map((f) => (
              <div key={f?.id ?? "root"} className="crumb">
                <button type="button" data-destination={f?.id ?? ""} onClick={() => go(f?.id ?? null)}>
                  {f?.name ?? "Library"}
                </button>
                {(term || here !== (f?.id ?? null)) && <ChevronRight />}
              </div>
            ))}
            {term && <span>Search results</span>}
          </nav>
          <div className="flex items-center gap-1 ml-auto">
            <button type="button" className="quiet" onClick={() => setTask({ kind: "new" })}>
              <FolderPlus />
              New folder
            </button>
            <button
              type="button"
              className="icon"
              aria-pressed={!grid}
              aria-label="List view"
              title="List view"
              onClick={() => {
                setGrid(false);
                store("libraryView", "list");
              }}
            >
              <List />
            </button>
            <button
              type="button"
              className="icon"
              aria-pressed={grid}
              aria-label="Gallery view"
              title="Gallery view"
              onClick={() => {
                setGrid(true);
                store("libraryView", "grid");
              }}
            >
              <LayoutGrid />
            </button>
          </div>
        </div>
        {account.user && (
          <div className="flex items-center gap-2 flex-wrap">
            <a href="/account" className="muted text-sm wrap-anywhere">
              {account.user.email} · {formatBytes(account.usage ?? 0)} of {formatBytes(account.quota ?? 0)}
            </a>
            <button type="button" className="quiet" onClick={() => void logout()}>
              Log out
            </button>
          </div>
        )}
        {(importOpen || (!term && ready && !subfolders.length && !rows.length && !progress)) && (
          <div className="import">
            <CloudUpload />
            <strong>Drop files or folders into {title}</strong>
            <p>Samsung Notes (.sdocx) and PDF files</p>
            {picker}
          </div>
        )}
        {(progress || notice) && (
          <div className="status" role="status">
            <span>{progress || notice}</span>
            {!progress && (
              <button type="button" className="icon" aria-label="Dismiss" onClick={() => notify("")}>
                <X />
              </button>
            )}
          </div>
        )}
        {!ready && !notice && <p>Loading library…</p>}
        {subfolders.length > 0 && (
          <section>
            <h2>Folders</h2>
            <div className={grid ? "folders gallery" : "folders"}>{subfolders.map(entry)}</div>
          </section>
        )}
        {ready && term && !subfolders.length && !rows.length && (
          <p className="my-12 muted">No matching notes or folders.</p>
        )}
        {rows.length > 0 && (
          <section>
            <div className="tools">
              <h2>
                Notes <span className="muted">{rows.length}</span>
              </h2>
              <button type="button" className="select-all" onClick={all}>
                {full ? "Deselect all" : "Select all"}
              </button>
              <label className="sort">
                <ArrowDownWideNarrow />
                <select aria-label="Sort notes" value={sort} onChange={(e) => setSort(e.target.value)}>
                  <option value="recent">Newest first</option>
                  <option value="oldest">Oldest first</option>
                  <option value="name">Name</option>
                </select>
              </label>
            </div>
            <div className={grid ? (selected.length ? "tiles picking" : "tiles") : "rows"}>{rows.map(entry)}</div>
          </section>
        )}
      </main>
      {picked.length > 0 && (
        <div className="selection">
          <strong>{picked.length} selected</strong>
          <button type="button" className="quiet" onClick={() => setTask({ kind: "move", items: picked })}>
            Move
          </button>
          <button
            type="button"
            className="primary"
            disabled={picked.length < 2}
            onClick={() => setTask({ kind: "combine", items: picked })}
          >
            Combine
          </button>
          <button type="button" className="icon" aria-label="Clear selection" onClick={() => select([])}>
            <X />
          </button>
        </div>
      )}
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
