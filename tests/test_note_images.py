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


class NoteImagesTest(unittest.TestCase):
    def assert_image_survives(self, manifest_tail=b"", image_prefix=b""):
        name = "fixture.spi"
        record = struct.pack("<IH", 5, len(name)) + name.encode("utf-16le")
        manifest = struct.pack("<IHI", 5304, 1 + bool(manifest_tail), len(record)) + record
        pixels = b"\x30" + bytes([90]) * 768 + b"\x30" + bytes([128]) * 256

        bounds = struct.pack("<I4df", 4, 16, 16, 32, 32, 0)
        fill = struct.pack("<IBBi9f", 62, 2, 0, 5, 0, 0, 0, 0, 0, 0, 100, 100, 0) + bytes(21)
        placement = shape_frame(0) + shape_frame(6) + shape_frame(7, bounds, fill, b"\x20") + shape_frame(3)
        layer = struct.pack("<IHHI6xI", 4, 1, 0, 10, 1 + bool(image_prefix))
        note = SimpleNamespace(
            files={"media/mediaInfo.dat": manifest + manifest_tail, f"media/{name}": frame(16, 16, pixels)},
            pages=[SimpleNamespace(data=layer + image_prefix + image_object(placement), w=720)],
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
