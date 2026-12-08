// The library page: the user's notes as cards, upload by button or drop, and the card menu.
import { $, csrf, formatBytes, logout, type Me, me, post, registerServiceWorker } from "./common";

interface NoteCard {
  id: string;
  name: string;
  modified: number;
  pages?: number;
  strokes?: number;
}

let NOTES: NoteCard[] = [];
let ME: Me = { accounts: false };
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

async function load(): Promise<void> {
  NOTES = (await (await fetch("/api/notes")).json()) as NoteCard[];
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

function render(): void {
  const q = $<HTMLInputElement>("#q").value.trim().toLowerCase();
  const grid = $("#grid");
  grid.replaceChildren();
  const list = NOTES.filter((n) => !q || n.name.toLowerCase().includes(q));
  if (!list.length) {
    const e = document.createElement("div");
    e.className = "empty";
    e.innerHTML = NOTES.length
      ? "<b>No notes match</b>"
      : "<b>No notes yet</b>Drop Samsung Notes .sdocx exports or any PDF here, or use Upload.";
    grid.appendChild(e);
    return;
  }
  for (const n of list) {
    const a = document.createElement("a");
    a.className = "card";
    a.href = `/n/${n.id}/`;
    a.innerHTML = `<div class="thumb"></div><div class="meta"><div class="name"></div><div class="sub"></div></div>
      <button class="more" title="More"><svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>`;
    $(".thumb", a).style.backgroundImage = `url(/api/notes/${n.id}/thumb.png)`;
    $(".name", a).textContent = n.name;
    a.title = n.name;
    const bits: string[] = [];
    if (n.pages) bits.push(`${n.pages} pages`);
    if (n.strokes) bits.push(`${n.strokes} strokes`);
    bits.push(ago(n.modified));
    $(".sub", a).textContent = bits.join(" · ");
    $<HTMLButtonElement>(".more", a).onclick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      menu(e.currentTarget as HTMLElement, n);
    };
    grid.appendChild(a);
  }
}

function closeMenu(): void {
  for (const m of document.querySelectorAll(".menu")) m.remove();
}

function menu(btn: HTMLElement, n: NoteCard): void {
  closeMenu();
  const m = document.createElement("div");
  m.className = "menu";
  const trashNote = ME.accounts
    ? `Delete “${n.name}”? This can't be undone.`
    : `Delete “${n.name}”? It moves to the library's trash folder.`;
  const items: [string, () => void | Promise<void>, string?][] = [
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
  ];
  for (const [label, fn, cls] of items) {
    const b = document.createElement("button");
    b.textContent = label;
    if (cls) b.className = cls;
    b.onclick = () => {
      closeMenu();
      void fn();
    };
    m.appendChild(b);
  }
  document.body.appendChild(m);
  const r = btn.getBoundingClientRect();
  m.style.top = `${r.bottom + 6}px`;
  m.style.left = `${Math.min(innerWidth - 170, r.right - 160)}px`;
}

addEventListener("click", (e) => {
  if (!(e.target instanceof Element) || !e.target.closest(".menu")) closeMenu();
});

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

function upload(files: FileList | File[]): void {
  const ok = [...files].filter((f) => /\.(sdocx|pdf)$/i.test(f.name));
  if (!ok.length) {
    toast("only .sdocx and .pdf files");
    return;
  }
  let left = ok.length;
  const done = (): void => {
    if (--left === 0) {
      void load();
      void loadAccount();
    }
  };
  for (const f of ok) {
    const card = document.createElement("div");
    card.className = "card uploading";
    card.innerHTML = `<div class="thumb">uploading…</div><div class="bar"></div><div class="meta"><div class="name"></div><div class="sub">${(f.size / 1e6).toFixed(1)} MB</div></div>`;
    $(".name", card).textContent = f.name;
    const grid = $("#grid");
    grid.querySelector(".empty")?.remove();
    grid.prepend(card);
    const x = new XMLHttpRequest();
    x.open("POST", "/api/upload");
    x.setRequestHeader("X-Filename", encodeURIComponent(f.name));
    x.setRequestHeader("X-CSRFToken", csrf());
    x.upload.onprogress = (e) => {
      if (e.lengthComputable) $(".bar", card).style.width = `${(100 * e.loaded) / e.total}%`;
    };
    x.upload.onload = () => {
      $(".thumb", card).textContent = "decoding…";
    };
    x.onload = () => {
      if (x.status !== 200) {
        let m = "upload failed";
        try {
          m = (JSON.parse(x.responseText) as { error?: string }).error || m;
        } catch {}
        toast(`${f.name}: ${m}`, 6000);
      }
      done();
    };
    x.onerror = () => {
      toast(`${f.name}: upload failed`, 6000);
      done();
    };
    x.send(f);
  }
}

const fileInput = $<HTMLInputElement>("#file");
$("#up").onclick = () => fileInput.click();
fileInput.onchange = () => {
  if (fileInput.files) upload(fileInput.files);
  fileInput.value = "";
};
$("#q").oninput = render;
$("#logout").onclick = () => void logout();
let depth = 0;
addEventListener("dragenter", (e) => {
  if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) {
    depth++;
    document.body.classList.add("dragging");
  }
});
addEventListener("dragleave", () => {
  if (--depth <= 0) {
    depth = 0;
    document.body.classList.remove("dragging");
  }
});
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => {
  e.preventDefault();
  depth = 0;
  document.body.classList.remove("dragging");
  if (e.dataTransfer) upload(e.dataTransfer.files);
});
registerServiceWorker();
void loadAccount();
void load();
