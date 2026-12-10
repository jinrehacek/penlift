import io
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from note_images import IMAGE_NAME, extract
from test_spi import frame


def shape_frame(kind, fixed=b"", fields=b"", mask=b""):
    header = bytes([0, len(mask)]) + mask
    flexible = 10 + len(header) + len(fixed)
    return struct.pack("<IHI", flexible + len(fields), kind, flexible) + header + fixed + fields


def image_object(payload):
    return struct.pack("<BHI", 3, 0, len(payload) + 32) + payload + bytes(32)


def manifest_record(media_id, name):
    return struct.pack("<IH", media_id, len(name)) + name.encode("utf-16le")


def placed_note(files, records, *, manifest_tail=b"", image_prefix=b""):
    """A one-page note that places media 5 at (16, 16)-(32, 32) on a 720-wide page."""
    body = b"".join(struct.pack("<I", len(r)) + r for r in records)
    manifest = struct.pack("<IH", 5304, len(records) + bool(manifest_tail)) + body
    bounds = struct.pack("<I4df", 4, 16, 16, 32, 32, 0)
    fill = struct.pack("<IBBi9f", 62, 2, 0, 5, 0, 0, 0, 0, 0, 0, 100, 100, 0) + bytes(21)
    placement = shape_frame(0) + shape_frame(6) + shape_frame(7, bounds, fill, b"\x20") + shape_frame(3)
    layer = struct.pack("<IHHI6xI", 4, 1, 0, 10, 1 + bool(image_prefix))
    return SimpleNamespace(
        files={"media/mediaInfo.dat": manifest + manifest_tail, **files},
        pages=[SimpleNamespace(data=layer + image_prefix + image_object(placement), w=720)],
    )


class NoteImagesTest(unittest.TestCase):
    def assert_image_survives(self, manifest_tail=b"", image_prefix=b""):
        name = "fixture.spi"
        pixels = b"\x30" + bytes([90]) * 768 + b"\x30" + bytes([128]) * 256
        note = placed_note(
            {f"media/{name}": frame(16, 16, pixels)},
            [manifest_record(5, name)],
            manifest_tail=manifest_tail,
            image_prefix=image_prefix,
        )
        with tempfile.TemporaryDirectory() as out:
            ((placed,),) = extract(note, out, 1440)
            self.assertRegex(placed["file"], IMAGE_NAME)
            self.assertEqual(placed["bbox"], [32, 32, 64, 64])  # note units scaled to the 1440-wide ink page
            with Image.open(Path(out) / placed["file"]) as image:
                self.assertEqual(image.size, (16, 16))
                self.assertEqual(image.getchannel("A").tobytes(), bytes([128]) * 256)
            self.assertEqual([p.name for p in Path(out).iterdir()], [placed["file"]])

    def test_truncated_manifest_keeps_parsed_images(self):
        for tail in (b"\x00", struct.pack("<IIH", 10, 6, 2)):
            with self.subTest(tail=tail):
                self.assert_image_survives(manifest_tail=tail)

    def test_truncated_placement_keeps_later_images(self):
        self.assert_image_survives(image_prefix=image_object(shape_frame(0)))

    def test_pasted_png_in_a_note_whose_only_spi_files_are_page_images(self):
        # Samsung keeps a pasted picture as the PNG it was; the .spi files here are page previews, never placed.
        source = io.BytesIO()
        Image.new("LA", (20, 10), (200, 77)).save(source, "PNG")
        png, page = "5@paste_261210_132542_565.png", "8@page_1000016.spi"
        note = placed_note(
            {f"media/{png}": source.getvalue(), f"media/{page}": b"not decoded"},
            [manifest_record(8, page), manifest_record(5, png)],
        )
        with tempfile.TemporaryDirectory() as out:
            ((placed,),) = extract(note, out, 1440)
            self.assertRegex(placed["file"], IMAGE_NAME)
            self.assertEqual(placed["bbox"], [32, 32, 64, 64])
            with Image.open(Path(out) / placed["file"]) as image:
                self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGBA", (20, 10)))
                self.assertEqual(image.getpixel((3, 3)), (200, 200, 200, 77))

    def test_unreadable_or_huge_pasted_images_are_skipped(self):
        huge = io.BytesIO()
        Image.new("1", (5000, 4000)).save(huge, "PNG")  # 20 MP, small on disk
        for data in (b"\x89PNG\r\n\x1a\n broken", huge.getvalue()):
            with self.subTest(size=len(data)):
                note = placed_note({"media/5@paste.png": data}, [manifest_record(5, "5@paste.png")])
                with tempfile.TemporaryDirectory() as out, self.assertWarns(UserWarning):
                    self.assertEqual(extract(note, out, 1440), [[]])
                    self.assertEqual(list(Path(out).iterdir()), [])
