"""The note library on disk, and one open note with its page-image and text caches.

Library layout (DIR, default ~/.local/share/penlift):
  notes/<id>/meta.json     {"id", "name", "created", "source"}
  notes/<id>/source.sdocx  (or source.pdf) as uploaded
  notes/<id>/note.ink.json, note.bg.pdf, thumb.png, exports/
  trash/<id>/              deleted notes are moved here, never removed
  settings.json            legacy editor settings, imported at startup
"""

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

import pikepdf
from django.db import DataError, transaction

import ink as inkmod
import outline
import render
import snap as snapmod
from notes.models import Note as NoteRecord
from notes.models import UserSettings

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

    def owned_notes(self, owner_id):
        return NoteRecord.objects.filter(owner_id=owner_id)

    def owned_note(self, nid, owner_id, *, for_update=False):
        if not re.fullmatch(r"[A-Za-z0-9_-]{12}", nid):
            return None
        notes = self.owned_notes(owner_id)
        if for_update:
            notes = notes.select_for_update()
        return notes.filter(pk=nid).first()

    def get(self, nid, owner_id):
        if self.data is None:
            return self.notes.get(nid)
        with self.lock:
            record = self.owned_note(nid, owner_id)
            if record is None:
                return None
            d = self.note_dir(nid)
            if not os.path.isfile(os.path.join(d, "note.ink.json")):
                return None
            if nid not in self.notes:
                self.notes[nid] = Note(
                    nid, os.path.join(d, "note.ink.json"), record.name, os.path.join(d, "exports"), True
                )
            note = self.notes[nid]
            note.name = record.name
            return note

    def add_single(self, path):
        nid = "local"
        name = os.path.basename(inkmod.stem(path))
        self.notes[nid] = Note(nid, path, name, os.path.dirname(os.path.abspath(path)), False)
        self.single = nid
        return nid

    def listing(self, owner_id):
        out = []
        for record in self.owned_notes(owner_id):
            try:
                modified = os.stat(os.path.join(self.note_dir(record.pk), "note.ink.json")).st_mtime
            except OSError:
                continue
            out.append({**record.info, **record.metadata(), "modified": modified})
        out.sort(key=lambda m: -m["modified"])
        return out

    def adopt(self, owner_id):
        existing = set(NoteRecord.objects.values_list("pk", flat=True))
        for nid in os.listdir(os.path.join(self.root(), "notes")):
            if nid in existing or not re.fullmatch(r"[A-Za-z0-9_-]{12}", nid):
                continue
            d = self.note_dir(nid)
            try:
                with open(os.path.join(d, "meta.json")) as f:
                    meta = json.load(f)
                name, created, source = meta["name"], meta["created"], meta["source"]
                info = meta.get("info") or {}
                if (
                    not isinstance(name, str)
                    or not isinstance(source, str)
                    or not isinstance(created, (float, int))
                    or not math.isfinite(created)
                    or not isinstance(info, dict)
                ):
                    continue
                ink_path = os.path.join(d, "note.ink.json")
                ink = inkmod.load(ink_path)
                if not isinstance(ink["pages"], list) or not os.path.isfile(inkmod.background_path(ink_path, ink)):
                    continue
                json.dumps(info, allow_nan=False)
                NoteRecord.objects.get_or_create(
                    pk=nid,
                    defaults={"owner_id": owner_id, "name": name, "created": created, "source": source, "info": info},
                )
            except (OSError, ValueError, TypeError, KeyError, OverflowError, DataError):
                continue
        if os.path.isfile(self.settings_path()) and not UserSettings.objects.filter(user_id=owner_id).exists():
            settings = self.file_settings(default=None)
            if isinstance(settings, dict):
                try:
                    json.dumps(settings, allow_nan=False)
                    UserSettings.objects.get_or_create(user_id=owner_id, defaults={"data": settings})
                except (ValueError, DataError):
                    pass

    def write_meta(self, record):
        path = os.path.join(self.note_dir(record.pk), "meta.json")
        with open(path + ".tmp", "w") as f:
            json.dump(record.metadata(), f)
        os.replace(path + ".tmp", path)

    def upload(self, filename, data, owner_id):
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
            record = NoteRecord(
                id=nid, owner_id=owner_id, name=name, created=time.time(), source=os.path.basename(src), info=info
            )
            # Claim the ID before startup adoption can see the metadata file.
            with transaction.atomic():
                record.save(force_insert=True)
                self.write_meta(record)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return nid

    def rename(self, nid, owner_id, name):
        with self.lock, transaction.atomic():
            record = self.owned_note(nid, owner_id, for_update=True)
            if record is None or not os.path.isdir(self.note_dir(nid)):
                return False
            record.name = name.strip()[:200] or record.name
            record.save(update_fields=["name"])
            self.write_meta(record)
        return True

    def trash(self, nid, owner_id):
        with self.lock, transaction.atomic():
            record = self.owned_note(nid, owner_id, for_update=True)
            if record is None or not os.path.isdir(self.note_dir(nid)):
                return False
            dest = os.path.join(self.root(), "trash", nid)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            record.delete()
            shutil.move(self.note_dir(nid), dest)
            self.notes.pop(nid, None)
        return True

    # --- settings (favorite pens etc.) ---
    def settings_path(self):
        base = self.data or os.path.join(os.path.expanduser("~"), ".config", "penlift")
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "settings.json")

    def file_settings(self, *, default=None):
        try:
            with open(self.settings_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def settings(self, owner_id):
        if self.data is None:
            return self.file_settings(default={})
        row = UserSettings.objects.filter(user_id=owner_id).first()
        return row.data if row else {}

    def save_settings(self, owner_id, s):
        if self.data is not None:
            UserSettings.objects.update_or_create(user_id=owner_id, defaults={"data": s})
            return
        p = self.settings_path()
        with open(p + ".tmp", "w") as f:
            json.dump(s, f)
        os.replace(p + ".tmp", p)
