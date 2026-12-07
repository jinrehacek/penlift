import struct
import unittest
from types import SimpleNamespace

import pikepdf

from note_images import add_images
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
            pages=[SimpleNamespace(data=layer + image_prefix + image_object(placement), w=1440)],
        )
        with pikepdf.Pdf.new() as pdf:
            page = pdf.add_blank_page()
            self.assertTrue(add_images(note, pdf))
            (image,) = page.images.values()
            self.assertEqual(image.SMask.read_bytes(), bytes([128]) * 256)

    def test_truncated_manifest_keeps_parsed_images(self):
        for tail in (b"\x00", struct.pack("<IIH", 10, 6, 2)):
            with self.subTest(tail=tail):
                self.assert_image_survives(manifest_tail=tail)

    def test_truncated_placement_keeps_later_images(self):
        self.assert_image_survives(image_prefix=image_object(shape_frame(0)))
