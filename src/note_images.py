"""Placed rectangular images in Samsung Notes page layers: drawn-in images as .spi, pasted ones as PNG or JPEG."""

import hashlib
import io
import math
import os
import struct
import uuid
import warnings

RASTER = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}  # pasted images keep their own format
MAX_PIXELS = 65536 * 256  # what spi.decode() accepts; a larger image is skipped, not allowed to exhaust memory


def _media_kind(name):
    """'spi', a Pillow format name, or None for media that is not an image (the background PDF)."""
    ext = os.path.splitext(name)[1].lower()
    return "spi" if ext == ".spi" else RASTER.get(ext)


def media_files(files):
    """Read media bind IDs from the archive manifest."""
    data = files.get("media/mediaInfo.dat", b"")
    if len(data) < 6:
        return {}
    result = {}
    offset = 6
    for _ in range(int.from_bytes(data[4:6], "little")):
        if len(data) - offset < 10:
            break
        size, media_id, chars = struct.unpack_from("<IIH", data, offset)
        start = offset + 10
        end = offset + 4 + size
        if end < start or end > len(data):
            break
        if start + chars * 2 <= end:
            try:
                name = "media/" + data[start : start + chars * 2].decode("utf-16le")
            except UnicodeDecodeError:
                name = ""
            if _media_kind(name) and name in files:
                result[media_id] = name
        offset = end
    return result


def placement(data):
    """Read the plain image-fill variant. Ignore cropped or transformed variants."""
    pos = 0
    frames = {}
    for expected in (0, 6, 7, 3):
        if len(data) - pos < 12:
            return
        size, kind, flexible = struct.unpack_from("<IHI", data, pos)
        if kind != expected or not 12 <= size <= len(data) - pos:
            return
        frame = data[pos : pos + size]
        mask_pos = 11 + frame[10]
        if mask_pos >= size:
            return
        n = frame[mask_pos]
        mask = int.from_bytes(frame[mask_pos + 1 : mask_pos + 1 + n], "little")
        fixed = mask_pos + 1 + n
        if not fixed <= (flexible or size) <= size:
            return
        frames[kind] = mask, frame[fixed : flexible or size], frame[flexible or size :]
        pos += size
    fields, fixed, fill = frames[7]
    if pos != len(data):
        return
    if fields != 1 << 5 or frames[3][0] or len(fill) != 67 or len(fixed) < 40:
        return
    if struct.unpack_from("<I", fixed)[0] != 4 or struct.unpack_from("<f", fixed, 36)[0]:
        return
    bbox = struct.unpack_from("<4d", fixed, 4)
    if not all(map(math.isfinite, bbox)) or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        return
    size, effect, mode, media_id = struct.unpack_from("<IBBi", fill)
    if (size, effect, mode) != (62, 2, 0):
        return
    if struct.unpack_from("<9f", fill, 10) != (0, 0, 0, 0, 0, 0, 100, 100, 0) or any(fill[46:63]):
        return
    return media_id, bbox


def placements(page):
    data = memoryview(page.data)
    (pos,) = struct.unpack_from("<I", data)
    (layers,) = struct.unpack_from("<H", data, pos)
    pos += 4
    for _ in range(layers):
        (header,) = struct.unpack_from("<I", data, pos)
        hidden = data[pos + 8] and data[pos + 9] & 1
        pos += header
        (roots,) = struct.unpack_from("<I", data, pos)
        pos += 4
        descendants = 0
        while roots or descendants:
            kind, children, size = struct.unpack_from("<BHI", data, pos)
            pos += 7
            if size < 32 or pos + size > len(data):
                raise ValueError("invalid page object")
            if descendants:
                descendants -= 1
            else:
                roots -= 1
                if kind == 3 and not hidden:
                    image = placement(data[pos : pos + size - 32])
                    if image:
                        yield image
            descendants += children
            pos += size
        pos += 32


IMAGE_NAME = r"[0-9a-f]{16}\.png"  # what extract() writes; the server and the renderer accept nothing else


def decode(name, data):
    """A Pillow image of one media file, or ValueError for one we can't or won't decode."""
    kind = _media_kind(name)
    if kind == "spi":
        import spi

        return spi.decode(data)
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(data), formats=[kind])
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("image too large")
        image.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError(f"unreadable {kind} image") from error
    return image if image.mode in ("RGB", "RGBA") else image.convert("RGBA")


def extract(note, out_dir, page_w):
    """Write each placed image once as <hash>.png in out_dir. Returns, per note page, the placements as
    {"id", "file", "bbox": [x0, y0, x1, y1]} in ink units (the page is page_w wide)."""
    pages = [[] for _ in note.pages]
    # *@page_*.spi files are page previews; a note with no other image media has nothing placed to look for
    if not any(_media_kind(n) and n.startswith("media/") and "@page_" not in n for n in note.files):
        return pages
    assets = media_files(note.files)
    if not assets:
        return pages
    written = {}
    for i, pg in enumerate(note.pages):
        for media_id, (left, top, right, bottom) in placements(pg):
            name = assets.get(media_id)
            if not name:
                continue
            if name not in written:
                try:
                    pixels = decode(name, note.files[name])
                except ValueError as error:  # spi.SpiError is one
                    warnings.warn(f"Skipping {name}: {error}", stacklevel=2)
                    written[name] = None
                    continue
                buf = io.BytesIO()
                pixels.save(buf, "PNG")
                data = buf.getvalue()
                file = hashlib.sha256(data).hexdigest()[:16] + ".png"
                os.makedirs(out_dir, exist_ok=True)
                with open(os.path.join(out_dir, file), "wb") as f:
                    f.write(data)
                written[name] = file
            if written[name] is None:
                continue
            k = page_w / (pg.w or page_w)
            bbox = [round(v * k, 2) for v in (left, top, right, bottom)]
            pages[i].append({"id": str(uuid.uuid4()), "file": written[name], "bbox": bbox})
    return pages
