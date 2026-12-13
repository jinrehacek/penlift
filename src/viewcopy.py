"""A lighter copy of a scanned background PDF, for viewing in the editor.

PDF.js downloads and decodes every image on a page it shows. A 300 DPI colour scan has a JPEG of about 5 MB per
page: on a 41-page scan, jumps took 4.6 s and the browser peaked near 1 GB. With the page images re-encoded at
150 DPI, jumps took 1.0 s, a session fetched 12.6 MB instead of 140 MB, and the peak was 540 MB.

make() changes nothing but image streams: the same pages, boxes, rotation and content streams, so ink, text
boxes and search marks land where they did. The original stays the note's background for export, thumbnails,
text and search; only the editor's page view reads the copy.
"""

import io
import os
import time

import pikepdf
from PIL import Image

DPI = 150  # default target resolution: the image's long side over the page's long side
DPIS = (150, 200)  # the choices in Settings; 200 keeps small print sharper but takes about 3x the CPU, because
# the JPEG decoder shrinks only by 1/2, 1/4 or 1/8: on the 41-page scan, 25 MB and 13.7 s against 16 MB and 4.1 s
MIN_RATIO = 4 / 3  # images below this many times the target stay as they are
MIN_BYTES = 200_000  # small images aren't worth a re-encode
QUALITY = 80
MIN_SAVING = 0.3  # keep a copy only if it is this much smaller than the original
CPU_BUDGET = 40  # seconds; the worker allows 60. Later pages keep their original images.


def _plain_jpeg(img):
    """A baseline 8-bit gray or RGB JPEG that the re-encode reproduces faithfully: no masks, no decode array, no
    CMYK or indexed colour."""
    if img.get("/Filter") != "/DCTDecode" or img.get("/BitsPerComponent") != 8:
        return False
    if any(k in img for k in ("/SMask", "/Mask", "/Decode", "/ImageMask", "/DecodeParms")):
        return False
    cs = img.get("/ColorSpace")
    if cs in ("/DeviceRGB", "/DeviceGray"):
        return True
    return isinstance(cs, pikepdf.Array) and cs[0] == "/ICCBased" and int(cs[1].get("/N", 0)) in (1, 3)


def make(src, dst, *, dpi=DPI, budget=CPU_BUDGET):
    """Writes the viewing copy of src to dst. Returns what it did; "kept" false means it wrote nothing, because
    the copy would not have been enough smaller."""
    start = time.process_time()
    seen, done, before, after = set(), 0, 0, 0
    with pikepdf.open(src) as pdf:
        for page in pdf.pages:
            box = page.mediabox  # long side to long side: scanned pages often come as landscape boxes with /Rotate
            long_in = max(abs(float(box[2] - box[0])), abs(float(box[3] - box[1]))) / 72
            for img in page.get_images().values():
                key = img.objgen
                if key in seen or not _plain_jpeg(img):
                    continue
                seen.add(key)
                w, h = int(img.Width), int(img.Height)
                raw = img.read_raw_bytes()
                k = dpi / (max(w, h) / long_in)  # the scale that brings the image to dpi
                if k * MIN_RATIO > 1 or len(raw) < MIN_BYTES:
                    continue
                size = (max(1, round(w * k)), max(1, round(h * k)))
                try:
                    im = Image.open(io.BytesIO(raw))
                    if im.mode not in ("L", "RGB"):
                        continue
                    im.draft(im.mode, size)  # decode at 1/2, 1/4 or 1/8 scale inside the DCT: far less work
                    if im.size[0] > size[0] * 1.15:  # close enough is kept: a resize triples the time
                        im = im.resize(size, Image.Resampling.LANCZOS)
                    size = im.size
                    out = io.BytesIO()
                    im.save(out, "JPEG", quality=QUALITY, optimize=True)
                except (OSError, ValueError):
                    continue  # a JPEG Pillow can't read stays as it was
                if out.tell() >= len(raw):
                    continue
                img.write(out.getvalue(), filter=pikepdf.Name.DCTDecode)
                img.Width, img.Height = size
                done += 1
                before += len(raw)
                after += out.tell()
            if time.process_time() - start > budget:
                break  # the remaining pages keep their original images
        result = {"images": done, "saved_bytes": before - after, "cpu_s": round(time.process_time() - start, 1)}
        result["kept"] = done > 0 and (before - after) >= MIN_SAVING * os.path.getsize(src)
        if result["kept"]:
            pdf.save(dst, linearize=True)
    return result
