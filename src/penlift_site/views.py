"""Every page and API route. The library and the server password come from the WSGI environ (see serve.py)."""

import functools
import json
import logging
import os
import re
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

from allauth.core import ratelimit
from allauth.socialaccount.models import SocialAccount
from django.conf import settings as django_settings
from django.http import FileResponse, HttpResponse, HttpResponseRedirect, JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET, require_POST

import find as findmod
import ink as inkmod
import snap as snapmod
import viewcopy
from library import ID, MAX_UPLOAD, STORED, BadUpload, QuotaExceeded, safe_name
from worker import MESSAGES, WorkerError

from .middleware import accounts_on
from .models import AgentToken, Quota

WEB_DIR = str(django_settings.WEB_DIR)
log = logging.getLogger(__name__)


def library(request):
    return request.META["penlift.library"]


def read_file(name):
    with open(os.path.join(WEB_DIR, name), "rb") as f:
        return f.read()


def send(body, ctype, headers=None):
    return HttpResponse(body, content_type=ctype, headers=headers)


def json_response(obj, status=200):
    return JsonResponse(obj, status=status, safe=False)


def not_found(request=None, exception=None, error=None):
    return json_response({"error": error} if error else {}, 404)


def csrf_failure(request, reason=""):
    return json_response({"error": "cross-site request refused"}, 403)


def body_json(request, default=None):
    if not request.body and default is not None:
        return default
    return json.loads(request.body)


def worker_error(exc):
    status = 400 if exc.status in (400, 413, 422) else 503
    return json_response({"error": MESSAGES[exc.status if status == 400 else 503]}, status)


def post_api(view):
    """POST only; bad input becomes a 400 with the reason, oversized bodies a 413."""

    @functools.wraps(view)
    @require_POST
    def wrapped(request, *args, **kwargs):
        if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_UPLOAD:
            return json_response({"error": "file too large"}, 413)
        # fixed messages only: an exception's own text can describe the server's internals
        try:
            return view(request, *args, **kwargs)
        except BadUpload:
            return json_response({"error": BadUpload.message}, 400)
        except QuotaExceeded:
            return json_response({"error": QuotaExceeded.message}, 413)
        except WorkerError as exc:
            return worker_error(exc)
        except (ValueError, KeyError, TypeError, IndexError):
            return json_response({"error": "bad request"}, 400)

    return wrapped


def with_note(view):
    """Opens the requesting user's note, or answers 404."""

    @functools.wraps(view)
    def wrapped(request, nid, *args, **kwargs):
        try:
            note = library(request).get(nid, request.user.pk)
            if note is None:
                return not_found(error="no such note")
            return view(request, note, *args, **kwargs)
        except WorkerError as exc:
            return worker_error(exc)

    return wrapped


def with_note_record(view):
    """Checks ownership for routes that can use the database record without opening the note."""

    @functools.wraps(view)
    def wrapped(request, nid, *args, **kwargs):
        record = library(request).owned_note(nid, request.user.pk)
        if record is None:
            return not_found(error="no such note")
        return view(request, record, *args, **kwargs)

    return wrapped


def library_only(view):
    """Routes that make no sense for `penlift edit`, which has one note and no library folder."""

    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        if not library(request).data:
            return not_found()
        return view(request, *args, **kwargs)

    return wrapped


# ---------------- app shell ----------------
@require_GET
@ensure_csrf_cookie
def index(request):
    lib = library(request)
    if lib.single:
        return HttpResponseRedirect(f"/n/{lib.single}/")
    return send(read_file("library.html"), "text/html; charset=utf-8")


@require_GET
def icon_svg(request):
    return send(read_file("icon.svg"), "image/svg+xml")


ICONS = {name: name for name in ("icon-192.png", "icon-512.png", "icon-maskable.png")}


@require_GET
def icon_png(request, name):
    return send(read_file(ICONS[name]), "image/png", {"Cache-Control": "max-age=604800"})


@require_GET
def manifest(request):
    return send(read_file("manifest.webmanifest"), "application/manifest+json")


@require_GET
def service_worker(request):
    try:
        body = read_file(os.path.join("dist", "sw.js"))
    except FileNotFoundError:
        return not_found(error="the frontend is not built: npm ci && npm run build")
    return send(body, "text/javascript", {"Service-Worker-Allowed": "/"})


# ---------------- accounts ----------------
@require_GET
@ensure_csrf_cookie
def account_page(request):
    """Login, signup, email verification, password reset, the account page and settings: one page, routed by its
    path. Settings exist with accounts off as well."""
    return send(read_file("account.html"), "text/html; charset=utf-8")


@require_GET
def account(request):
    """Who is logged in and how much they store. Answers without a login, so pages can tell the mode."""
    if not accounts_on(request):
        return json_response({"accounts": False})
    user = request.user
    if not user.is_authenticated:
        return json_response({"accounts": True, "user": None})
    lib = library(request)
    return json_response(
        {
            "accounts": True,
            "user": {
                "email": user.email,
                "admin": user.is_staff,
                "password": user.has_usable_password(),
                "providers": sorted({a.provider for a in SocialAccount.objects.filter(user=user)}),
            },
            "usage": lib.usage(user.pk) if lib.data else 0,
            "quota": Quota.limit_for(user.pk),
        }
    )


@require_GET
@library_only
def account_archive(request):
    """Export the signed-in user's documents without including server credentials or temporary files."""
    user = request.user
    lib = library(request)
    manifest = {
        "email": user.email,
        "sign_in_with": [
            {"provider": a.provider, "id": a.uid, "profile": a.extra_data}
            for a in SocialAccount.objects.filter(user=user)
        ],
        "folders": lib.folders(user.pk),
        "settings": lib.settings(user.pk),
        "notes": [],
    }
    # Keep large libraries off the Python heap. FileResponse closes the temporary file after streaming.
    stream = tempfile.TemporaryFile()  # noqa: SIM115 - ownership passes to FileResponse
    try:
        with zipfile.ZipFile(stream, "w") as archive:
            for note in lib.owned_notes(user.pk):
                if not ID.fullmatch(note.pk):
                    raise OSError("invalid note id")
                folder = Path(lib.note_dir(note.pk))
                if folder.is_symlink():
                    raise OSError("invalid note folder")
                manifest["notes"].append({**note.metadata(), "folder": note.folder_id})
                images = folder / "note.images"
                files = [folder / name for name in (*STORED, "source.pdf", "source.sdocx", "note.bg.pdf")]
                if not images.is_symlink():
                    files.extend(images.glob("*.png"))
                for path in files:
                    if not path.is_symlink() and path.is_file():
                        archive.write(path, f"notes/{note.pk}/{path.relative_to(folder)}")
            archive.writestr("library.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        stream.seek(0)
        return FileResponse(stream, as_attachment=True, filename="penlift.zip", content_type="application/zip")
    except Exception:
        stream.close()
        raise


@post_api
@library_only
def delete_account(request):
    """Deletes the signed-in user with every note, file, folder and setting. They confirm with their password, or
    with their email address when they log in with Google only."""
    from django.contrib.auth import get_user_model, logout  # here, not above: keeps this PR clear of others' imports

    user = request.user
    given = body_json(request)
    if user.has_usable_password():
        if not ratelimit.consume(request, action="reauthenticate", user=user):
            return json_response({"error": "Too many attempts. Wait a few minutes."}, 429)
        if not user.check_password(str(given.get("password", ""))):
            return json_response({"error": "Wrong password."}, 400)
    elif str(given.get("email", "")).strip().lower() != user.email.lower():
        return json_response({"error": "That isn't your email address."}, 400)
    admins = get_user_model().objects.filter(is_superuser=True, is_active=True).exclude(pk=user.pk)
    if user.is_superuser and not admins.exists():  # the server would be left without anyone to run it
        return json_response({"error": "You are the only admin. Make someone else an admin first."}, 409)
    pk = user.pk
    n = library(request).remove_owner(user)
    logout(request)
    log.info("deleted account %s with %d notes", pk, n)
    return json_response({"ok": True})


@post_api
def remember(request):
    """The login form's "keep me logged in" box: a month-long session instead of one that ends with the browser."""
    request.session.set_expiry(django_settings.SESSION_COOKIE_AGE if body_json(request)["remember"] is True else 0)
    return json_response({"ok": True})


def admin_login(request, extra_context=None):
    if request.user.is_authenticated:  # logged in but not staff: the admin is not for them
        return json_response({"error": "admins only"}, 403)
    return HttpResponseRedirect("/login?" + urllib.parse.urlencode({"next": request.GET.get("next", "/admin/")}))


# ---------------- library ----------------
@require_GET
@library_only
def notes(request):
    return json_response(library(request).listing(request.user.pk))


@require_GET
@library_only
@with_note_record
def thumb(request, record):
    try:
        with open(os.path.join(library(request).note_dir(record.pk), "thumb.png"), "rb") as f:
            return send(f.read(), "image/png", {"Cache-Control": "private, max-age=86400"})
    except OSError:
        return not_found()


@post_api
@library_only
def upload(request):
    lib = library(request)
    quota = None
    if accounts_on(request):
        quota = Quota.limit_for(request.user.pk)
        # before the body is read: it can be hundreds of megabytes
        if lib.usage(request.user.pk) + int(request.META.get("CONTENT_LENGTH") or 0) > quota:
            raise QuotaExceeded
    name = urllib.parse.unquote(request.headers.get("X-Filename", "upload.sdocx"))
    folder = request.headers.get("X-Folder") or None
    if folder is not None and lib.owned_folder(folder, request.user.pk) is None:
        return not_found(error="no such folder")
    # the request itself, read straight to disk
    return json_response({"id": lib.upload(os.path.basename(name), request, request.user.pk, quota, folder)})


@post_api
@library_only
@with_note_record
def rename(request, record):
    if not library(request).rename(record.pk, request.user.pk, body_json(request)["name"]):
        return not_found(error="no such note")
    return json_response({"ok": True})


@post_api
@library_only
@with_note_record
def delete(request, record):
    if not library(request).trash(record.pk, request.user.pk):
        return not_found(error="no such note")
    return json_response({"ok": True})


@post_api
@library_only
@with_note_record
def move(request, record):
    if not library(request).move_note(record.pk, request.user.pk, body_json(request)["folder"]):
        return not_found(error="no such folder")
    return json_response({"ok": True})


@post_api
@library_only
def compose(request):
    """A new note from pages of the user's notes: join several, or take pages out of one."""
    lib, owner = library(request), request.user.pk
    req = body_json(request)
    folder = req.get("folder")
    if folder is not None and lib.owned_folder(folder, owner) is None:
        return not_found(error="no such folder")
    download = req.get("download") is True
    # A download stores nothing, so it doesn't count against the quota.
    quota = Quota.limit_for(owner) if accounts_on(request) and not download else None
    if quota is not None and lib.usage(owner) >= quota:
        raise QuotaExceeded
    name = req.get("name", "")
    result = lib.compose(req["parts"], owner, name, folder, quota, download=download)
    if result is None:
        return not_found(error="no such note")
    if download:
        return FileResponse(
            result, as_attachment=True, filename=safe_name(name or "") + ".pdf", content_type="application/pdf"
        )
    return json_response({"id": result})


# ---------------- folders ----------------
@library_only
def folders(request):
    lib = library(request)
    if request.method == "GET":
        return json_response(lib.folders(request.user.pk))
    return create_folder(request)


@post_api
def create_folder(request):
    req = body_json(request)
    fid = library(request).create_folder(request.user.pk, req["name"], req.get("parent"))
    if fid is None:
        return not_found(error="no such folder")
    return json_response({"id": fid})


@post_api
@library_only
def folder_action(request, fid, action):
    lib, owner = library(request), request.user.pk
    if action == "rename":
        done = lib.rename_folder(fid, owner, body_json(request)["name"])
    elif action == "move":
        done = lib.move_folder(fid, owner, body_json(request)["parent"])
    elif action == "color":
        done = lib.color_folder(fid, owner, body_json(request)["color"])
    else:
        done = lib.delete_folder(fid, owner)
    if not done:
        return not_found(error="no such folder")
    return json_response({"ok": True})


def settings(request):
    lib = library(request)
    if request.method == "GET":
        return json_response(lib.settings(request.user.pk))
    return save_settings(request)


@post_api
def save_settings(request):
    library(request).save_settings(request.user.pk, body_json(request))
    return json_response({"ok": True})


# ---------------- one note ----------------
@require_GET
@ensure_csrf_cookie
@with_note
def editor(request, note):
    return send(read_file("editor.html"), "text/html; charset=utf-8")


def ink(request, nid):
    return save_ink(request, nid) if request.method == "POST" else get_ink(request, nid)


def _ink_meta(request, note, version):
    # a scan's lighter viewing copy once it exists, at the resolution Settings picks (0: always the original). The
    # URL differs per file, so ranges of two files never mix; the version names the file for offline copies too.
    dpi = library(request).settings(request.user.pk).get("scanDpi", viewcopy.DPI)
    if dpi in viewcopy.DPIS and note.view(dpi):
        bg = f"view.pdf?dpi={dpi}&v={note.bg_version}-{dpi}"
    else:
        bg = f"bg.pdf?v={note.bg_version}"
    return {"name": note.name, "sizes": note.sizes, "library": note.library, "bg": bg, "version": version}


def _snapshot(note):
    # A save replaces the ink object. Keep its reference and version together, then serialize outside the lock.
    with note.guard:
        return note.ink, note.version


@require_GET
@with_note
def get_ink(request, note):
    ink, version = _snapshot(note)
    response = json_response({"meta": _ink_meta(request, note, version), "ink": ink})
    response["X-Ink-Version"] = version
    return response


@require_GET
@gzip_page
@with_note
def ink_outline(request, note):
    """Page layout, swatches and chapter counts without downloading paths or placed images."""
    ink, version = _snapshot(note)
    cached, summary = getattr(note, "_ink_summary", (None, None))
    if summary is None or cached != version:
        colors, tops, papers = {}, [], []
        for page in ink["pages"]:
            papers.append({"paper": page["paper"]} if page.get("paper") else {})
            ys = []
            for stroke in page["strokes"]:
                color = stroke["color"]
                colors[color] = colors.get(color, 0) + 1
                ys.append(min((pt[1] for pt in stroke["pts"]), default=0))
            tops.append(ys)
        summary = {"ink": {**ink, "pages": papers}, "colors": colors, "tops": tops}
        note._ink_summary = version, summary
    return json_response({"meta": _ink_meta(request, note, version), **summary})


def ink_pages(request, nid):
    return save_ink_pages(request, nid) if request.method == "POST" else get_ink_page(request, nid)


@require_GET
@gzip_page
@with_note
def get_ink_page(request, note):
    ink, version = _snapshot(note)
    if request.headers.get("If-Match") != version:
        return _conflict(version)
    try:
        index = int(request.GET.get("page", ""))
    except ValueError:
        return json_response({"error": "bad page"}, 400)
    if not 0 <= index < len(ink["pages"]):
        return not_found()
    return json_response(ink["pages"][index])


@post_api
@with_note
def save_ink_pages(request, note):
    """Only replace edited pages. A concurrent write after the snapshot is caught by Note.save."""
    patch = body_json(request)
    ink, version = _snapshot(note)
    if request.headers.get("If-Match") != version:
        return _conflict(version)
    pages = list(ink["pages"])
    changes = patch["pages"]
    if not isinstance(changes, dict) or not changes:
        raise ValueError
    for key, page in changes.items():
        i = int(key)
        if (
            str(i) != key
            or not 0 <= i < len(pages)
            or not isinstance(page, dict)
            or not isinstance(page.get("strokes"), list)
        ):
            raise ValueError
        pages[i] = page
    updated = {**ink, "pages": pages}
    if "snap" in patch:
        updated["snap"] = patch["snap"]
    return _save(note, updated, version)


@post_api
@with_note
def save_ink(request, note):
    return _save(note, body_json(request), request.headers.get("If-Match"))


def _conflict(version):
    return json_response({"error": "the note changed elsewhere", "version": version}, 409)


def _save(note, ink, expected):
    version = note.save(ink, expected)
    if version is None:
        return _conflict(note.version)
    return json_response({"saved": True, "version": version})


@require_GET
@with_note
def find(request, note):
    """Where the query occurs in the note's PDF text: page, line boxes in PDF points and a snippet per hit."""
    query = request.GET.get("q", "")
    if not query.strip() or len(query) > findmod.MAX_QUERY:
        return json_response({"error": "bad query"}, 400)
    hits, more = findmod.search(note.words(), query)
    return json_response({"hits": hits, "more": more})


@require_GET
@with_note
def textbox(request, note):
    """The text column as fractions of the page width: median over pages of the outermost words."""
    x0s, x1s = [], []
    for pw, lines in note.lines():
        ws = [w for words in lines for w in words]
        if len(ws) >= 20:
            x0s.append(min(w[0] for w in ws) / pw)
            x1s.append(max(w[2] for w in ws) / pw)
    if not x0s:
        return json_response({"x0": 0, "x1": 1})
    x0s.sort()
    x1s.sort()
    return json_response({"x0": x0s[len(x0s) // 2], "x1": x1s[len(x1s) // 2]})


@require_GET
@with_note
def chapters(request, note):
    return json_response(note.chapters)


RANGE = re.compile(r"bytes=(\d*)-(\d*)")


def _slice(f, left):
    """Streams `left` bytes from f, then closes it: a range can be most of a 300 MB book."""
    with f:
        while left > 0 and (chunk := f.read(min(left, 1 << 20))):
            left -= len(chunk)
            yield chunk


@require_GET
@with_note
def background(request, note):
    """The note's background PDF, which the editor renders with PDF.js. It reads the file in pieces: a request may
    ask for one byte range and gets 206 with that slice. The URL carries a version, so ranges never mix two files."""
    return _ranged(request, note.bg)


@require_GET
@with_note
def view_pdf(request, note):
    """The lighter viewing copy of a scanned background, in ranges like background()."""
    dpi = request.GET.get("dpi", str(viewcopy.DPI))
    path = note.view(int(dpi)) if dpi in {str(d) for d in viewcopy.DPIS} else None
    return _ranged(request, path) if path else not_found()


def _ranged(request, path):
    f = open(path, "rb")  # noqa: SIM115
    size = os.fstat(f.fileno()).st_size
    m = RANGE.fullmatch(request.headers.get("Range", ""))
    if not m or not (m[1] or m[2]):
        response = FileResponse(f, content_type="application/pdf")
        del response["Content-Disposition"]
        response["Accept-Ranges"] = "bytes"
        return response
    if m[1]:
        start, end = int(m[1]), min(int(m[2]) if m[2] else size - 1, size - 1)
    else:  # the last N bytes
        start, end = max(0, size - int(m[2])), size - 1
    if start >= size or start > end:
        f.close()
        response = HttpResponse(status=416)
        response["Content-Range"] = f"bytes */{size}"
        return response
    f.seek(start)
    response = StreamingHttpResponse(_slice(f, end - start + 1), status=206, content_type="application/pdf")
    response["Content-Length"] = str(end - start + 1)
    response["Content-Range"] = f"bytes {start}-{end}/{size}"
    response["Accept-Ranges"] = "bytes"
    return response


@require_GET
@with_note
def image(request, note, name):
    base = os.path.realpath(note.images)
    path = inkmod.image_path(base, name)
    if path is None:
        return not_found()
    path = os.path.realpath(path)
    # only files directly inside the note's image folder: no symlinks out
    if not path.startswith(base + os.sep) or os.path.dirname(path) != base or not os.path.isfile(path):
        return not_found()
    response = FileResponse(open(path, "rb"), content_type="image/png")  # noqa: SIM115
    del response["Content-Disposition"]
    response["Cache-Control"] = "max-age=31536000, immutable"  # the name is a hash of the content
    return response


@require_GET
@with_note
def export_file(request, note, name):
    base = os.path.realpath(note.export_dir)
    path = os.path.realpath(os.path.join(base, name))
    # only files directly inside the export folder: no ../, no subfolders, no symlinks out
    if not path.startswith(base + os.sep) or os.path.dirname(path) != base or not os.path.isfile(path):
        return not_found()
    cd = "attachment; filename*=UTF-8''" + urllib.parse.quote(name)
    response = FileResponse(open(path, "rb"), content_type="application/pdf")  # noqa: SIM115
    response["Content-Disposition"] = cd
    return response


@post_api
@with_note
def snap(request, note, mode):
    ink = body_json(request)  # the editor's current (possibly unsaved) state
    if mode == "snap":
        ink, done, total = snapmod.snap_lines(ink, note.lines(), request.GET.get("mode", "lines"))
        msg = "snapped %d of %d highlights" % (done, total)
    else:
        ink = snapmod.unsnap(ink)
        msg = "restored hand-drawn highlights"
    return json_response({"ink": ink, "msg": msg})


@post_api
@with_note
def snap_stroke(request, note):
    req = body_json(request)
    pw, lines = note.lines()[req["page"]]
    k = note.ink["page_w"] / pw
    one = snapmod.snap_stroke(req["stroke"], lines, k)
    if one:
        parts = [one]
    elif req.get("mode") == "smart":
        parts = snapmod.smart_snap_stroke(req["stroke"], lines, k, snapmod.body_height(lines, k))
    else:
        parts = None
    return json_response({"strokes": parts})


@post_api
@with_note
def export(request, note):
    req = body_json(request, default={})
    out = note.export(req.get("chapter"), library(request).settings(request.user.pk).get("markerHidesPaper", True))
    url = "exports/" + urllib.parse.quote(os.path.basename(out))
    return json_response({"pdf": out, "name": os.path.basename(out), "url": url, "download": note.library})


# ---------------- agents ----------------
# Read-only routes for agents: list notes, read a page as a picture with its handwriting or as printed text, and
# search the printed text across notes. With accounts on, an agent sends a token made on the Account page
# (Authorization: Bearer pl_...); the token opens only these routes (middleware.AGENT). With accounts off, the
# LAN password protects them like every other route. Pages are numbered from 1 here, as people count them.
AGENT_DPI = 110
SEARCH_BUDGET = 20  # seconds of reading notes' text per cross-note search
SEARCH_COLD = 3  # notes whose text is read for the first time per search


def _agent_note(record, folders):
    path, f = [], folders.get(record.folder_id)
    while f is not None and len(path) < 50:
        path.insert(0, f["name"])
        f = folders.get(f["parent"])
    return {"id": record.pk, "name": record.name, "folder": " / ".join(path), "pages": record.info.get("pages")}


@require_GET
@library_only
def agent_notes(request):
    lib = library(request)
    folders = {f["id"]: f for f in lib.folders(request.user.pk)}
    return json_response([_agent_note(r, folders) for r in lib.owned_notes(request.user.pk).order_by("name")])


@require_GET
@library_only
@with_note
def agent_note(request, note):
    record = library(request).owned_note(note.id, request.user.pk)
    folders = {f["id"]: f for f in library(request).folders(request.user.pk)}
    chapters = [{"title": c["title"], "path": c["path"], "page": c["page"] + 1, "end": c["end"]} for c in note.chapters]
    return json_response({**_agent_note(record, folders), "pages": len(note.ink["pages"]), "chapters": chapters})


def _page_number(note, n):
    if not 1 <= n <= len(note.ink["pages"]):
        raise ValueError("no such page")
    return n - 1


@require_GET
@library_only
@with_note
def agent_page_png(request, note, n):
    """Page n with its handwriting, highlights and images, as the PDF export draws them."""
    try:
        page = _page_number(note, int(n))
        dpi = min(max(int(request.GET.get("dpi", AGENT_DPI)), 30), 300)
    except ValueError:
        return not_found(error="no such page")
    marker = bool(library(request).settings(request.user.pk).get("markerHidesPaper", True))
    return send(note.page_png(page, dpi, marker), "image/png")


@require_GET
@library_only
@with_note
def agent_page_text(request, note, n):
    """Page n's printed text, one PDF line per line. Handwriting isn't text yet: read the picture for that."""
    try:
        page = _page_number(note, int(n))
    except ValueError:
        return not_found(error="no such page")
    return send(findmod.page_text(note.words(), page), "text/plain; charset=utf-8")


@require_GET
@library_only
def agent_search(request):
    """The query in the printed text of every note: hits with note, page and snippet. A note's text is read the first
    time it's searched, which takes seconds for a long book, so one search reads at most a few new notes and stops
    after SEARCH_BUDGET seconds; `skipped` lists the notes it didn't reach, and searching again reaches them."""
    query = request.GET.get("q", "")
    if not query.strip() or len(query) > findmod.MAX_QUERY:
        return json_response({"error": "bad query"}, 400)
    lib = library(request)
    records = list(lib.owned_notes(request.user.pk).order_by("name"))
    hits, skipped, cold, start = [], [], 0, time.monotonic()
    for record in records:
        if len(hits) >= findmod.MAX_HITS or time.monotonic() - start > SEARCH_BUDGET:
            skipped.append(record.pk)
            continue
        note = lib.get(record.pk, request.user.pk)
        if note is None:
            continue
        if not (note.cache / "words.tsv").exists():
            if cold >= SEARCH_COLD:
                skipped.append(record.pk)
                continue
            cold += 1
        try:
            found, _ = findmod.search(note.words(), query)
        except WorkerError:
            skipped.append(record.pk)
            continue
        for h in found[: findmod.MAX_HITS - len(hits)]:
            hits.append(
                {
                    "note": record.pk,
                    "name": record.name,
                    "page": h["page"] + 1,
                    **{k: h[k] for k in ("before", "match", "after")},
                }
            )
    return json_response({"hits": hits, "searched": len(records) - len(skipped), "skipped": skipped})


# ---------------- agent tokens (the Account page) ----------------
@library_only
def account_tokens(request):
    if request.method == "POST":
        return create_token(request)
    if request.method != "GET":
        return json_response({"error": "method not allowed"}, 405)
    tokens = AgentToken.objects.filter(user=request.user).order_by("-created")
    return json_response([t.info() for t in tokens])


@post_api
def create_token(request):
    if AgentToken.objects.filter(user=request.user).count() >= 20:
        return json_response({"error": "20 tokens at most: revoke one first"}, 400)
    token, key = AgentToken.make(request.user, str(body_json(request).get("name", "")))
    return json_response({**token.info(), "token": key})


@post_api
def revoke_token(request, tid):
    deleted, _ = AgentToken.objects.filter(user=request.user, pk=int(tid)).delete()
    return json_response({"ok": True}) if deleted else not_found(error="no such token")
