"""The note library on disk, and one open note with its page-image and text caches.

Library layout (DIR, default ~/.local/share/penlift):
  notes/<id>/meta.json     {"id", "name", "created", "source"}
  notes/<id>/source.sdocx  (or source.pdf) as uploaded
  notes/<id>/note.ink.json, note.bg.pdf, note.images/, thumb.png
  trash/<id>/              deleted notes are moved here, never removed
  settings.json            editor settings shared by all notes (favorite pens, layout, marker look)
"""

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from functools import cached_property
from pathlib import Path

import pikepdf

import ink as inkmod
import outline
import render
import snap as snapmod
from worker import Worker, cache_root, images, read_result
from worker_task import page_png

MAX_UPLOAD = 300 * 1024 * 1024


class BadUpload(ValueError):
    message = "only .sdocx and .pdf files"


class Note:
    """One ink file plus its background PDF; caches page images and text lines."""

    def __init__(self, nid, path, name, worker=None):
        self.id, self.path, self.name, self.worker = nid, path, name, worker
        self.library = worker is not None
        self.ink = inkmod.load(path)
        self.bg = (
            os.path.join(os.path.dirname(path), "note.bg.pdf") if worker else inkmod.background_path(path, self.ink)
        )
        st = os.stat(self.bg)  # a rebuilt background gets a fresh cache, not old page images
        key = hashlib.sha256(f"{os.path.abspath(self.bg)}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
        cache = worker.cache if worker else cache_root()
        self.cache = cache / "notes" / key
        self.cache.mkdir(parents=True, exist_ok=True)
        self.export_dir = self.cache / "exports" if worker else Path(path).resolve().parent
        self.images = inkmod.images_dir(path)
        self.locks = {}
        self.guard = threading.Lock()

    @cached_property
    def sizes(self):
        if self.worker:
            return self.worker.result("sizes", self.id)
        with pikepdf.open(self.bg) as pdf:
            return [[float(v) for v in p.mediabox] for p in pdf.pages]

    @cached_property
    def chapters(self):
        if self.worker:
            return self.worker.result("chapters", self.id)
        return outline.public_with_paths(outline.cached(self.bg))

    def lines(self):
        return self._lines

    @cached_property
    def _lines(self):
        if not self.worker:
            return snapmod.text_lines(self.bg)
        path = self.cache / "text-lines.json"
        if not path.exists():
            with self.worker.task("lines", self.id) as output:
                (output / "result.json").replace(path)
        with path.open() as f:
            return json.load(f)

    def page_png(self, i, dpi):
        out = self.cache / ("t%d-%d.png" % (i, dpi))  # transparent background
        if not out.exists():
            with self.guard:
                lock = self.locks.setdefault(out, threading.Lock())
            with lock:  # one render per image; different pages render in parallel
                if not out.exists():
                    if self.worker:
                        with self.worker.task("page", self.id, page=i, dpi=dpi) as output:
                            (output / "page.png").replace(out)
                    else:
                        page_png(self.bg, out.with_suffix(""), i, dpi)
        return out

    def save(self, ink):
        self.ink = ink
        bak = self.path + ".orig"
        if not os.path.exists(bak):
            shutil.copyfile(self.path, bak)  # keep the very first version once
        inkmod.save(ink, self.path)

    def export(self, chapter_index=None, marker_hides_paper=True):
        self.export_dir.mkdir(parents=True, exist_ok=True)
        if self.worker:
            chapter = int(chapter_index) if chapter_index is not None else None
            with self.worker.task("export", self.id, chapter=chapter, marker=bool(marker_hides_paper)) as output:
                out = self._export_path(read_result(output))
                (output / "export.pdf").replace(out)
            return out
        if chapter_index is None:
            out = self._export_path([])
            render.main(self.path, out, marker_hides_paper=marker_hides_paper)
        else:
            ch = outline.cached(self.bg)[int(chapter_index)]
            out = self._export_path(outline.path(ch).split(" / ")[-2:])
            render.main(self.path, out, list(range(ch["page"], ch["end"])), ch, marker_hides_paper)
        return out

    def _export_path(self, parts):
        return str(self.export_dir / (" - ".join(safe_name(p) for p in [self.name, *parts]) + ".pdf"))


def copy_images(output, d):
    found = images(output)
    if found:
        os.makedirs(os.path.join(d, "note.images"), exist_ok=True)
    for path in found:
        shutil.copyfile(path, os.path.join(d, "note.images", path.name))


def safe_name(s):
    keep = "".join(ch if ch.isalnum() or ch in " -_.,()" else " " for ch in s)
    return " ".join(keep.split())[:80] or "note"


class Library:
    def __init__(self, data=None, single=None):
        self.data = data
        self.single = single  # id of the only note in `edit` mode
        self.notes = {}
        self.lock = threading.Lock()
        self.worker = Worker(data) if data else None
        if data:
            os.makedirs(os.path.join(data, "notes"), exist_ok=True)

    # --- notes ---
    def root(self):
        if self.data is None:
            raise RuntimeError("single-note mode has no library folder")
        return self.data

    def note_dir(self, nid):
        return os.path.join(self.root(), "notes", nid)

    def meta(self, nid):
        with open(os.path.join(self.note_dir(nid), "meta.json")) as f:
            return json.load(f)

    def get(self, nid):
        with self.lock:
            if nid not in self.notes:
                if (
                    self.data is None
                    or not re.fullmatch(r"[A-Za-z0-9_-]+", nid)
                    or not os.path.isdir(self.note_dir(nid))
                ):
                    return None
                d = self.note_dir(nid)
                self.notes[nid] = Note(nid, os.path.join(d, "note.ink.json"), self.meta(nid)["name"], self.worker)
            return self.notes[nid]

    def add_single(self, path):
        nid = "local"
        name = os.path.basename(inkmod.stem(path))
        self.notes[nid] = Note(nid, path, name)
        self.single = nid
        return nid

    def listing(self):
        out = []
        for nid in os.listdir(os.path.join(self.root(), "notes")):
            try:
                m = self.meta(nid)
                d = self.note_dir(nid)
                ink_path = os.path.join(d, "note.ink.json")
                st = os.stat(ink_path)
                info = m.get("info") or {}
                out.append({**m, "modified": st.st_mtime, **info})
            except (OSError, ValueError):
                continue
        out.sort(key=lambda m: -m["modified"])
        return out

    def upload(self, filename, data):
        if self.worker is None:
            raise RuntimeError("single-note mode has no library folder")
        ext = os.path.splitext(filename)[1].lower()
        if ext not in (".sdocx", ".pdf"):
            raise BadUpload(BadUpload.message)
        nid = uuid.uuid4().hex[:12]
        d = self.note_dir(nid)
        os.makedirs(d)
        try:
            src = os.path.join(d, "source" + ext)
            with open(src, "wb") as f:
                f.write(data)
            with self.worker.task("import", nid, ext=ext) as output:
                info = read_result(output)
                for artifact in ("note.ink.json", "note.bg.pdf", "thumb.png"):
                    shutil.copyfile(output / artifact, os.path.join(d, artifact))
                copy_images(output, d)
            name = os.path.splitext(os.path.basename(filename))[0]
            name = re.sub(r"_\d{6}_\d{6}( \(\d+\))?$", "", name)  # Samsung's export timestamp, browser " (1)"
            meta = {
                "id": nid,
                "name": name,
                "created": time.time(),
                "source": os.path.basename(src),
                "info": info,
                "images": True,  # placed images are objects in the ink, not painted into the background
            }
            with open(os.path.join(d, "meta.json"), "w") as f:
                json.dump(meta, f)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return nid

    def lift_images(self, nid):
        """Notes imported before images could move have them painted into the background. Import the kept
        source again, then take its plain background and its images; the note's own strokes stay. The old
        background and ink are kept as *.pre-images. Returns how many images were lifted, None if none were."""
        d, m = self.note_dir(nid), self.meta(nid)
        if self.worker is None or m.get("images") or m.get("source") != "source.sdocx":
            return None
        ink_path = os.path.join(d, "note.ink.json")
        with self.lock, self.worker.task("import", nid, ext=".sdocx") as output:
            self.notes.pop(nid, None)
            fresh, ink = inkmod.load(output / "note.ink.json"), inkmod.load(ink_path)
            if len(fresh["pages"]) != len(ink["pages"]):
                raise ValueError("the source no longer matches the note's pages")
            n = sum(len(p.get("images", [])) for p in fresh["pages"])
            if n:
                for name in ("note.bg.pdf", "note.ink.json"):
                    if not os.path.exists(os.path.join(d, name + ".pre-images")):
                        shutil.copyfile(os.path.join(d, name), os.path.join(d, name + ".pre-images"))
                copy_images(output, d)
                for page, new in zip(ink["pages"], fresh["pages"], strict=True):
                    if new.get("images"):
                        page["images"] = page.get("images", []) + new["images"]
                shutil.copyfile(output / "note.bg.pdf", os.path.join(d, "note.bg.pdf.tmp"))
                os.replace(os.path.join(d, "note.bg.pdf.tmp"), os.path.join(d, "note.bg.pdf"))
                inkmod.save(ink, ink_path)
            m["images"] = True
            with open(os.path.join(d, "meta.json.tmp"), "w") as f:
                json.dump(m, f)
            os.replace(os.path.join(d, "meta.json.tmp"), os.path.join(d, "meta.json"))
        return n or None

    def rename(self, nid, name):
        m = self.meta(nid)
        m["name"] = name.strip()[:200] or m["name"]
        with open(os.path.join(self.note_dir(nid), "meta.json"), "w") as f:
            json.dump(m, f)
        if nid in self.notes:
            self.notes[nid].name = m["name"]

    def trash(self, nid):
        os.makedirs(os.path.join(self.root(), "trash"), exist_ok=True)
        with self.lock:
            self.notes.pop(nid, None)
            shutil.move(self.note_dir(nid), os.path.join(self.root(), "trash", nid))

    # --- settings (favorite pens etc.) ---
    def settings_path(self):
        base = self.data or os.path.join(os.path.expanduser("~"), ".config", "penlift")
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "settings.json")

    def settings(self):
        try:
            with open(self.settings_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save_settings(self, s):
        p = self.settings_path()
        with open(p + ".tmp", "w") as f:
            json.dump(s, f)
        os.replace(p + ".tmp", p)
