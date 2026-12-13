"""Run a note task locally or ask the worker service to stage its files in the shared cache."""

import contextlib
import hmac
import http.client
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from note_images import IMAGE_NAME
from worker_sandbox import UNAVAILABLE

TASK = Path(__file__).with_name("worker_task.py").resolve()
OUTPUTS = {
    "import": ("result.json", "note.ink.json", "note.bg.pdf", "thumb.png"),
    "compose": ("result.json", "note.bg.pdf", "thumb.png"),
    "sizes": ("result.json",),
    "lines": ("result.json",),
    "view": ("result.json", "view.pdf"),
    "words": ("result.json", "words.tsv"),
    "chapters": ("result.json",),
    "export": ("result.json", "export.pdf"),
    "page": ("result.json", "page.png"),
}
MESSAGES = {
    400: "bad request",
    403: "worker refused request",
    413: "Samsung Notes archive too large",
    422: "not a Samsung Notes file",
    503: "note processing failed",
}
EXIT_STATUS = {2: 400, 3: 413, 4: 422}

log = logging.getLogger(__name__)
_landlock_warning = threading.Event()
_warning_lock = threading.Lock()


class WorkerError(Exception):
    def __init__(self, status=503):
        self.status = status
        super().__init__(MESSAGES[status])


def cache_root():
    if configured := os.environ.get("PENLIFT_CACHE"):
        return Path(configured).resolve()
    default = Path(tempfile.gettempdir()) / f"penlift-cache-{os.getuid()}"
    default.mkdir(mode=0o700, exist_ok=True)
    st = default.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("default Penlift cache must be private")
    return default.resolve()


def data_root():
    return os.environ.get("PENLIFT_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"), "penlift"
    )


def limit(name, default):
    value = int(os.environ.get("PENLIFT_" + name, default))
    if value <= 0:
        raise ValueError(f"PENLIFT_{name} must be a positive integer")
    return value


def _arguments(op, args):
    if not isinstance(args, dict):
        raise WorkerError(400)
    if op == "import":
        if args.get("ext") not in (".pdf", ".sdocx"):
            raise WorkerError(400)
        return {"ext": args["ext"]}
    if op == "export":
        chapter = args.get("chapter")
        if (chapter is not None and type(chapter) is not int) or type(args.get("marker")) is not bool:
            raise WorkerError(400)
        return {"chapter": chapter, "marker": args["marker"]}
    if op == "page":
        page, dpi = args.get("page"), args.get("dpi")
        if type(page) is not int or page < 0 or type(dpi) is not int or not 30 <= dpi <= 300:
            raise WorkerError(400)
        if type(args.get("marker")) is not bool:
            raise WorkerError(400)
        return {"page": page, "dpi": dpi, "marker": args["marker"]}
    if op == "view":
        if args.get("dpi") not in (150, 200) or type(args["dpi"]) is not int:  # viewcopy.DPIS
            raise WorkerError(400)
        return {"dpi": args["dpi"]}
    return {}


def _note_path(root, nid, op, args):
    if not isinstance(nid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", nid):
        raise WorkerError(400)
    notes = root / "notes"
    note = notes / nid
    if note.resolve() != note or not note.is_dir():
        raise WorkerError(400)
    if op == "import":
        inputs = ["source" + args["ext"]]
    elif op == "compose":
        inputs = ["compose.json", "note.ink.json"]
    else:
        inputs = ["note.bg.pdf"]
    if op in ("export", "page"):
        inputs.append("note.ink.json")
    for name in inputs:
        path = note / name
        if path.is_symlink() or not path.is_file():
            raise WorkerError(400)
    return note


def _check_outputs(op, output):
    if output.resolve() != output:
        raise WorkerError()
    max_json = limit("WORKER_JSON_BYTES", 32 * 1024**2)
    for name in OUTPUTS[op]:
        st = (output / name).lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise WorkerError()
        if name.endswith(".json") and st.st_size > max_json:
            raise WorkerError()
    if op == "import":
        images(output)


def images(output):
    """The image files an import wrote to note.images/, after checking each one."""
    folder = output / "note.images"
    try:
        st = folder.lstat()
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(st.st_mode):
        raise WorkerError()
    found, total = [], 0
    for entry in os.scandir(folder):
        st = entry.stat(follow_symlinks=False)
        if not (re.fullmatch(IMAGE_NAME, entry.name) and stat.S_ISREG(st.st_mode) and st.st_nlink == 1):
            raise WorkerError()
        total += st.st_size
        found.append(Path(entry.path))
    if len(found) > limit("WORKER_IMAGES", 10_000) or total > limit("WORKER_IMAGE_BYTES", 1024**3):
        raise WorkerError()
    return found


class LocalWorker:
    def __init__(self, data, cache):
        self.root = Path(data).resolve()
        self.cache = cache
        self.wall_seconds = limit("WORKER_WALL_SECONDS", 120)
        self.limits = {
            "AS": limit("WORKER_MEMORY_BYTES", 2 * 1024**3),
            "CPU": limit("WORKER_CPU_SECONDS", 60),
            "FSIZE": limit("WORKER_FILE_BYTES", 1024**3),
        }
        self.archive_limits = [
            limit("SDOCX_MAX_BYTES", 1024**3),
            limit("SDOCX_MAX_ENTRIES", 10_000),
        ]

    def run(self, op, nid, args):
        if not isinstance(op, str) or op not in OUTPUTS:
            raise WorkerError(400)
        args = _arguments(op, args)
        note = _note_path(self.root, nid, op, args)
        jobs = self.cache / "jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        self._sweep(jobs)
        output = jobs / uuid.uuid4().hex
        output.mkdir(mode=0o700)
        try:
            self._run(op, note, output, args)
            _check_outputs(op, output)
        except (OSError, ValueError, WorkerError):
            shutil.rmtree(output, ignore_errors=True)
            raise
        return output

    def _sweep(self, jobs):
        """Remove staging dirs whose client gave up: a timed-out request never learns its dir's name."""
        cutoff = time.time() - 2 * self.wall_seconds
        for entry in os.scandir(jobs):
            with contextlib.suppress(OSError):
                if entry.is_dir(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    shutil.rmtree(entry.path, ignore_errors=True)

    def _run(self, op, note, output, args):
        programs = {"import": ["pdftocairo"], "compose": ["pdftocairo"], "lines": ["pdftotext"], "words": ["pdftotext"]}
        programs["page"] = ["pdftocairo"]
        poppler = {}
        for name in programs.get(op, ()):
            if not (exe := shutil.which(name)):
                raise WorkerError()
            poppler[name] = os.path.realpath(exe)
        config = json.dumps(
            {
                "args": args,
                "limits": self.limits,
                "archive_limits": self.archive_limits,
                "poppler": poppler,
            }
        ).encode()
        # The child needs no service secrets or user configuration. Use the job directory for temporary files.
        env = {
            "PATH": os.defpath,
            "LANG": "C",
            "HOME": str(output),
            "TMPDIR": str(output),
            "XDG_CACHE_HOME": str(output),
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
        }
        # File-backed stderr is covered by RLIMIT_FSIZE and never read into memory in full.
        with (
            tempfile.TemporaryFile(dir=output) as errors,
            subprocess.Popen(
                [sys.executable, "-I", "-B", str(TASK), op, str(note), str(output)],
                cwd=output,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=errors,
                start_new_session=True,
            ) as proc,
        ):
            try:
                proc.communicate(config, timeout=self.wall_seconds)
            except subprocess.TimeoutExpired as exc:
                raise WorkerError() from exc
            finally:
                # Also kill descendants if the entry point itself has already exited.
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                errors.seek(0)
                if errors.read(len(UNAVAILABLE)) == UNAVAILABLE:
                    with _warning_lock:
                        if not _landlock_warning.is_set():
                            log.warning("Landlock unavailable. Worker tasks run with resource limits only.")
                            _landlock_warning.set()
        if proc.returncode:
            raise WorkerError(EXIT_STATUS.get(proc.returncode, 503))


class RemoteWorker:
    def __init__(self, url, cache, token):
        self.url = urllib.parse.urlsplit(url)
        if self.url.scheme not in ("http", "https") or not self.url.hostname or self.url.username is not None:
            raise ValueError("PENLIFT_WORKER_URL must be an HTTP(S) URL")
        self.cache = cache
        self.headers = {"Content-Type": "application/json"}
        if token:
            self.headers["X-Penlift-Worker-Token"] = token
        self.timeout = limit("WORKER_WALL_SECONDS", 120) + 10

    def run(self, op, nid, args):
        connection = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
        conn = connection(self.url.hostname, self.url.port, timeout=self.timeout)
        try:
            body = json.dumps({"op": op, "note": nid, "args": args})
            conn.request("POST", self.url.path.rstrip("/") + "/task", body, self.headers)
            response = conn.getresponse()
            if response.status != 200:
                raise WorkerError(response.status if response.status in MESSAGES else 503)
            name = response.read(64).decode("ascii")
        except (OSError, UnicodeError, http.client.HTTPException) as exc:
            raise WorkerError() from exc
        finally:
            conn.close()
        if not re.fullmatch(r"[a-f0-9]{32}", name):
            raise WorkerError()
        return self.cache / "jobs" / name


class Worker:
    def __init__(self, data):
        self.cache = cache_root()
        url = os.environ.get("PENLIFT_WORKER_URL")
        self.backend = (
            RemoteWorker(url, self.cache, os.environ.get("PENLIFT_WORKER_TOKEN"))
            if url
            else LocalWorker(data, self.cache)
        )

    @contextlib.contextmanager
    def task(self, op, nid, **args):
        try:
            output = self.backend.run(op, nid, args)
            try:
                _check_outputs(op, output)
                yield output
            finally:
                shutil.rmtree(output, ignore_errors=True)
        except (OSError, ValueError) as exc:
            raise WorkerError() from exc

    def result(self, op, nid):
        with self.task(op, nid) as output:
            return read_result(output)


def read_result(output):
    with (output / "result.json").open() as f:
        return json.load(f)


def application(backend, token):
    def app(environ, start_response):
        status, body = _request(backend, token, environ)
        start_response(status, [("Content-Type", "text/plain"), ("Content-Length", str(len(body)))])
        return [body]

    return app


def _request(backend, token, environ):
    supplied = environ.get("HTTP_X_PENLIFT_WORKER_TOKEN", "").encode()
    if token and not hmac.compare_digest(token.encode(), supplied):
        return "403 Forbidden", b""
    if environ["PATH_INFO"] != "/task" or environ["REQUEST_METHOD"] != "POST":
        return "404 Not Found", b""
    try:
        request = json.load(environ["wsgi.input"])
        if not isinstance(request, dict):
            raise WorkerError(400)
        output = backend.run(request.get("op"), request.get("note"), request.get("args", {}))
    except (ValueError, RecursionError):
        return "400 Bad Request", b""
    except WorkerError as exc:
        return f"{exc.status} {http.client.responses[exc.status]}", b""
    except OSError:
        return "503 Service Unavailable", b""
    return "200 OK", output.name.encode("ascii")


def make_server(data, host="127.0.0.1", port=8766):
    import waitress

    backend = LocalWorker(data, cache_root())
    return waitress.create_server(
        application(backend, os.environ.get("PENLIFT_WORKER_TOKEN")),
        host=host,
        port=port,
        # as many as the web server's threads, so no request waits in this queue past its HTTP timeout
        threads=limit("WORKER_THREADS", 8),
        max_request_body_size=4096,
        ident="penlift-worker",
    )


def serve(data, host, port):
    srv = make_server(data, host, port)
    print(f"penlift worker listening on {host}:{srv.effective_port}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        srv.run()
