"""Search a note's PDF text.

extract(pdf, out) runs pdftotext once and writes every word with its box to a tab-separated file:
    page  line  x0  y0  x1  y1  text        (PDF points, y down from the top, one word per row)
A 1,555-page textbook has about 950,000 words: as JSON with boxes that passes the worker's 32 MiB result cap, so the
words travel as a file, and the web process keeps a compact index of the few notes searched last.

search(path, query) finds the query in reading order, ignoring case and accents, also across line breaks within a
page, and returns each hit's page, one box per line it covers, and a snippet.
"""

import functools
import html
import os
import re
import subprocess
import threading
import unicodedata
from array import array
from dataclasses import dataclass

WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>')
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_HITS = 500
MAX_QUERY = 200
CONTEXT = 6  # words of snippet on each side


def extract(pdf, out, *, executable="pdftotext", scratch=None):
    """Write the words file for pdf to out; returns the page count."""
    scratch = scratch or str(out) + ".html"
    subprocess.run([executable, "-q", "-bbox-layout", str(pdf), str(scratch)], check=True)
    # pdftotext puts each page, line and word tag on a line of its own; read it a line at a time, since a
    # textbook's file runs to hundreds of megabytes
    page, line, pending = -1, -1, ""
    with open(scratch, encoding="utf-8", errors="replace") as src, open(out, "w", encoding="utf-8") as f:
        for row in src:
            if pending:  # a word whose text held a line break
                row = pending + row
                pending = ""
            s = row.lstrip()
            if s.startswith("<page "):
                page, line = page + 1, -1
            elif s.startswith("<line "):
                line += 1
            elif s.startswith("<word "):
                m = WORD.match(s)
                if not m:
                    pending = row if "</word>" not in row and len(row) < 10_000 else ""
                    continue
                word = " ".join(CONTROL.sub(" ", html.unescape(m[5])).split())
                if word:
                    x0, y0, x1, y1 = (round(float(v), 1) for v in m.groups()[:4])
                    f.write(f"{page}\t{max(line, 0)}\t{x0}\t{y0}\t{x1}\t{y1}\t{word}\n")
    os.remove(scratch)
    return page + 1


_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def lock(key):
    """One lock per words file: a slow typist sends a search per pause, and only the first should extract the text
    or build the index; the others wait for it instead of each taking a server thread to repeat the work."""
    with _guard:
        return _locks.setdefault(str(key), threading.Lock())


def fold(s):
    """Lowercase without accents: "Průvodce" and "pruvodce" match, and so do "ﬁ" and "fi"."""
    if s.isascii():
        return s.lower()  # most words; the same result, several times faster
    s = unicodedata.normalize("NFKD", s.casefold())
    return "".join(c for c in s if not unicodedata.combining(c))


@dataclass
class Page:
    folded: str  # the page's folded words joined by single spaces
    starts: array  # where each word starts in folded
    text: str  # the original words joined by single spaces
    offsets: array  # where each word starts in text, plus the end
    lines: array  # each word's line number
    boxes: array  # x0, y0, x1, y1 per word

    def words(self, a, b):
        """Original words a to b - 1 as one string."""
        a, b = max(0, a), min(b, len(self.starts))
        return self.text[self.offsets[a] : self.offsets[b]].strip() if a < b else ""


def _page(rows):
    folded, starts, at = [], array("I"), 0
    text, offsets, pos = [], array("I"), 0
    for _li, word in rows:
        w = fold(word) or "_"
        starts.append(at)
        folded.append(w)
        at += len(w) + 1
        offsets.append(pos)
        text.append(word)
        pos += len(word) + 1
    offsets.append(pos)
    return " ".join(folded), starts, " ".join(text), offsets


@functools.lru_cache(maxsize=3)
def index(path, _mtime):
    """Pages by number, built from the words file one page at a time (the rows come in page order)."""
    out = {}
    page, rows, lines, boxes = None, [], array("I"), array("f")

    def flush():
        if rows:
            out[page] = Page(*_page(rows), lines, boxes)

    with open(path, encoding="utf-8") as f:
        for row in f:
            p, li, x0, y0, x1, y1, word = row.rstrip("\n").split("\t")
            if int(p) != page:
                flush()
                page, rows, lines, boxes = int(p), [], array("I"), array("f")
            rows.append((int(li), word))
            lines.append(int(li))
            boxes.extend((float(x0), float(y0), float(x1), float(y1)))
    flush()
    return out


def page_text(path, page):
    """A page's printed text, one line of the PDF per line; empty for a page without text (a scan, or a blank)."""
    with lock(path):
        pages = index(str(path), os.stat(path).st_mtime_ns)
    p = pages.get(page)
    if p is None:
        return ""
    out, current, words = [], None, []
    for i, line in enumerate(p.lines):
        if line != current and words:
            out.append(" ".join(words))
            words = []
        current = line
        words.append(p.words(i, i + 1))
    if words:
        out.append(" ".join(words))
    return "\n".join(out)


def search(path, query):
    """Hits in page order, at most MAX_HITS: {"page", "rects": [[x0, y0, x1, y1], ...], "before", "match", "after"}.
    more is true when the limit cut the list."""
    q = " ".join(fold(query).split())[:MAX_QUERY]
    hits = []
    if not q:
        return hits, False
    with lock(path):
        pages = index(str(path), os.stat(path).st_mtime_ns)
    for p in sorted(pages):
        page = pages[p]
        at = page.folded.find(q)
        while at >= 0:
            if len(hits) == MAX_HITS:
                return hits, True
            first = _word_at(page.starts, at)
            last = _word_at(page.starts, at + len(q) - 1)
            hits.append(
                {
                    "page": p,
                    "rects": _rects(page, first, last),
                    "before": page.words(first - CONTEXT, first),
                    "match": page.words(first, last + 1),
                    "after": page.words(last + 1, last + 1 + CONTEXT),
                }
            )
            at = page.folded.find(q, at + 1)
    return hits, False


def _word_at(starts, pos):
    lo, hi = 0, len(starts) - 1
    while lo < hi:  # the last word that starts at or before pos
        mid = (lo + hi + 1) // 2
        if starts[mid] <= pos:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _rects(page, first, last):
    """One box per text line the hit covers."""
    rects: dict[int, list] = {}
    for i in range(first, last + 1):
        x0, y0, x1, y1 = page.boxes[4 * i : 4 * i + 4]
        r = rects.get(page.lines[i])
        if r is None:
            rects[page.lines[i]] = [x0, y0, x1, y1]
        else:
            r[0], r[1], r[2], r[3] = min(r[0], x0), min(r[1], y0), max(r[2], x1), max(r[3], y1)
    return [[round(v, 1) for v in r] for r in rects.values()]
