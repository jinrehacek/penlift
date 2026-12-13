"""Page images and exports are cache: a timer in the web process deletes the ones nobody used lately.

PENLIFT_CACHE_HOURS  how long an unused export or text-line file stays (default 72)
"""

import contextlib
import logging
import os
import threading
import time

log = logging.getLogger(__name__)


def max_age():
    hours = float(os.environ.get("PENLIFT_CACHE_HOURS", 72))
    if hours <= 0:
        raise ValueError("PENLIFT_CACHE_HOURS must be positive")
    return hours * 3600


def purge(root, age, now=None):
    """Delete files under root/notes not touched for `age` seconds, then the folders left empty."""
    cutoff = (now or time.time()) - age
    notes = os.path.join(root, "notes")
    removed = 0
    emptied = set()  # removing an entry touches the folder's mtime, so remember which ones this pass cleared
    for top, _dirs, files in os.walk(notes, topdown=False):
        for name in files:
            path = os.path.join(top, name)
            with contextlib.suppress(OSError):
                if os.lstat(path).st_mtime < cutoff:
                    os.unlink(path)
                    removed += 1
                    emptied.add(top)
        if top != notes:
            with contextlib.suppress(OSError):
                if top in emptied or os.lstat(top).st_mtime < cutoff:
                    os.rmdir(top)  # only succeeds when empty
                    emptied.add(os.path.dirname(top))
    return removed


def touch(path):
    """Mark a cached file as used, so the purge keeps it."""
    with contextlib.suppress(OSError):
        os.utime(path)


def start(root, age=None, interval=3600):
    age = max_age() if age is None else age

    def loop():
        while True:
            try:
                purge(root, age)
            except Exception:
                log.exception("cache purge failed")
            time.sleep(interval)

    threading.Thread(target=loop, name="penlift-cache-purge", daemon=True).start()
