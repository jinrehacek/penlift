"""The note library on disk, and one open note with its page-image and text caches.

Library layout (DIR, default ~/.local/share/penlift):
  notes/<id>/meta.json     {"id", "name", "created", "source"}
  notes/<id>/source.sdocx  (or source.pdf) as uploaded
  notes/<id>/note.ink.json, note.bg.pdf, note.images/, thumb.png
  trash/<id>/              deleted notes are moved here, never removed (with accounts on, they are removed)
  orphans/<id>/            accounts on: folders whose owner was deleted elsewhere, e.g. in the admin
  settings.json            legacy editor settings, imported at startup
"""

import contextlib
import copy
import hashlib
import json
import math
import os
import re
import shutil
import threading
import time
import uuid
from functools import cached_property
from pathlib import Path

import pikepdf
from django.db import DataError, transaction

import find
import ink as inkmod
import outline
import render
import snap as snapmod
import viewcopy
from notes.models import Folder, UserSettings
from notes.models import Note as NoteRecord
from worker import Worker, cache_root, images, read_result

# Textbooks with colour figures pass 400 MB. Stays under the worker's 1 GiB file limit (WORKER_FILE_BYTES), which
# the imported copy of the PDF must fit in too.
MAX_UPLOAD = 900 * 1024 * 1024


class BadUpload(ValueError):
    message = "only .sdocx and .pdf files"


class QuotaExceeded(Exception):
    message = "not enough storage left: delete some notes first"


ID = re.compile(r"[A-Za-z0-9_-]{12}")
NAME_MAX = 200
COMPOSE_PARTS = 100  # notes in one join
COMPOSE_PAGES = 10_000  # pages in one composed note
COMPOSE_INK_BYTES = 64 * 1024**2  # ink in one composed note: it is built in the web process, so it has a cap
COMPOSED = "note.bg.pdf"  # the `source` of a note made from other notes: it has no upload of its own

STORED = ("note.ink.json", "note.ink.json.orig")  # plus the uploaded source.*: what counts against a quota


_VIEWS: set[str] = set()  # viewing copies being made
_VIEWS_LOCK = threading.Lock()


def _building(path):
    """True for the one caller that should start making this copy."""
    with _VIEWS_LOCK:
        if str(path) in _VIEWS:
            return False
        _VIEWS.add(str(path))
        return True


class Note:
    """One ink file plus its background PDF; caches text lines."""

    def __init__(self, nid, path, name, worker=None):
        self.id, self.path, self.name, self.worker = nid, path, name, worker
        self.library = worker is not None
        self.ink = inkmod.load(path)
        self.bg = (
            os.path.join(os.path.dirname(path), "note.bg.pdf") if worker else inkmod.background_path(path, self.ink)
        )
        st = os.stat(self.bg)  # a rebuilt background gets a fresh cache and a new URL
        key = hashlib.sha256(f"{os.path.abspath(self.bg)}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
        self.bg_version = key[:16]
        cache = worker.cache if worker else cache_root()
        self.cache = cache / "notes" / key
        self.cache.mkdir(parents=True, exist_ok=True)
        self.export_dir = self.cache / "exports" if worker else Path(path).resolve().parent
        self.images = inkmod.images_dir(path)
        self.guard = threading.Lock()  # one save at a time, so the version check and the write go together
        self._version = None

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
            path.parent.mkdir(parents=True, exist_ok=True)
            with self.worker.task("lines", self.id) as output:
                (output / "result.json").replace(path)
        with path.open() as f:
            return json.load(f)

    def view(self, dpi=viewcopy.DPI):
        """The lighter copy of a scanned background the editor shows (see viewcopy.py), at one of viewcopy.DPIS, or
        None while it is being made, or when it isn't worth making. The first call starts it in the background: the
        editor opens with the original meanwhile, and the next visit gets the copy."""
        path, none = self.cache / f"view-{dpi}.pdf", self.cache / f"view-{dpi}.none"
        if path.exists():
            with contextlib.suppress(OSError):
                os.utime(path)  # in use: the cache purge keeps it
            return path
        if not none.exists() and _building(path):
            threading.Thread(target=self._make_view, args=(path, none, dpi), daemon=True).start()
        return None

    def _make_view(self, path, none, dpi):
        try:
            if self.worker:
                with self.worker.task("view", self.id, dpi=dpi) as output:
                    kept = read_result(output)["kept"]
                    if kept:
                        (output / "view.pdf").replace(path)
            else:
                part = path.with_name(f"view.{os.getpid()}.part")
                kept = viewcopy.make(self.bg, part, dpi=dpi)["kept"]
                if kept:
                    part.replace(path)
        except Exception:  # a failed copy only means the editor keeps the original
            kept = False
        try:
            if not kept:
                none.touch()
        except OSError:
            pass  # the cache went away meanwhile
        finally:
            _VIEWS.discard(str(path))

    def words(self):
        """The words file for search (see find.py), made on first use."""
        path = self.cache / "words.tsv"
        with find.lock(path):
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                if self.worker:
                    with self.worker.task("words", self.id) as output:
                        (output / "words.tsv").replace(path)
                else:  # write aside and rename, so another process searching alongside never reads half a file
                    part = path.with_name(f"words.{os.getpid()}.part")
                    find.extract(self.bg, part)
                    part.replace(path)
        with contextlib.suppress(OSError):
            os.utime(path)  # in use: the cache purge keeps it
        return path

    @property
    def version(self):
        """Changes with every save. The editor sends the version its ink came from, so a save from an old copy (one
        kept for offline reading, or a second device) can't silently overwrite newer ink."""
        if self._version is None:  # a hash, not the mtime: file times can be coarser than two quick saves
            with open(self.path, "rb") as f:
                self._version = hashlib.file_digest(f, "blake2b").hexdigest()[:24]
        return self._version

    def save(self, ink, expected=None):
        """Writes the ink and returns the new version; None, writing nothing, if `expected` is given and the ink
        changed since that version."""
        with self.guard:
            if expected is not None and expected != self.version:
                return None
            self.ink = ink
            bak = self.path + ".orig"
            if not os.path.exists(bak):
                shutil.copyfile(self.path, bak)  # keep the very first version once
            inkmod.save(ink, self.path)
            self._version = None
            return self.version

    def page_png(self, page, dpi, marker_hides_paper=True):
        """One page (0-based) with its ink as PNG bytes, rendered by the worker."""
        if not self.worker:
            raise ValueError("pages are rendered only in a library")
        with self.worker.task("page", self.id, page=page, dpi=dpi, marker=bool(marker_hides_paper)) as output:
            return (output / "page.png").read_bytes()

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


def note_cache(bg, worker=None):
    """The cache folder Note.__init__ gives the note with this background, for a note nobody has open. Keep the
    two in step: the account deletion test fails if they differ."""
    st = os.stat(bg)
    key = hashlib.sha256(f"{os.path.abspath(bg)}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    return (worker.cache if worker else cache_root()) / "notes" / key


def copy_images(output, folder):
    found = images(output)
    os.makedirs(folder, exist_ok=True)  # even empty: a note's note.images/ marks that its images move
    for path in found:
        shutil.copyfile(path, os.path.join(folder, path.name))


def _fresh_ids(page, seen, images_in, images_out):
    """A page copied into a composed note. Stroke and image ids that an earlier page already used get new ones,
    since the same page can come twice. Images are copied from the source note's image folder; one whose name
    the ink can't vouch for is left out, as the ink is whatever the browser last saved."""
    page["strokes"] = [st for st in page["strokes"] if isinstance(st, dict)]
    for stroke in page["strokes"]:
        if stroke.get("id") in seen:
            stroke["id"] = str(uuid.uuid4())
        seen.add(stroke.get("id"))
    kept = []
    base = os.path.realpath(images_in)
    images = page.get("images")
    for image in images if isinstance(images, list) else []:
        if not isinstance(image, dict):
            continue
        path = inkmod.image_path(base, image.get("file"))
        if path is None:
            continue
        path = os.path.realpath(path)
        if os.path.dirname(path) != base or not os.path.isfile(path):
            continue
        target = os.path.join(images_out, os.path.basename(path))
        if not os.path.exists(target):
            shutil.copyfile(path, target)
        if image.get("id") in seen:
            image["id"] = str(uuid.uuid4())
        seen.add(image.get("id"))
        kept.append(image)
    if kept or "images" in page:
        page["images"] = kept
    return page


# The colors a folder can take, as the library draws them; "" is the default blue.
FOLDER_COLORS = ("", "red", "orange", "yellow", "green", "teal", "purple", "pink", "gray")


def folder_name(name, default="Folder"):
    if not isinstance(name, str):
        raise TypeError("a folder name is a string")
    return " ".join(name.split())[:NAME_MAX] or default


def safe_name(s):
    keep = "".join(ch if ch.isalnum() or ch in " -_.,()" else " " for ch in s)
    return " ".join(keep.split())[:80] or "note"


class Library:
    def __init__(self, data=None, single=None, *, accounts=False):
        self.data = data
        self.accounts = accounts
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

    def owned_notes(self, owner_id):
        return NoteRecord.objects.filter(owner_id=owner_id)

    def owned_note(self, nid, owner_id, *, for_update=False):
        if not isinstance(nid, str) or not ID.fullmatch(nid):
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
                self.notes[nid] = Note(nid, os.path.join(d, "note.ink.json"), record.name, self.worker)
            note = self.notes[nid]
            note.name = record.name
            return note

    def add_single(self, path):
        nid = "local"
        name = os.path.basename(inkmod.stem(path))
        self.notes[nid] = Note(nid, path, name)
        self.single = nid
        return nid

    def listing(self, owner_id):
        out = []
        for record in self.owned_notes(owner_id):
            try:
                modified = os.stat(os.path.join(self.note_dir(record.pk), "note.ink.json")).st_mtime
            except OSError:
                continue
            out.append({**record.info, **record.metadata(), "folder": record.folder_id, "modified": modified})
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

    def note_bytes(self, nid, source):
        total = 0
        for name in (source, *STORED):
            with contextlib.suppress(OSError):
                total += os.stat(os.path.join(self.note_dir(nid), name)).st_size
        if source == COMPOSED:  # no upload to charge for its images: they were copied in, so they count
            with contextlib.suppress(OSError), os.scandir(os.path.join(self.note_dir(nid), "note.images")) as it:
                total += sum(e.stat(follow_symlinks=False).st_size for e in it if e.is_file(follow_symlinks=False))
        return total

    def usage(self, owner_id):
        """Bytes the user stores: uploaded originals and ink."""
        notes = self.owned_notes(owner_id).values_list("pk", "source")
        return sum(self.note_bytes(nid, source) for nid, source in notes)

    def set_aside_orphans(self):
        """Move note folders that no database row owns to orphans/, out of reach of every user."""
        known = set(NoteRecord.objects.values_list("pk", flat=True))
        for nid in os.listdir(os.path.join(self.root(), "notes")):
            if nid in known or not re.fullmatch(r"[A-Za-z0-9_-]{12}", nid):
                continue
            dest = os.path.join(self.root(), "orphans", nid)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.move(self.note_dir(nid), dest)

    def write_meta(self, record):
        path = os.path.join(self.note_dir(record.pk), "meta.json")
        with open(path + ".tmp", "w") as f:
            json.dump(record.metadata(), f)
        os.replace(path + ".tmp", path)

    def upload(self, filename, data, owner_id, quota=None, folder=None):
        """data: the file's bytes, or a stream to copy from (the request: hundreds of MB stay out of memory)."""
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
                if isinstance(data, bytes):
                    f.write(data)
                else:
                    shutil.copyfileobj(data, f, 1024 * 1024)
            with self.worker.task("import", nid, ext=ext) as output:
                info = read_result(output)
                for artifact in ("note.ink.json", "note.bg.pdf", "thumb.png"):
                    shutil.copyfile(output / artifact, os.path.join(d, artifact))
                copy_images(output, os.path.join(d, "note.images"))
            if quota is not None and self.usage(owner_id) + self.note_bytes(nid, os.path.basename(src)) > quota:
                raise QuotaExceeded
            name = os.path.splitext(os.path.basename(filename))[0]
            name = re.sub(r"_\d{6}_\d{6}( \(\d+\))?$", "", name)  # Samsung's export timestamp, browser " (1)"
            record = NoteRecord(
                id=nid, owner_id=owner_id, name=name, created=time.time(), source=os.path.basename(src), info=info
            )
            # Claim the ID before startup adoption can see the metadata file.
            with transaction.atomic():
                # checked again here: the folder may have been deleted while the worker decoded the file
                record.folder = self.owned_folder(folder, owner_id) if folder else None
                record.save(force_insert=True)
                self.write_meta(record)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        return nid

    def compose(self, parts, owner_id, name, folder=None, quota=None, *, download=False):
        """A new note from pages of the owner's notes, in order: parts is [{"note": id, "pages": [0-based] or
        None for all}]. Joining notes, taking some pages out of one, or both. The originals don't change.
        Returns a note id, an open PDF for a one-off download, or None for an unowned source."""
        if self.worker is None:
            raise RuntimeError("single-note mode has no library folder")
        if not isinstance(parts, list) or not 0 < len(parts) <= COMPOSE_PARTS:
            raise ValueError("between 1 and %d parts" % COMPOSE_PARTS)
        segments = []
        for part in parts:
            note = self.get(part["note"], owner_id)
            if note is None:
                return None
            count = len(note.sizes)  # the background's pages: the ink the browser saved may have fewer or more
            pages = part.get("pages")
            if pages is None:
                pages = list(range(count))
            if not isinstance(pages, list) or not pages:
                raise ValueError("a part needs pages")
            if not all(type(p) is int and 0 <= p < count for p in pages):
                raise ValueError("no such page")
            segments.append((note, pages))
        if sum(len(pages) for _, pages in segments) > COMPOSE_PAGES:
            raise ValueError("too many pages")
        name = folder_name(name, segments[0][0].name)

        nid = uuid.uuid4().hex[:12]
        d = self.note_dir(nid)
        os.makedirs(os.path.join(d, "parts"))
        published = False
        try:
            plan, copied, pages_out, seen = [], {}, [], set()
            images_out = os.path.join(d, "note.images")
            os.makedirs(images_out)
            first, modes, ink_bytes = {}, set(), 0
            for note, pages in segments:
                if note.id not in copied:  # the worker reads only the new note's folder, so the parts go there
                    copied[note.id] = "parts/%d.pdf" % len(copied)
                    shutil.copyfile(note.bg, os.path.join(d, copied[note.id]))
                plan.append({"pdf": copied[note.id], "pages": pages, "title": note.name})
                ink = inkmod.load(note.path)
                first = first or ink
                modes.add(ink.get("snap") or False)
                if ink.get("page_w") != inkmod.PAGE_W:
                    raise ValueError("notes of another page width")
                sizes = {}
                for p in pages:
                    # sized before copying: a page repeated thousands of times must not fill the memory first
                    if p not in sizes:
                        sizes[p] = len(json.dumps(ink["pages"][p])) if p < len(ink["pages"]) else 0
                    ink_bytes += sizes[p]
                    if ink_bytes > COMPOSE_INK_BYTES:
                        raise ValueError("the new note would be too large")
                    page = copy.deepcopy(ink["pages"][p]) if p < len(ink["pages"]) else None
                    if not isinstance(page, dict) or not isinstance(page.get("strokes"), list):
                        page = {"strokes": []}
                    pages_out.append(_fresh_ids(page, seen, note.images, images_out))
            ink = {k: v for k, v in first.items() if k not in ("background", "pages")}
            ink.update(background="note.bg.pdf", pages=pages_out)
            if len(modes) > 1:
                # Notes with different text snap settings: the editor can only undo a snap it knows is on, so
                # every highlight goes back to how it was drawn, and snap starts off. Turning it on snaps them all.
                snapmod.unsnap(ink)
                ink.pop("snap", None)
            inkmod.save(ink, os.path.join(d, "note.ink.json"))
            with open(os.path.join(d, "compose.json"), "w") as f:
                json.dump({"segments": plan}, f)
            with self.worker.task("compose", nid) as output:
                info = read_result(output)
                for artifact in ("note.bg.pdf", "thumb.png"):
                    shutil.copyfile(output / artifact, os.path.join(d, artifact))
            shutil.rmtree(os.path.join(d, "parts"))
            os.remove(os.path.join(d, "compose.json"))
            if quota is not None and self.usage(owner_id) + self.note_bytes(nid, COMPOSED) > quota:
                raise QuotaExceeded
            if download:
                # The worker needs the temporary note, but the library should never list or adopt it.
                # On Linux the open descriptor remains readable after both job directories are removed.
                marker = bool(self.settings(owner_id).get("markerHidesPaper", True))
                with self.worker.task("export", nid, chapter=None, marker=marker) as output:
                    return (output / "export.pdf").open("rb")
            record = NoteRecord(id=nid, owner_id=owner_id, name=name, created=time.time(), source=COMPOSED)
            record.info = info
            with transaction.atomic():
                record.folder = self.owned_folder(folder, owner_id) if folder else None
                record.save(force_insert=True)
                self.write_meta(record)
            published = True
        finally:
            if not published:
                shutil.rmtree(d, ignore_errors=True)
        return nid

    def lift_images(self, nid):
        """Notes imported before images could move have them painted into the background. Import the kept
        source again, then take its plain background and its images; the note's own strokes stay. The old
        background and ink are kept as *.pre-images. A note.images/ folder marks a note whose images move.
        Returns how many images were lifted, None if none were."""
        d = self.note_dir(nid)
        if self.worker is None or os.path.isdir(os.path.join(d, "note.images")):
            return None
        if not os.path.isfile(os.path.join(d, "source.sdocx")):
            return None
        ink_path, folder = os.path.join(d, "note.ink.json"), os.path.join(d, "note.images")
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
                shutil.rmtree(folder + ".tmp", ignore_errors=True)  # left by an interrupted run
                copy_images(output, folder + ".tmp")
                for page, new in zip(ink["pages"], fresh["pages"], strict=True):
                    if new.get("images"):
                        page["images"] = page.get("images", []) + new["images"]
                shutil.copyfile(output / "note.bg.pdf", os.path.join(d, "note.bg.pdf.tmp"))
                os.replace(os.path.join(d, "note.bg.pdf.tmp"), os.path.join(d, "note.bg.pdf"))
                inkmod.save(ink, ink_path)
                os.replace(folder + ".tmp", folder)  # last: the folder marks the note as done
            else:
                os.makedirs(folder, exist_ok=True)
        return n or None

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
            record.delete()
            if self.accounts:  # nobody but the operator could restore it, and the user asked for it to be gone
                shutil.rmtree(self.note_dir(nid))
            else:
                dest = os.path.join(self.root(), "trash", nid)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.move(self.note_dir(nid), dest)
            self.notes.pop(nid, None)
        return True

    def remove_owner(self, user):
        """Accounts on: deletes a user with their notes, folders and settings, and removes the notes' files and
        caches at once. Returns how many notes went."""
        with self.lock, transaction.atomic():
            nids = list(self.owned_notes(user.pk).values_list("pk", flat=True))
            caches = []
            for nid in nids:
                self.notes.pop(nid, None)
                with contextlib.suppress(OSError):
                    caches.append(note_cache(os.path.join(self.note_dir(nid), "note.bg.pdf"), self.worker))
            user.delete()  # notes, folders, settings, quota, email addresses and Google links go with it
        for path in [*map(self.note_dir, nids), *caches]:
            shutil.rmtree(path, ignore_errors=True)
        return len(nids)

    def move_note(self, nid, owner_id, folder_id):
        """Puts a note in one of the owner's folders, or at the top level for None. False if either is not theirs."""
        with transaction.atomic():
            record = self.owned_note(nid, owner_id, for_update=True)
            folder = self.owned_folder(folder_id, owner_id) if folder_id is not None else None
            if record is None or (folder_id is not None and folder is None):
                return False
            record.folder = folder
            record.save(update_fields=["folder"])
        return True

    # --- folders ---
    def folders(self, owner_id):
        return [f.info() for f in Folder.objects.filter(owner_id=owner_id).order_by("name", "created")]

    def owned_folder(self, fid, owner_id, *, for_update=False):
        if not isinstance(fid, str) or not ID.fullmatch(fid):
            return None
        folders = Folder.objects.filter(owner_id=owner_id)
        if for_update:
            folders = folders.select_for_update()
        return folders.filter(pk=fid).first()

    def create_folder(self, owner_id, name, parent_id=None):
        """A new folder, in the parent folder if one is given. None if the parent is not the owner's."""
        name = folder_name(name)
        with transaction.atomic():
            parent = self.owned_folder(parent_id, owner_id) if parent_id is not None else None
            if parent_id is not None and parent is None:
                return None
            folder = Folder(id=uuid.uuid4().hex[:12], owner_id=owner_id, name=name, parent=parent, created=time.time())
            folder.save(force_insert=True)
        return folder.pk

    def rename_folder(self, fid, owner_id, name):
        with transaction.atomic():
            folder = self.owned_folder(fid, owner_id, for_update=True)
            if folder is None:
                return False
            folder.name = folder_name(name, folder.name)
            folder.save(update_fields=["name"])
        return True

    def color_folder(self, fid, owner_id, color):
        """Sets a folder's color, one of FOLDER_COLORS or "" for the default. ValueError for any other value."""
        if color not in FOLDER_COLORS:
            raise ValueError("unknown folder color")
        with transaction.atomic():
            folder = self.owned_folder(fid, owner_id, for_update=True)
            if folder is None:
                return False
            folder.color = color
            folder.save(update_fields=["color"])
        return True

    def move_folder(self, fid, owner_id, parent_id):
        """Puts a folder inside another, or at the top level for None. A folder can't go inside itself or
        anything it contains: that raises ValueError. False if either folder is not the owner's."""
        with transaction.atomic():
            # lock every folder of the owner: two moves at once could otherwise each pass the check and make a loop
            mine = {f.pk: f for f in Folder.objects.filter(owner_id=owner_id).select_for_update()}
            folder = mine.get(fid) if isinstance(fid, str) else None
            parent = mine.get(parent_id) if isinstance(parent_id, str) else None
            if folder is None or (parent_id is not None and parent is None):
                return False
            up = parent
            while up is not None:
                if up.pk == folder.pk:
                    raise ValueError("a folder can't go inside itself")
                up = mine.get(up.parent_id)
            folder.parent = parent
            folder.save(update_fields=["parent"])
        return True

    def delete_folder(self, fid, owner_id):
        """Removes a folder. Its notes and folders move up into its parent, so nothing inside is lost."""
        with transaction.atomic():
            folder = self.owned_folder(fid, owner_id, for_update=True)
            if folder is None:
                return False
            NoteRecord.objects.filter(owner_id=owner_id, folder=folder).update(folder=folder.parent_id)
            Folder.objects.filter(owner_id=owner_id, parent=folder).update(parent=folder.parent_id)
            folder.delete()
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
