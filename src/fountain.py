"""Samsung Notes FountainPen ("18;0;100;" profile) stroke width, per input point.

Samsung draws a fountain stroke as round stamps every 0.82 page units along quadratic
curves through the point midpoints. A stamp's diameter comes from pressure, pen tilt and
the stroke direction (downstrokes are wider than upstrokes), limited in how fast it may
change, floored at a third of the pen size, then smoothed over time in a second pass.

The rules follow the native-traced description in twangodev/sdocx (docs and
crates/sdocx/src/ink/fountain.rs); this is an independent Python port of the width rules
only, in float64, without stamp placement. `widths()` returns the stamp diameter at every
input point. The renderers use these diameters to build a filled vector outline.
"""

import itertools
import math

REPEAT = 0.82  # stamp spacing, page units
OUTLINE_STEP = 0.5  # maximum distance between samples when smoothing dense strokes


def _quad_len(a, b, c, n=8):
    """Length of the quadratic Bézier a-b-c (control b), by chords."""
    L, px, py = 0.0, a[0], a[1]
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        x = u * u * a[0] + 2 * u * t * b[0] + t * t * c[0]
        y = u * u * a[1] + 2 * u * t * b[1] + t * t * c[1]
        L += math.hypot(x - px, y - py)
        px, py = x, y
    return L


class _Tolerance:
    """Skips jitter: points closer than the tolerance that don't turn or extend the path."""

    def __init__(self, p, t):
        self.large, self.small = t, t / 5
        self.last = self.previous = self.farthest = p
        self.distance = 0.0

    def skip(self, p):
        dx, dy = p[0] - self.last[0], p[1] - self.last[1]
        d = math.hypot(dx, dy)
        if d > self.large:
            return False
        if self.distance > 0 and d > self.small:
            px, py = self.last[0] - self.previous[0], self.last[1] - self.previous[1]
            if d * (math.hypot(px, py) * 0.865) > dx * px + dy * py:
                return False
        if self.distance > self.small:
            fx, fy = p[0] - self.farthest[0], p[1] - self.farthest[1]
            if math.hypot(fx, fy) > self.small:
                return fx * (self.farthest[0] - self.last[0]) + fy * (self.farthest[1] - self.last[1]) >= 0
        return True

    def drop(self, p):
        d = math.hypot(self.last[0] - p[0], self.last[1] - p[1])
        if d > self.distance:
            self.distance, self.farthest = d, p

    def accept(self, p):
        self.previous, self.last, self.distance = self.last, p, 0.0


def _smooth(hist, stylus):
    """Second-pass width values: forward window average, then 15 % exponential smoothing."""
    window, start = (3, 9) if stylus else (1, 3)
    vals = [w for _, w in hist]
    out = list(vals)
    for i in range(1, len(vals)):
        end = min(i + min(i, window), len(vals))
        w = sum(vals[i:end]) / (end - i)
        if i > start:
            w = out[i - 1] + (w - out[i - 1]) * 0.15
        out[i] = w
    return out


def _pass(pts, pres, tilts, times, size, tol, stylus, smoothed):
    """One sampling pass. Returns (per-point width or None, width history [(time, raw)])."""
    n = len(pts)
    lookup = dict(zip((t for t, _ in smoothed[0]), smoothed[1], strict=False)) if smoothed else None
    hist = []

    def width_at(time, raw):
        if lookup is None:
            if not hist or hist[-1][0] < time:
                hist.append((time, raw))
            return raw
        return lookup.get(time, raw)

    first = pts[0]
    p0 = pres[0] if stylus else 0.5
    width = width_at(times[0], size * 0.5 * min(p0, 1))
    previous = midpoint = first
    residual, alternate = 0.0, False
    ratios, ratio_count = [0.0, 0.0, 0.0], 0
    tolerance = _Tolerance(first, tol)
    short = 5.0
    out = [None] * n
    out[0] = width
    for i in range(1, n - 1):
        p = pts[i]
        pressure = min(pres[i] if stylus else 0.5, 1.0)
        tilt = tilts[i] if stylus and tilts else 0.8
        tilt = max(min(math.degrees(tilt), 75) - 15, 0) / 60 * 3
        if tolerance.skip(p):
            tolerance.drop(p)
            continue
        dx, dy = p[0] - previous[0], p[1] - previous[1]
        dist = math.hypot(dx, dy)
        if dist < short:
            alternate = not alternate
            if not alternate:
                tolerance.drop(p)
                continue
        else:
            alternate = True
        mid = ((previous[0] + p[0]) / 2, (previous[1] + p[1]) / 2)
        r = dy / dist if dist else 0.0
        if ratio_count == 0:
            ratios = [r, r, r]
        ratios[ratio_count % 3] = r
        ratio_count += 1
        ratio = sum(ratios) / 3
        raw = size / 3 + (tilt * 0.5 + pressure) * size * 0.5
        target = (ratio * raw * 0.8 + raw) * 0.5
        step = size / (4 if ratio > 0 else 2)
        limited = (width - step if width > target else width + step) if abs(width - target) > step else target
        w = width_at(times[i], max(limited, pressure * 0.7 * size, size / 3))
        L = _quad_len(midpoint, previous, mid)
        if L == 0 or residual > L:
            tolerance.drop(p)
            continue
        d = residual
        while d <= L:
            d += REPEAT
        residual = d - L
        previous, midpoint, width = p, mid, w
        out[i] = w
        tolerance.accept(p)
    out[-1] = width
    return out, hist


def widths(pts, pres, tilts, times, size, tolerance=0.0, stylus=True):
    """Stamp diameter at each input point (page units). Points Samsung skips as jitter
    get the width interpolated from their neighbours."""
    if len(pts) < 3:
        return [max(size * 0.5 * min(pres[0] if stylus else 0.5, 1), 0.2)] * len(pts)
    size = min(max(size, 0.4), 800)
    _, hist = _pass(pts, pres, tilts, times, size, tolerance, stylus, None)
    sm = _smooth(hist, stylus) if hist else []
    out, _ = _pass(pts, pres, tilts, times, size, tolerance, stylus, (hist, sm))
    known = [i for i, w in enumerate(out) if w is not None]
    for a, b in itertools.pairwise(known):
        for j in range(a + 1, b):
            out[j] = out[a] + (out[b] - out[a]) * (j - a) / (b - a)
    return [max(w, 0.2) for w in out]


def _outline_samples(pts, diameters):
    points = []
    distances = []
    length = 0
    for (x, y, *_), width in zip(pts, diameters, strict=False):
        radius = width / 2
        if points:
            px, py, previous_radius = points[-1]
            step = math.hypot(x - px, y - py)
            if not step:
                points[-1] = (x, y, max(radius, previous_radius))
                continue
            length += step
        points.append((x, y, radius))
        distances.append(length)

    intervals = math.ceil(length / OUTLINE_STEP)
    if intervals >= len(points) - 1:
        return points

    # Space the samples evenly so clustered stylus events don't kink the outline.
    samples = [points[0]]
    j = 1
    for i in range(1, intervals):
        at = length * i / intervals
        while distances[j] < at:
            j += 1
        t = (at - distances[j - 1]) / (distances[j] - distances[j - 1])
        samples.append(tuple(a + (b - a) * t for a, b in zip(points[j - 1], points[j], strict=False)))
    samples.append(points[-1])

    # Smooth the center and radius together, keeping the endpoints in place.
    interior = [
        tuple((a + 2 * b + c) / 4 for a, b, c in zip(prev, curr, nxt, strict=False))
        for prev, curr, nxt in zip(samples, samples[1:], samples[2:], strict=False)
    ]
    return [samples[0], *interior, samples[-1]]


def outline(pts, diameters):
    """The two sides of the smoothed stroke and the round caps, in page units."""
    points = _outline_samples(pts, diameters)
    left, right, caps = [], [], [points[0]]
    for i, (x, y, r) in enumerate(points):
        ax, ay, _ = points[max(0, i - 1)]
        bx, by, _ = points[min(i + 1, len(points) - 1)]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy) or 1
        nx, ny = -dy * r / length, dx * r / length
        left.append((x + nx, y + ny))
        right.append((x - nx, y - ny))
        if 0 < i < len(points) - 1:
            ux, uy, vx, vy = x - ax, y - ay, bx - x, by - y
            if ux * vx + uy * vy < 0.5 * math.hypot(ux, uy) * math.hypot(vx, vy):
                caps.append(points[i])
    if len(points) > 1:
        caps.append(points[-1])
    return left, right, caps
