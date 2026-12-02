"""Public synthetic SPI packets. Run with PYTHONPATH=src python -m unittest discover -s tests."""

import struct
import unittest

from spi import SpiError, decode


def frame(width, height, payload):
    header = bytes.fromhex("aa01000000140000000000") + struct.pack(">HHBHBB", width, height, 4, 1, 0, 0xE0)
    packet = struct.pack(">BBIBHBI", 0xAA, 2, 14 + len(payload), 0, 0, 0, 0) + payload
    return struct.pack("<I", len(header)) + header + struct.pack("<I", len(packet)) + packet


class SpiTest(unittest.TestCase):
    def test_literal_and_left_copy_at_cropped_edge(self):
        # Literal three-plane color block, then one bit copying it to the right.
        ramp = bytes(range(256))
        primary = b"\x30" + ramp + bytes([17]) * 256 + bytes([93]) * 256 + b"\x80"
        alpha = b"\x30" + ramp[::-1] + b"\x80"
        image = decode(frame(19, 13, primary + alpha))
        self.assertEqual(image.size, (19, 13))
        for y in range(13):
            for x in range(19):
                v = y * 16 + x % 16
                self.assertEqual(image.getpixel((x, y)), (93, v, 17, 255 - v))

    def test_intra_dc_with_no_residual(self):
        # Mode 3, unsplit, select DC from the two neutral edges, unary mask 0.
        # Each plane predicts 128. Signed color edges start at (128,256,256).
        color = "0001" + "0" + "0101" * 3
        alpha = "00010101"

        def pack(bits):
            return int(bits + "0" * (-len(bits) % 8), 2).to_bytes((len(bits) + 7) // 8, "big")

        image = decode(frame(16, 16, pack(color) + pack(alpha)))
        self.assertEqual(image.tobytes(), bytes([128]) * 1024)

    def test_reject_incomplete_packet(self):
        with self.assertRaises(SpiError):
            decode(frame(16, 16, b"\x30\x00"))


if __name__ == "__main__":
    unittest.main()
