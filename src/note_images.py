"""Placed rectangular SPI images in Samsung Notes page layers."""

import math
import struct
import warnings

import pikepdf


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
            if name.endswith(".spi") and name in files:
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


def pdf_image(pdf, pixels, space):
    image = pdf.make_stream(pixels.tobytes())
    image.Type = pikepdf.Name.XObject
    image.Subtype = pikepdf.Name.Image
    image.Width, image.Height = pixels.size
    image.ColorSpace = space
    image.BitsPerComponent = 8
    return image


def add_images(note, pdf):
    if not any(n.endswith(".spi") and "@page_" not in n for n in note.files):
        return False
    assets = media_files(note.files)
    if not assets:
        return False
    import spi

    decoded = {}
    added = False
    for pg, page in zip(note.pages, pdf.pages, strict=False):
        for media_id, (left, top, right, bottom) in placements(pg):
            name = assets.get(media_id)
            if not name:
                continue
            if name not in decoded:
                try:
                    pixels = spi.decode(note.files[name])
                except spi.SpiError as error:
                    warnings.warn(f"Skipping {name}: {error}", stacklevel=2)
                    decoded[name] = None
                    continue
                image = pdf_image(pdf, pixels.convert("RGB"), pikepdf.Name.DeviceRGB)
                image.SMask = pdf_image(pdf, pixels.getchannel("A"), pikepdf.Name.DeviceGray)
                decoded[name] = image
            image = decoded[name]
            if image is None:
                continue
            x0, _, x1, y1 = map(float, page.mediabox)
            scale = (x1 - x0) / pg.w
            resource = page.add_resource(image, pikepdf.Name.XObject)
            page.contents_add(b"q\n", prepend=True)
            page.contents_add(
                f"\nQ q {(right - left) * scale:.8f} 0 0 {(bottom - top) * scale:.8f} "
                f"{x0 + left * scale:.8f} {y1 - bottom * scale:.8f} cm {resource} Do Q\n".encode()
            )
            added = True
    return added
