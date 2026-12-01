"""Reader/editor for Samsung Notes .sdocx exports (reverse-engineered, partial).

Container: ZIP with note.note, pageIdInfo.dat (page order), <uuid>.page (one per page),
media/ (background PDF), end_tag.bin.

Stroke record (all little-endian), located by the 3-byte marker 04 04 8E:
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
  trailer:  u16 pen, u16 ?, u16 0, u32 ARGB color, f32 width, ...
"""
import re
import struct
import zipfile

MARK = re.compile(rb"\x04\x04\x8e")
TRAILER = {0x25: 30, 0x24: 26, 0x04: 22}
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
        b, dl = chans[0]
        acc = 0
        self.pressure = [b]
        for v in dl:
            acc += v
            self.pressure.append(b + acc / 4096)
        self.trailer_off = p
        assert p + TRAILER[self.flags] == self.end, (page, hex(start))
        self.color_off = p + 6
        self.color = struct.unpack_from("<I", data, self.color_off)[0]  # ARGB
        self.width = struct.unpack_from("<f", data, self.color_off + 4)[0]

    # --- in-place edits (record size unchanged; object hashes cover only uuid+mtime) ---
    def set_color(self, argb):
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


class Page:
    def __init__(self, name, data):
        self.name, self.data = name, bytearray(data)
        self.strokes = [Stroke(self.data, m.start() - 12, name) for m in MARK.finditer(self.data)]


class Note:
    def __init__(self, path):
        self.path = path
        with zipfile.ZipFile(path) as z:
            self.infos = z.infolist()
            self.files = {i.filename: z.read(i.filename) for i in self.infos}
        order = [m.group(1).decode("utf-16le") for m in UUID16.finditer(self.files["pageIdInfo.dat"])]
        self.pages = [Page(u, self.files[u + ".page"]) for u in order if u + ".page" in self.files]
        self.pdf_name = next(f for f in self.files if f.startswith("media/") and f.endswith(".pdf"))

    def save(self, out):
        """Write back. Only same-size in-place edits are supported so far."""
        for p in self.pages:
            self.files[p.name + ".page"] = bytes(p.data)
        with zipfile.ZipFile(out, "w") as z:
            for i in self.infos:
                z.writestr(i, self.files[i.filename])
