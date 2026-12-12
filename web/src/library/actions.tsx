import * as Context from "@radix-ui/react-context-menu";
import * as Dialog from "@radix-ui/react-dialog";
import * as Drop from "@radix-ui/react-dropdown-menu";
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronRight,
  Ellipsis,
  Folder as FolderIcon,
  GripVertical,
  type LucideIcon,
  Palette,
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  byName,
  chapters,
  combine,
  type Destination,
  type Folder,
  type NoteCard,
  newFolder,
  parsePages,
  pathTo,
  request,
} from "./files";

export type Entry = NoteCard | Folder;
export type Task =
  | { kind: "new" }
  | { kind: "move" | "combine"; items: Entry[] }
  | { kind: "rename" | "delete"; item: Entry }
  | { kind: "copy" | "split"; item: NoteCard };
export type Action = { label: string; icon: LucideIcon; run: () => void; danger?: boolean };
export const isNote = (item: Entry): item is NoteCard => "folder" in item;
export const endpoint = (item: Entry) => `/api/${isNote(item) ? "notes" : "folders"}/${item.id}`;

/** Folder colors as the server names them (library.FOLDER_COLORS): label, back panel, front panel. */
export const FOLDER_COLORS: [string, string, string, string][] = [
  ["", "Blue", "#3f7fd6", "#9cc6f3"],
  ["red", "Red", "#d24a4a", "#f2a3a0"],
  ["orange", "Orange", "#e07a2e", "#f6bd8a"],
  ["yellow", "Yellow", "#d9a600", "#f5d870"],
  ["green", "Green", "#36945a", "#9bd4ac"],
  ["teal", "Teal", "#17938f", "#8ad5cf"],
  ["purple", "Purple", "#7556cf", "#c0b0f0"],
  ["pink", "Pink", "#cf4f8e", "#f0aacb"],
  ["gray", "Gray", "#6f7888", "#c3c8d1"],
];

export function FolderArt({ color }: { color?: string }) {
  const [, , back, front] = FOLDER_COLORS.find(([key]) => key === (color ?? "")) ?? FOLDER_COLORS[0];
  return (
    <svg aria-hidden="true" className="folder-icon" viewBox="0 0 56 50">
      <path fill={back} d="M2 9a5 5 0 0 1 5-5h11c5 0 5 6 10 6h21a5 5 0 0 1 5 5v25H2Z" />
      <path fill={front} d="M2 20a4 4 0 0 1 4-4h14c4 0 4-3 8-3h21a5 5 0 0 1 5 5v23a5 5 0 0 1-5 5H7a5 5 0 0 1-5-5Z" />
    </svg>
  );
}

/** A folder's color picker inside its menu. */
export type Colors = { value: string; set: (color: string) => void };

// The context menu and the dropdown are the same Radix menu underneath, with the same parts and props.
type Kit = typeof Drop;
function Body({ kit: K, groups, colors }: { kit: Kit; groups: Action[][]; colors?: Colors }) {
  return groups
    .filter((g) => g.length)
    .map((group, i) => (
      <K.Group key={group[0]?.label}>
        {i > 0 && <K.Separator className="separator" />}
        {group.map(({ label, icon: Icon, run, danger }) => (
          <K.Item className={danger ? "item danger" : "item"} key={label} onSelect={run}>
            <Icon />
            {label}
          </K.Item>
        ))}
        {colors && i === 0 && (
          <K.Sub>
            <K.SubTrigger className="item">
              <Palette />
              Color
              <ChevronRight className="ml-auto" />
            </K.SubTrigger>
            <K.Portal>
              <K.SubContent className="menu swatches" sideOffset={6} collisionPadding={8}>
                <K.RadioGroup value={colors.value} onValueChange={colors.set}>
                  {FOLDER_COLORS.map(([key, name, back]) => (
                    <K.RadioItem
                      key={name}
                      value={key}
                      className="swatch"
                      aria-label={name}
                      title={name}
                      style={{ background: back }}
                    >
                      <K.ItemIndicator>
                        <Check />
                      </K.ItemIndicator>
                    </K.RadioItem>
                  ))}
                </K.RadioGroup>
              </K.SubContent>
            </K.Portal>
          </K.Sub>
        )}
      </K.Group>
    ));
}

export function Actions({
  groups,
  colors,
  name,
  children,
}: {
  groups: Action[][];
  colors?: Colors;
  name: string;
  children: ReactNode;
}) {
  return (
    <Context.Root>
      <Context.Trigger asChild>
        <div className="entry-body">
          {children}
          <Drop.Root>
            <Drop.Trigger className="icon more" aria-label={`Actions for ${name}`}>
              <Ellipsis />
            </Drop.Trigger>
            <Drop.Portal>
              <Drop.Content className="menu" align="end" sideOffset={4} collisionPadding={8}>
                <Body kit={Drop} groups={groups} colors={colors} />
              </Drop.Content>
            </Drop.Portal>
          </Drop.Root>
        </div>
      </Context.Trigger>
      <Context.Portal>
        <Context.Content className="menu" collisionPadding={8}>
          <Body kit={Context as unknown as Kit} groups={groups} colors={colors} />
        </Context.Content>
      </Context.Portal>
    </Context.Root>
  );
}

export async function move(items: Entry[], folder: Destination) {
  let done = 0;
  for (const item of items) {
    try {
      await request(`${endpoint(item)}/move`, isNote(item) ? { folder } : { parent: folder });
      done++;
    } catch {
      throw new Error(`Moved ${done} of ${items.length}. Couldn’t move “${item.name}”. Check the destination.`);
    }
  }
}

function Order({ notes, set }: { notes: NoteCard[]; set: (items: NoteCard[]) => void }) {
  const drag = useRef<number | null>(null);
  function shift(from: number, to: number) {
    const copy = [...notes];
    const [item] = copy.splice(from, 1);
    copy.splice(to, 0, item);
    set(copy);
  }
  return (
    <>
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <strong>
          {notes.length} chapters · {notes.reduce((n, item) => n + (item.pages ?? 0), 0)} pages
        </strong>
        <div className="flex gap-1">
          <button type="button" className="quiet" onClick={() => set([...notes].sort(byName))}>
            Sort by name
          </button>
          <button
            type="button"
            className="quiet"
            onClick={() => set([...notes].sort((a, b) => a.modified - b.modified))}
          >
            Oldest first
          </button>
        </div>
      </div>
      <ol className="preview">
        {notes.map((n, i) => (
          <li
            key={n.id}
            draggable
            onDragStart={(e) => {
              drag.current = i;
              e.dataTransfer.setData("text/plain", n.id);
            }}
            onDragEnd={() => {
              drag.current = null;
            }}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              if (drag.current !== null) shift(drag.current, i);
              drag.current = null;
            }}
          >
            <GripVertical className="cursor-grab muted" />
            <span className="muted">{i + 1}</span>
            <img src={`${endpoint(n)}/thumb.png`} alt="" />
            <div className="grow min-w-0 wrap-anywhere">
              {n.name}
              <small>{n.pages} pages</small>
            </div>
            <button
              type="button"
              className="icon"
              aria-label={`Move ${n.name} up`}
              disabled={i === 0}
              onClick={() => shift(i, i - 1)}
            >
              <ArrowUp />
            </button>
            <button
              type="button"
              className="icon"
              aria-label={`Move ${n.name} down`}
              disabled={i === notes.length - 1}
              onClick={() => shift(i, i + 1)}
            >
              <ArrowDown />
            </button>
          </li>
        ))}
      </ol>
    </>
  );
}

const titles = {
  new: "New folder",
  move: "Move to",
  rename: "Rename",
  delete: "Delete",
  combine: "Combine documents",
  copy: "Copy pages",
  split: "Split by chapters",
};
interface Props {
  task: Task;
  folders: Folder[];
  here: Destination;
  accounts: boolean;
  close: () => void;
  refresh: () => Promise<void>;
  finish: (message: string) => void;
}
export function TaskDialog({ task, folders, here, accounts, close, refresh, finish }: Props) {
  const { kind } = task;
  const current = pathTo(folders, here).at(-1)?.name ?? "Library";
  const [name, setName] = useState(
    kind === "combine"
      ? here
        ? current
        : "Combined notes"
      : kind === "copy"
        ? `${task.item.name.slice(0, 190)} (copy)`
        : "item" in task
          ? task.item.name
          : "",
  );
  const [notes, setNotes] = useState(() => (kind === "combine" ? task.items.filter(isNote).sort(byName) : []));
  const [dest, setDest] = useState<Destination | undefined>();
  const [range, setRange] = useState("");
  const pages = kind === "copy" ? parsePages(range, task.item.pages ?? 0) : null;
  const [parts, setParts] = useState<[string, number[]][]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [partial, setPartial] = useState(false);
  useEffect(() => {
    if (task.kind === "split")
      void chapters(task.item.id)
        .then(setParts)
        .catch(() => setError("Couldn’t load the chapters."));
  }, [task]);
  const named = kind !== "move" && kind !== "delete";
  const disabled =
    !!busy ||
    partial ||
    (named && !name.trim()) ||
    (kind === "move" && dest === undefined) ||
    (kind === "copy" && !pages) ||
    (kind === "split" && !parts?.length);
  async function submit(pdf: boolean) {
    if (disabled) return;
    setBusy("Working…");
    setError("");
    let result = "";
    let made = 0;
    try {
      switch (task.kind) {
        case "new":
          await newFolder(name, here);
          result = "Folder created";
          break;
        case "rename":
          await request(`${endpoint(task.item)}/rename`, { name });
          result = "Renamed";
          break;
        case "delete":
          await request(`${endpoint(task.item)}/delete`, {});
          result = "Deleted";
          break;
        case "move":
          await move(task.items, dest ?? null);
          result = "Moved";
          break;
        case "combine":
          await combine(
            notes.map((n) => ({ note: n.id })),
            name.trim(),
            here,
            pdf,
          );
          result = pdf ? "PDF ready" : "Combined note created";
          break;
        case "copy":
          if (pages) await combine([{ note: task.item.id, pages }], name, here);
          result = "Pages copied";
          break;
        case "split": {
          if (!parts) return;
          const folder = await newFolder(name, here);
          setPartial(true);
          for (let i = parts.length - 1; i >= 0; i--) {
            const [title, list] = parts[i];
            setBusy(`Creating chapter ${made + 1} of ${parts.length}…`);
            await combine([{ note: task.item.id, pages: list }], title, folder);
            made++;
          }
          result = `Created ${made} notes in ${name}`;
          break;
        }
      }
      finish(result);
    } catch (e) {
      setError(
        (kind === "split" ? `Created ${made} chapters. ` : "") + (e instanceof Error ? e.message : "Request failed."),
      );
    } finally {
      setBusy("");
      await refresh();
    }
  }
  return (
    <Dialog.Root
      open
      onOpenChange={(v) => {
        if (!v && !busy) close();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="overlay" />
        <Dialog.Content className="sheet" aria-describedby={undefined}>
          <div className="flex items-center justify-between">
            <Dialog.Title>{titles[kind]}</Dialog.Title>
            <Dialog.Close disabled={!!busy} className="icon" aria-label="Close">
              <X />
            </Dialog.Close>
          </div>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void submit(false);
            }}
            className="flex flex-col gap-4"
          >
            {named && (
              <label>
                {kind === "split" || kind === "new" ? "Folder name" : "Name"}
                <input
                  className="field mt-1"
                  required
                  maxLength={200}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
            )}
            {kind === "combine" && <Order notes={notes} set={setNotes} />}
            {kind === "delete" && (
              <p className="wrap-anywhere">
                Delete “{task.item.name}”?{" "}
                {isNote(task.item)
                  ? accounts
                    ? "This permanently removes the note."
                    : "The note moves to the server’s trash folder."
                  : `Its contents move to ${pathTo(folders, task.item.parent).at(-1)?.name ?? "Library"}.`}
              </p>
            )}
            {kind === "move" && (
              <div className="preview">
                {[null, ...folders].map((folder) => {
                  const id = folder?.id ?? null;
                  const path = pathTo(folders, id);
                  if (task.items.some((item) => !isNote(item) && path.some((f) => f.id === item.id))) return null;
                  return (
                    <button
                      key={id ?? "root"}
                      type="button"
                      className="destination"
                      aria-pressed={dest === id}
                      onClick={() => setDest(id)}
                    >
                      <FolderIcon />
                      {path.map((f) => f.name).join(" / ") || "Library"}
                    </button>
                  );
                })}
              </div>
            )}
            {kind === "copy" && (
              <>
                <label>
                  Pages of {task.item.name} (1–{task.item.pages})
                  <input
                    className="field mt-1"
                    value={range}
                    onChange={(e) => setRange(e.target.value)}
                    placeholder="1–3, 7, 10–"
                  />
                </label>
                <p className="muted wrap-anywhere">
                  {pages
                    ? `${pages.length} pages in this order · ${pages
                        .slice(0, 50)
                        .map((i) => i + 1)
                        .join(", ")}${pages.length > 50 ? "…" : ""}`
                    : range
                      ? "Check your range. You can copy up to 10,000 pages."
                      : "Enter page numbers or ranges separated by commas."}
                </p>
              </>
            )}
            {kind === "split" &&
              (parts?.length ? (
                <ol className="preview">
                  {parts.map(([title, list]) => (
                    <li key={`${list[0]}-${title}`}>
                      <span className="grow wrap-anywhere">{title}</span>pp. {list[0] + 1}–{list[list.length - 1] + 1}
                    </li>
                  ))}
                </ol>
              ) : (
                <p>{parts ? "This document has no separate chapters." : error ? "" : "Loading chapters…"}</p>
              ))}
            {["combine", "split", "copy"].includes(kind) && (
              <p className="muted">New notes go to {current}. Originals stay unchanged.</p>
            )}
            {error && (
              <p role="alert" className="danger">
                {error}
              </p>
            )}
            <footer className="flex flex-wrap justify-end gap-2">
              <Dialog.Close type="button" className="quiet" disabled={!!busy}>
                Cancel
              </Dialog.Close>
              {kind === "combine" && (
                <button type="button" className="secondary" disabled={disabled} onClick={() => void submit(true)}>
                  Download PDF
                </button>
              )}
              <button
                type="submit"
                className={kind === "delete" ? "primary destructive" : "primary"}
                disabled={disabled}
              >
                {busy ||
                  {
                    new: "Create folder",
                    rename: "Save",
                    delete: "Delete",
                    combine: "Create note",
                    move: "Move here",
                    copy: "Copy pages",
                    split: "Create notes",
                  }[kind]}
              </button>
            </footer>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
