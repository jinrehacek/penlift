"""Reader/editor for Samsung Notes .sdocx exports (reverse-engineered, partial).

Container: ZIP with note.note, pageIdInfo.dat (page order), <uuid>.page (one per page),
media/ (background PDF, if any; drawn-in images as .spi, pasted ones as PNG or JPEG), end_tag.bin.

Page header: see Page. A page either shows a page of the note's PDF (by index) or is
paper: a background color plus a built-in template (dots, lines).

Stroke record (all little-endian), located by the 3-byte marker 04 04 8E or 04 04 8A
(8A: no color field, the stroke has the default color, black):
  start+0   u32  record size (bytes, from start)
  start+4   u16  1
  start+6   u32  size - 0x18/0x1c/... (inner size)
  start+10  u8   2, u8 kind flags (0x25 pen, 0x65 straight/shape)
  start+12  04 04 8E <flags u8>     flags: 0x25 / 0x24 / 0x04 -> trailer 30 / 26 / 22 bytes
  start+16  u16  0
  start+18  u16  n points
  start+20  f64  x0, f64 y0                    (page units; page is 1440 wide)
  start+36  (n-1) x (i16 dx, i16 dy)           sign-magnitude, 1/32 page unit
  then 4 channels, each: f32 base + (n-1) sign-magnitude i16 deltas
            (pressure, time, tilt, orientation; scaling of deltas not needed for rendering)
  trailer:  u16 tool type (2 stylus), i32 pen settings id, [u32 ARGB color, only with 8E],
            f32 pen size, ..., f32 initial tolerance (last)
  time channel: i32 start + unsigned u16 deltas (ms); the others are f32 + sign-magnitude /4096
"""

import re
import struct
import zipfile

MARK = re.compile(rb"\x04\x04[\x8a\x8e]")
TRAILERS = (18, 22, 26, 30)
HAS_COLOR = 0x04  # bit of the marker's third byte
DEFAULT_COLOR = 0xFF000000
UUID16 = re.compile(rb"\$\x00((?:[0-9a-f-]\x00){36})")


def sm(v):
    return -(v & 0x7FFF) if v & 0x8000 else v


def to_sm(v):
    if not -0x7FFF <= v <= 0x7FFF:
        raise ValueError("delta out of range")
    return (0x8000 | -v) if v <= 0 else v  # Samsung writes zero as 0x8000


class Stroke:
    def __init__(self, data, start, page):
        self.page, self.start, self.data = page, start, data
        k = start + 12
        self.size = struct.unpack_from("<I", data, start)[0]
        self.end = start + self.size
        self.kind = data[start + 11]
        self.has_color = bool(data[k + 2] & HAS_COLOR)
        self.flags = data[k + 3]
        self.n = struct.unpack_from("<H", data, k + 6)[0]
        x, y = struct.unpack_from("<dd", data, k + 8)
        self.xy_off = k + 24
        m = self.n - 1
        dl = struct.unpack_from("<%dH" % (2 * m), data, self.xy_off)
        pts = [(x, y)]
        ix = iy = 0
        for i in range(m):
            ix += sm(dl[2 * i])
            iy += sm(dl[2 * i + 1])
            pts.append((x + ix / 32, y + iy / 32))
        self.points = pts
        chans = []
        p = self.xy_off + 4 * m
        for _ in range(4):
            base = struct.unpack_from("<f", data, p)[0]
            deltas = [sm(v) for v in struct.unpack_from("<%dH" % m, data, p + 4)]
            chans.append((base, deltas))
            p += 4 + 2 * m
        self.channels = chans  # pressure, time(ms), tilt, orientation: base + raw deltas
        self.pressure = self._channel(0)
        self.tilt = self._channel(2)  # radians
        t = struct.unpack_from("<i", data, self.xy_off + 4 * m + 4 + 2 * m)[0]  # time: i32 start, u16 deltas
        self.times = [t]
        for v in struct.unpack_from("<%dH" % m, data, self.xy_off + 4 * m + 4 + 2 * m + 4):
            t += v
            self.times.append(t)
        self.trailer_off = p
        if self.end - p not in TRAILERS:
            raise ValueError(f"unknown stroke trailer on page {page} at {start:#x}")
        if self.has_color:
            self.color_off = p + 6
            self.color = struct.unpack_from("<I", data, self.color_off)[0]  # ARGB
            p += 4
        else:
            self.color_off, self.color = None, DEFAULT_COLOR
        self.width = struct.unpack_from("<f", data, p + 6)[0]
        self.tool_type = struct.unpack_from("<H", data, self.trailer_off)[0]  # 2 = stylus
        tol = struct.unpack_from("<f", data, self.end - 4)[0]  # initial tolerance, the last style field
        self.tolerance = tol if self.end - self.trailer_off >= 26 and 0 <= tol <= 1000 else 0.0

    def _channel(self, i):
        b, dl = self.channels[i]
        out, acc = [b], 0
        for v in dl:
            acc += v
            out.append(b + acc / 4096)
        return out

    # --- in-place edits (record size unchanged; object hashes cover only uuid+mtime) ---
    def set_color(self, argb):
        if self.color_off is None:
            raise ValueError("this stroke has no color field")
        struct.pack_into("<I", self.data, self.color_off, argb)
        self.color = argb

    def set_points(self, pts):
        """Replace geometry with the same number of points (moves/reshapes a stroke)."""
        if len(pts) != self.n:
            raise ValueError("point count must stay %d" % self.n)
        x0, y0 = pts[0]
        struct.pack_into("<dd", self.data, self.xy_off - 16, x0, y0)
        px = py = 0
        for i, (x, y) in enumerate(pts[1:]):
            qx, qy = round((x - x0) * 32), round((y - y0) * 32)
            struct.pack_into("<HH", self.data, self.xy_off + 4 * i, to_sm(qx - px), to_sm(qy - py))
            px, py = qx, qy
        self.points = list(pts)

    @property
    def rgba(self):
        c = self.color
        return ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255, (c >> 24) / 255


def _is_record(data, start):
    return start >= 0 and data[start + 4 : start + 6] == b"\x01\x00" and data[start + 10] == 2


class Page:
    """Header fields (all little-endian; field mask bits in ascending order from flexible_offset):
      0 content bbox 4 x f64 | 2 template URI (i16 count, UTF-16) | 3 bg image media id i32
      4 bg image mode i32 | 5 bg ARGB u32 | 6 bg width i32 | 7 bg rotation i32
      8 PDF records: u16 count x (i32 media id, i32 PDF page index, 4 x i32/f32 rect)
      9 template type i32: 1-3 lines, 4-6 grid, 7-9 dots (narrow/medium/wide), 12 custom, 16 PDF
    Later fields (10 canvas cache, ...) are not needed and not read."""

    def __init__(self, name, data):
        self.name, self.data = name, bytearray(data)
        d = self.data
        layer_off, flex_off = struct.unpack_from("<II", d, 0)
        p = 8 + 1 + d[8]
        mask = int.from_bytes(d[p + 1 : p + 1 + d[p]], "little")
        p += 1 + d[p]
        self.w, self.h = struct.unpack_from("<II", d, p + 4)
        self.bg_color, self.template, self.pdf = 0xFFFFFFFF, 0, []
        p = flex_off
        for bit in range(10):
            if not mask >> bit & 1:
                continue
            if bit == 0:
                p += 32
            elif bit in (1, 2):
                if bit == 1:
                    break  # tag list: encoding unknown; nothing after it is needed often enough to guess
                n = struct.unpack_from("<h", d, p)[0]
                p += 2 + 2 * max(n, 0)
            elif bit == 5:
                self.bg_color = struct.unpack_from("<I", d, p)[0]
                p += 4
            elif bit == 8:
                n = struct.unpack_from("<H", d, p)[0]
                self.pdf = [struct.unpack_from("<ii", d, p + 2 + 24 * i) for i in range(n)]  # (media id, page index)
                p += 2 + 24 * n
            elif bit == 9:
                self.template = struct.unpack_from("<i", d, p)[0]
                p += 4
            else:
                p += 4
        self.blank = not self.pdf  # no PDF page behind it
        # layers: u16 count, u16 current, then per layer a frame of header_size bytes and a u32 object count
        n_layers = struct.unpack_from("<H", d, layer_off)[0]
        self.empty = (
            n_layers == 1
            and struct.unpack_from("<I", d, layer_off + 4 + struct.unpack_from("<I", d, layer_off + 4)[0])[0] == 0
        )
        self.strokes = [Stroke(d, m.start() - 12, name) for m in MARK.finditer(d) if _is_record(d, m.start() - 12)]


class ArchiveTooLarge(ValueError):
    pass


class Note:
    def __init__(self, path, *, archive_limits=None):
        self.path = path
        with zipfile.ZipFile(path) as z:
            self.infos = z.infolist()
            if archive_limits is not None:
                max_bytes, max_entries = archive_limits
                if len(self.infos) > max_entries or sum(i.file_size for i in self.infos) > max_bytes:
                    raise ArchiveTooLarge
            self.files = {i.filename: z.read(i) for i in self.infos}
        order = [m.group(1).decode("utf-16le") for m in UUID16.finditer(self.files["pageIdInfo.dat"])]
        self.pages = [Page(u, self.files[u + ".page"]) for u in order if u + ".page" in self.files]
        if len(self.pages) > 1 and self.pages[-1].empty and self.pages[-1].blank:
            self.pages.pop()  # the trailing empty page Samsung keeps for writing on; its export leaves it out
        self.pdf_name = next((f for f in self.files if f.startswith("media/") and f.endswith(".pdf")), None)

    def save(self, out):
        """Write back. Only same-size in-place edits are supported so far."""
        for p in self.pages:
            self.files[p.name + ".page"] = bytes(p.data)
        with zipfile.ZipFile(out, "w") as z:
            for i in self.infos:
                z.writestr(i, self.files[i.filename])
