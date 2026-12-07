"""Every page and API route. The library and the server password come from the WSGI environ (see serve.py)."""

import functools
import json
import os
import urllib.parse

from django.http import FileResponse, HttpResponse, HttpResponseRedirect, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

import snap as snapmod
from library import MAX_UPLOAD, BadUpload
from worker import DPIS, MESSAGES, WorkerError

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "web")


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
    return send(read_file("sw.js"), "text/javascript", {"Service-Worker-Allowed": "/"})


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
    name = urllib.parse.unquote(request.headers.get("X-Filename", "upload.sdocx"))
    return json_response({"id": library(request).upload(os.path.basename(name), request.body, request.user.pk)})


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


@require_GET
@with_note
def get_ink(request, note):
    meta = {"name": note.name, "sizes": note.sizes, "library": note.library}
    return json_response({"meta": meta, "ink": note.ink})


@post_api
@with_note
def save_ink(request, note):
    note.save(body_json(request))
    return json_response({"saved": True})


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


@require_GET
@with_note
def page_image(request, note, page):
    page = int(page)
    try:
        dpi = int(request.GET.get("dpi", DPIS[0]))
    except ValueError:
        dpi = -1
    if not (0 <= page < len(note.sizes) and dpi in DPIS):
        return not_found()
    response = FileResponse(open(note.page_png(page, dpi), "rb"), content_type="image/png")  # noqa: SIM115
    del response["Content-Disposition"]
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
