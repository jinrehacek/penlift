"""Decode independent Maetel RGBA frames used for embedded Samsung Notes images.

Each packet holds a group of 16-pixel block rows, color first, then alpha.
Prediction restarts at the group boundary but block copies can cross it.
"""

import struct

import numpy as np

from spi_tables import MASKS, RUN_LEVEL, TRANSFORM16_HALF


class SpiError(ValueError):
    pass


class Bits:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def read(self, n=1):
        end = self.pos + n
        if end > len(self.data) * 8:
            raise SpiError("truncated SPI packet")
        word = int.from_bytes(self.data[self.pos // 8 : (end + 7) // 8], "big")
        self.pos = end
        return (word >> (-end % 8)) & ((1 << n) - 1)

    def zeros(self, limit):
        n = 0
        while not self.read():
            n += 1
            if n > limit:
                raise SpiError("invalid SPI variable-length code")
        return n

    def positive(self):
        n = self.zeros(24)
        return (1 << n) + self.read(n)

    def align(self):
        self.pos += -self.pos % 8


def edges(frame, x, y, start):
    width = frame.shape[1]
    left = [128] * 33
    if x:
        left[1:17] = frame[y : y + 16, x - 1].tolist()
        left[17:] = [left[16]] * 16
    if y == start:
        return left, [left[1]] * 33
    above = frame[y - 1, x : min(width, x + 32)].tolist()
    above += [above[-1]] * (32 - len(above))
    corner = int(frame[y - 1, x - 1]) if x else above[0] if width > 16 else 128
    if not x:
        left = [above[0]] * 33
    else:
        left[0] = corner
    return left, [corner, *above]


def differential(bits, above, side, selector):
    step = (1, 2, 4, 1)[selector]
    period = (255 // step + 1 + (step > 1)) * step
    symbols = []
    prev, last = 255, 0
    while len(symbols) < side * side:
        if prev == last:
            count = bits.positive() - 1
            if count >= side * side - len(symbols):
                raise SpiError("invalid differential repeat")
            symbols.extend([last] * count)
        code = bits.zeros(21) * 4 + bits.read(2)
        prev, last = last, bits.read(8) if code == 87 else code
        symbols.append(last)
    if side == 8:
        if selector == 0:
            raise SpiError("unsupported reduced differential predictor")
        a = above[1:]
        above = [(a[max(0, i - 1)] + 2 * a[i] + a[i + 1] + 2) // 4 for i in range(0, 16, 2)]
    else:
        above = above[1:17]
    values = list(above)
    for symbol in symbols:
        delta = -(symbol + 1) // 2 if symbol % 2 else symbol // 2
        v = values[-side] + step * delta
        if v < -(step // 2):
            v += period
        elif v > 255 + step // 2:
            v -= period
        values.append(min(255, max(0, v)))
    pixels = np.array(values[side:]).reshape(side, side)
    if side == 16:
        return pixels
    rows = np.empty((16, 8), dtype=int)
    rows[0], rows[-1] = pixels[0], pixels[-1]
    rows[1:-1:2] = (3 * pixels[:-1] + pixels[1:] + 2) // 4
    rows[2:-1:2] = (pixels[:-1] + 3 * pixels[1:] + 2) // 4
    result = np.repeat(rows, 2, axis=1)
    result[:, 1:-1:2] = (rows[:, :-1] + rows[:, 1:] + 1) // 2
    return result


class Palette:
    def __init__(self):
        self.colors = np.zeros((256, 3), dtype=np.uint8)
        self.width = self.count = 0

    def block(self, bits):
        if bits.read():
            replace = bits.read()
            self.width = bits.read(4)
            count = bits.read(self.width) + 1
            if count > 256 or self.width > 8:
                raise SpiError("invalid SPI palette")
            if not self.width:
                color = [bits.read(8) for _ in range(3)]
                if replace:
                    self.colors[0] = color
                count = replace
            else:
                for i in range(0 if replace else self.count, count):
                    self.colors[i] = [bits.read(8) for _ in range(3)]
            self.count = count
        if not self.width:
            return self.colors[0, :, None, None]
        indices = []
        while len(indices) < 256:
            index, run = bits.read(self.width), bits.positive()
            if index >= self.count or run > 256 - len(indices):
                raise SpiError("invalid SPI palette run")
            indices.extend([index] * run)
        return self.colors[indices].T.reshape(3, 16, 16)


def predict(mode, left, above, side):
    n = side
    if mode in {4: (3, 6, 9), 8: range(3, 10), 16: range(3, 17)}[n]:
        corner = (left[1] + 2 * left[0] + above[1] + 2) // 4

        def smooth(edge):
            return (
                [corner]
                + [(a + 2 * b + c + 2) // 4 for a, b, c in zip(edge, edge[1:], edge[2:])]
                + [edge[-1]]
            )

        left, above = smooth(left), smooth(above)
    y, x = np.ogrid[:n, :n]
    if mode == 17:
        return (
            (n - 1 - x) * np.array(left[1 : n + 1])[:, None]
            + (x + 1) * above[n]
            + (n - 1 - y) * np.array(above[1 : n + 1])
            + (y + 1) * left[n]
            + n
        ) // (2 * n)
    if mode == 2:
        dc = (sum(left[1 : n + 1]) + sum(above[1 : n + 1]) + n) // (2 * n)
        out = np.full((n, n), dc)
        w = {4: 3, 8: 2, 16: 1}[n]
        out[0, :] = (w * np.array(above[1 : n + 1]) + (8 - w) * dc + 4) // 8
        out[:, 0] = (w * np.array(left[1 : n + 1]) + (8 - w) * dc + 4) // 8
        out[0, 0] = (w * (left[1] + above[1]) + (8 - 2 * w) * dc + 4) // 8
        return out
    direction = (5, 13, 0, 1, 3, 7, 9, 11, 15, 17, 2, 4, 6, 8, 10, 12, 14)[mode]
    horizontal = direction >= 10
    main, secondary = (left, above) if horizontal else (above, left)
    delta = direction - (13 if horizontal else 5)
    angle = (0, 5, 13, 21, 32)[abs(delta)] * (-1 if delta < 0 else 1)
    offset = (y + 1) * angle
    idx = x + offset // 32 + 1
    ref = np.array(main + [main[-1]] + [0] * n)
    for i in range(1, -(n * angle // 32) + 1):
        ref[-i] = secondary[(128 + i * (0, 1638, 630, 390, 256)[abs(delta)]) // 256]
    out = ((32 - offset % 32) * ref[idx] + offset % 32 * ref[idx + 1] + 16) // 32
    return out.T if horizontal else out


def scan_order(side, mode, q):
    variant = 0 if q or side == 16 else (1, 2, 0, 0, 1, 1, 0, 2, 2, 0, 0, 1, 1, 0, 0, 2, 2, 0)[mode]
    coords = [(y, x) for y in range(side) for x in range(side)]
    if variant == 1:
        return coords
    if variant == 2:
        return sorted(coords, key=lambda p: p[::-1])
    return sorted(coords, key=lambda p: (sum(p), -p[0] if sum(p) % 2 else p[0]))


def residual(bits, side, mode, q):
    result = np.zeros((side, side), dtype=int)
    scan = scan_order(side, mode, q)
    index = -1
    count = bits.positive()
    if count > len(scan):
        raise SpiError("invalid coefficient count")
    for _ in range(count):
        token = bits.positive()
        if token < 128:
            magnitude, run = RUN_LEVEL[token - 1]
        elif q:
            magnitude, run = divmod(token - 1, 256)
            magnitude -= 1
        else:
            magnitude, run = divmod(token - 128, len(scan))
            magnitude += 1
        index += run + 1
        if index >= len(scan) or not 0 <= magnitude <= 32767:
            raise SpiError("invalid SPI coefficient")
        result[scan[index]] = -magnitude if bits.read() else magnitude
    if q:
        return inverse_transform(result, q, count == 1 and index == 0)
    if mode < 2:
        result = result.cumsum(axis=mode)
    return result.astype(np.int16).astype(int)


def partition_edge(external, other, block, offset, depth, n):
    if depth == 0:
        return external[offset : offset + 2 * n + 1]
    corner = other[depth] if offset == 0 else int(block[offset - 1, depth - 1])
    values = [corner]
    for j in range(offset, offset + 2 * n):
        v = int(block[j, depth - 1]) if j < 16 else -100000
        values.append(values[-1] if v == -100000 else v)
    return values


def intra(bits, edges_pair, markers, q, plane):
    external_left, external_above = edges_pair
    pixels = np.full((16, 16), -100000)
    divided = bits.read()
    base = 8 if divided else 16
    for sy in range(0, 16, base):
        for sx in range(0, 16, base):
            n = base // 2 if divided and bits.read() else base
            parts = []
            for y in range(sy, sy + base, n):
                for x in range(sx, sx + base, n):
                    my, mx = y // 4 + 1, x // 4 + 1
                    l, a = int(markers[my, mx - 1]), int(markers[my - 1, mx])
                    l, a = (2 if l == 17 else l), (2 if a == 17 else a)
                    if bits.read():
                        mode = a if l != a and bits.read() else l
                    elif bits.read():
                        mode = 17 if bits.read() else 2
                    else:
                        mode = [m for m in range(18) if m not in (2, l)][bits.read(4)]
                    markers[my : my + n // 4, mx : mx + n // 4] = mode
                    parts.append((y, x, mode))
            if n == 4:
                row = sum(q >= t for t in (22, 27, 32, 37)) if q < 51 else 0
                code = bits.positive()
                if code > 64:
                    raise SpiError("invalid partition mask")
                mask = MASKS[row][code - 1]
            else:
                mask = (4, 0, 6, 7, 5, 2, 1, 3)[bits.zeros(7)]
            for i, (y, x, mode) in enumerate(parts):
                left = partition_edge(external_left, external_above, pixels, y, x, n)
                above = partition_edge(external_above, external_left, pixels.T, x, y, n)
                if (x, y, n) == (4, 4, 4):
                    above[5:] = above[1:5]
                pred = predict(mode, left, above, n)
                if mask & (1 << (len(parts) + 1 - i)):
                    pred += residual(bits, n, mode, q)
                    if plane == 3 or q:
                        pred = pred.clip(0, 511 if plane in (1, 2) else 255)
                pixels[y : y + n, x : x + n] = pred
    return pixels


def inverse_transform(coeff, q, dc_only):
    n = len(coeff)
    quotient, r = divmod(q, 6)
    if n == 16:
        scale = (40, 45, 51, 57, 64, 72)[r]
    elif n == 8:
        scales = (
            (320, 304, 400, 288, 384, 512),
            (352, 336, 448, 304, 416, 560),
            (416, 384, 528, 368, 496, 672),
            (448, 416, 560, 400, 528, 720),
            (512, 480, 640, 448, 608, 816),
            (576, 544, 736, 512, 688, 928),
        )
        tile = np.array([[0, 1, 2, 1], [1, 3, 4, 3], [2, 4, 5, 4], [1, 3, 4, 3]])
        scale = np.array(scales[r])[np.tile(tile, (2, 2))]
    else:
        scales = (
            (160, 208, 256),
            (176, 224, 288),
            (208, 256, 320),
            (224, 288, 368),
            (256, 320, 400),
            (288, 368, 464),
        )
        scale = np.array(scales[r])[(np.indices((4, 4)) % 2).sum(axis=0)]
    shift = quotient - {4: 4, 8: 6, 16: 3}[n]
    a = coeff * scale
    a = a << shift if shift >= 0 else (a + (1 << (-shift - 1))) >> -shift
    a = a.astype(np.int16).astype(int)
    if dc_only:
        return (a[0, 0] + 65) // 128 if n == 16 else (a[0, 0] + 32) // 64
    if n == 16:
        half = np.array(TRANSFORM16_HALF)
        matrix = np.concatenate((half, half[:, ::-1] * np.where(np.arange(16) % 2, -1, 1)[:, None]), axis=1)
        tmp = ((matrix.T @ a + 64) // 128).astype(np.int16).astype(int)
        return (tmp @ matrix + 2048) // 4096

    def transform(v, final=False):
        if n == 4:
            e, f = v[0] + v[2], v[0] - v[2]
            g, h = v[1] + (v[3] >> 1), v[3] - (v[1] >> 1)
            if final:
                e, f, g, h = np.array([e, f, g, h]).astype(np.int16).astype(int)
            return np.array([e + g, f - h, f + h, e - g])
        e, f, g, h = v[0] + v[4], v[0] - v[4], v[2] + (v[6] >> 1), v[6] - (v[2] >> 1)
        a, b, c, d = e + g, f - h, f + h, e - g
        t = v[5] - v[3] - v[7] - (v[7] >> 1)
        u = v[7] - v[3] - (v[3] >> 1) + v[1]
        w = v[7] + v[5] + (v[5] >> 1) - v[1]
        z = v[5] + v[3] + v[1] + (v[1] >> 1)
        e, f, g, h = z - (t >> 2), w - (u >> 2), u + (w >> 2), t + (z >> 2)
        return np.array([a + e, b - f, c + g, d + h, d - h, c - g, b + f, a - e])

    if n == 8:
        a[0, 0] += 32
    tmp = transform(a).astype(np.int16).astype(int)
    return (transform(tmp.T, final=True) + (32 if n == 4 else 0)) // 64


def decode(data):
    """Return a Pillow RGBA image. Reject unsupported frames before publishing any pixels."""
    from PIL import Image

    if len(data) < 28 or data[:15] != bytes.fromhex("14000000aa01000000140000000000"):
        raise SpiError("unsupported SPI header")
    width, height, color, group, refs, flags = struct.unpack_from(">HHBHBB", data, 15)
    if color != 4 or refs or flags != 0xE0 or not group:
        raise SpiError("unsupported SPI frame format")
    cols, rows = (width + 15) // 16, (height + 15) // 16
    if not width or not height or cols * rows > 65536:
        raise SpiError("unsupported SPI image size")
    if len(data) - 28 != int.from_bytes(data[24:28], "little"):
        raise SpiError("invalid SPI frame length")
    frame = np.full((4, rows * 16, cols * 16), 128, dtype=np.uint8)
    palette = Palette()
    pos = 28
    for first in range(0, rows, group):
        packet = data[pos : pos + 14]
        if len(packet) != 14 or packet[:2] != b"\xaa\x02":
            raise SpiError("missing SPI packet")
        length = int.from_bytes(packet[2:6], "big")
        fields = int.from_bytes(packet[10:], "big")
        selector = (fields >> 29) & 3
        c, d = (fields >> 21) & 255, (fields >> 13) & 255
        if (
            packet[6:10] != struct.pack(">BHB", 0, first // group, 0)
            or fields >> 31
            or fields & 31
            or not 14 <= length <= len(data) - pos
        ):
            raise SpiError("unsupported SPI packet fields")
        bits = Bits(memoryview(data)[pos + 14 : pos + length])
        pos += length
        palette.width = palette.count = 0
        for alpha in (False, True):
            planes = frame[3:] if alpha else frame[:3]
            markers = np.full((len(planes), 5, cols * 4 + 1), 2, dtype=np.uint8)
            for row in range(first, min(rows, first + group)):
                y = row * 16
                for col in range(cols):
                    x = col * 16
                    block = planes[:, y : y + 16, x : x + 16]
                    grid = markers[:, :, 4 * col : 4 * col + 5]
                    mode = 0 if bits.read() else 1 if bits.read() else 2 + bits.read(2)
                    if mode <= 1:
                        dx, dy = (1, 0) if col and mode == 0 else (0, 1)
                        if mode == 1 and not bits.read():
                            h = bits.positive()
                            dx = h // 2 * (-1 if h % 2 else 1)
                            dy = bits.positive() - 1
                        cx, cy = col - dx, row - dy
                        if not (0 <= cx < cols and 0 <= cy <= row and (cy < row or cx < col)):
                            raise SpiError("invalid SPI block reference")
                        block[:] = planes[:, cy * 16 : cy * 16 + 16, cx * 16 : cx * 16 + 16]
                    elif mode == 4 and not alpha:
                        block[:] = palette.block(bits)
                    elif mode == 5:
                        bits.align()
                        size = len(planes) * 256
                        offset = bits.pos // 8
                        raw = bits.data[offset : offset + size]
                        if len(raw) != size:
                            raise SpiError("truncated literal")
                        block[:] = np.frombuffer(raw, np.uint8).reshape(block.shape)
                        bits.pos += 8 * size
                    elif mode == 2 and not alpha:
                        reduced = bits.read()
                        for i, plane in enumerate(planes):
                            _, above = edges(plane, x, y, first * 16)
                            block[i] = differential(bits, above, 8 if reduced and i else 16, selector)
                    elif mode == 3:
                        boundaries = [edges(plane, x, y, first * 16) for plane in planes]
                        if alpha:
                            block[0] = intra(bits, boundaries[0], grid[0], 0, 3)
                        else:
                            q = min(c, d) if bits.read() else c
                            if q > 51:
                                raise SpiError("unsupported quantizer")
                            a, b, k = np.array(boundaries)
                            diff = k - b
                            t = b + diff // 2
                            e = a - t
                            transformed = (t + e // 2, e + 256, diff + 256)
                            lum, e, diff = [
                                intra(bits, v.tolist(), grid[i], q, i) for i, v in enumerate(transformed)
                            ]
                            e -= 256
                            diff -= 256
                            t = lum - e // 2
                            block[0] = (t + e).clip(0, 255)
                            block[1] = (t - diff // 2).clip(0, 255)
                            block[2] = (block[1].astype(int) + diff).clip(0, 255)
                    else:
                        raise SpiError("invalid SPI alpha mode")
                    if mode != 3:
                        grid[:, 1:, 1:] = 2
                markers[:, 0, :] = markers[:, 4, :]
            bits.align()
        if bits.pos != len(bits.data) * 8:
            raise SpiError("unexpected SPI packet tail")
    if pos != len(data):
        raise SpiError("unexpected SPI frame tail")
    return Image.fromarray(frame[[2, 0, 1, 3], :height, :width].transpose(1, 2, 0))
