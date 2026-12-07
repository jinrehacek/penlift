"""The note library on disk, and one open note with its page-image and text caches.

Library layout (DIR, default ~/.local/share/penlift):
  notes/<id>/meta.json     {"id", "name", "created", "source"}
  notes/<id>/source.sdocx  (or source.pdf) as uploaded
  notes/<id>/note.ink.json, note.bg.pdf, thumb.png, exports/
  trash/<id>/              deleted notes are moved here, never removed
  settings.json            editor settings shared by all notes (favorite pens, layout, marker look)
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

import pikepdf

import ink as inkmod
import outline
import render
import snap as snapmod

DPIS = (144, 216, 300, 432, 600, 864)  # resolution tiers the editor may ask for
MAX_UPLOAD = 300 * 1024 * 1024


class BadUpload(ValueError):
    message = "only .sdocx and .pdf files"


class Note:
    """One ink file plus its background PDF; caches page images and text lines."""

    def __init__(self, nid, path, name, export_dir, library):
        self.id, self.path, self.name, self.library = nid, path, name, library
        self.export_dir = export_dir
        self.ink = inkmod.load(path)
        self.bg = inkmod.background_path(path, self.ink)
        pdf = pikepdf.open(self.bg)
        self.sizes = [[float(v) for v in p.mediabox] for p in pdf.pages]
        st = os.stat(self.bg)  # a rebuilt background gets a fresh cache, not old page images
        key = hashlib.sha1(
            f"{os.path.abspath(self.bg)}|{st.st_mtime_ns}|{st.st_size}".encode(), usedforsecurity=False
        ).hexdigest()[:12]
        self.cache = os.path.join(tempfile.gettempdir(), "penlift-" + key)
        os.makedirs(self.cache, exist_ok=True)
        self._lines = None
        self.locks = {}
        self.guard = threading.Lock()

    def lines(self):
        if self._lines is None:
            self._lines = snapmod.text_lines(self.bg)
        return self._lines

    def page_png(self, i, dpi):
        out = os.path.join(self.cache, "t%d-%d.png" % (i, dpi))  # transparent background
        if not os.path.exists(out):
            with self.guard:
                lock = self.locks.setdefault(out, threading.Lock())
            with lock:  # one render per image; different pages render in parallel
                if not os.path.exists(out):
                    subprocess.run(
                        [
                            "pdftocairo",
                            "-png",
                            "-transp",
                            "-r",
                            str(dpi),
                            "-singlefile",
                            "-f",
                            str(i + 1),
                            "-l",
                            str(i + 1),
                            self.bg,
                            out[:-4],
                        ],
                        check=True,
                    )
        return out

    def save(self, ink):
        self.ink = ink
        bak = self.path + ".orig"
        if not os.path.exists(bak):
            shutil.copyfile(self.path, bak)  # keep the very first version once
        inkmod.save(ink, self.path)

    def export(self, chapter_index=None, marker_hides_paper=True):
        os.makedirs(self.export_dir, exist_ok=True)
        base = os.path.join(self.export_dir, safe_name(self.name))
        if chapter_index is None:
            out = base + ".pdf"
            render.main(self.path, out, marker_hides_paper=marker_hides_paper)
        else:
            ch = outline.cached(self.bg)[int(chapter_index)]
            parts = outline.path(ch).split(" / ")[-2:]
            out = base + " - " + " - ".join(safe_name(p) for p in parts) + ".pdf"
            render.main(self.path, out, list(range(ch["page"], ch["end"])), ch, marker_hides_paper)
        return out


def safe_name(s):
    keep = "".join(ch if ch.isalnum() or ch in " -_.,()" else " " for ch in s)
    return " ".join(keep.split())[:80] or "note"


class Library:
    def __init__(self, data=None, single=None):
        self.data = data
        self.single = single  # id of the only note in `edit` mode
        self.notes = {}
        self.lock = threading.Lock()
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
                self.notes[nid] = Note(
                    nid, os.path.join(d, "note.ink.json"), self.meta(nid)["name"], os.path.join(d, "exports"), True
                )
            return self.notes[nid]

    def add_single(self, path):
        nid = "local"
        name = os.path.basename(inkmod.stem(path))
        self.notes[nid] = Note(nid, path, name, os.path.dirname(os.path.abspath(path)), False)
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
            base = os.path.join(d, "note")
            path = inkmod.extract(src, base + ".ink.json") if ext == ".sdocx" else inkmod.from_pdf(src, base)
            ink = inkmod.load(path)
            info = {"pages": len(ink["pages"]), "strokes": sum(len(p["strokes"]) for p in ink["pages"])}
            first = os.path.join(d, "thumb.pdf")  # page 1 with its ink: handwritten notes have a blank background
            render.main(path, first, [0])
            subprocess.run(
                ["pdftocairo", "-png", "-singlefile", "-scale-to", "360", first, os.path.join(d, "thumb")], check=True
            )
            os.remove(first)
            name = os.path.splitext(os.path.basename(filename))[0]
            name = re.sub(r"_\d{6}_\d{6}( \(\d+\))?$", "", name)  # Samsung's export timestamp, browser " (1)"
            meta = {"id": nid, "name": name, "created": time.time(), "source": os.path.basename(src), "info": info}
            with open(os.path.join(d, "meta.json"), "w") as f:
                json.dump(meta, f)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return nid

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
