#!/usr/bin/env python3
"""Writes icon.h: the icons of the scene mode in GLOBAL (docs/pedal-scene-menu.md).

153 x 124 pixels each, as the firmware's: thin white lines (1.6 px) with soft
edges, on the background of its icons, in its format (RGB 565 in runs of a
count, 1-255, and a pixel). work/preview/screens.py draws the same shapes.

    python3 arm/scenes/make_icon.py
"""
import math
import os

W, H = 153, 124
BG, WHITE = 0x1062, 0xFFFF      # as the other icons of GLOBAL
HALF = 0.8                      # half the width of a line, pixels
SUB = 4                         # samples per pixel, each way


def seg(ax, ay, bx, by):
    def d(x, y):
        dx, dy = bx - ax, by - ay
        t = max(0, min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
        return math.hypot(x - ax - t * dx, y - ay - t * dy)
    return d


def poly(*pts):
    sides = [seg(*pts[i], *pts[(i + 1) % len(pts)]) for i in range(len(pts))]
    return lambda x, y: min(s(x, y) for s in sides)


def arc(cx, cy, r, a0, a1):
    def d(x, y):
        a = math.degrees(math.atan2(y - cy, x - cx))
        if a0 <= a <= a1:
            return abs(math.hypot(x - cx, y - cy) - r)
        return min(math.hypot(x - cx - r * math.cos(math.radians(b)),
                              y - cy - r * math.sin(math.radians(b)))
                   for b in (a0, a1))
    return d


def rounded(x0, y0, x1, y1, r):
    """Its outline, and whether a point is inside it."""
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2

    def d(x, y):
        qx, qy = abs(x - cx) - (hx - r), abs(y - cy) - (hy - r)
        return abs(math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r)
    return d, lambda x, y: x0 < x < x1 and y0 < y < y1


def scenes():
    """Three scenes, one behind the other, and play on the front one."""
    back, _ = rounded(66, 16, 116, 54, 5)
    mid, in_mid = rounded(53, 25, 103, 63, 5)
    front, in_front = rounded(40, 34, 90, 72, 5)
    play = poly((58, 44), (58, 62), (74, 53))

    def d(x, y):
        out = [front(x, y), play(x, y)]
        if not in_front(x, y):
            out.append(mid(x, y))
            if not in_mid(x, y):
                out.append(back(x, y))
        return min(out)
    return d


def speaker(x, y):
    return poly((44, 46), (54, 46), (68, 33), (68, 75), (54, 62), (44, 62))(x, y)


def monitor(on):
    """A speaker: with waves if the chain is heard, with an X if not."""
    if on:
        parts = [speaker] + [arc(70, 54, r, -42, 42) for r in (13, 22, 31)]
    else:
        parts = [speaker, seg(82, 45, 100, 63), seg(82, 63, 100, 45)]
    return lambda x, y: min(p(x, y) for p in parts)


def coverage(shape):
    """Rows of 0-1: how much of each pixel the lines cover."""
    out = []
    for j in range(H):
        row = []
        for i in range(W):
            n = sum(shape(i + (a + 0.5) / SUB, j + (b + 0.5) / SUB) <= HALF
                    for a in range(SUB) for b in range(SUB))
            row.append(n / SUB / SUB)
        out.append(row)
    return out


def mix(c0, c1, k):
    """RGB 565 between two colours, field by field."""
    out = 0
    for shift, bits in ((11, 5), (5, 6), (0, 5)):
        m = (1 << bits) - 1
        a, b = c0 >> shift & m, c1 >> shift & m
        out |= round(a + (b - a) * k) << shift
    return out


def runs(img):
    out, flat = bytearray(), [p for row in img for p in row]
    i = 0
    while i < len(flat):
        n = 1
        while i + n < len(flat) and flat[i + n] == flat[i] and n < 255:
            n += 1
        out += bytes((n, flat[i] & 255, flat[i] >> 8))
        i += n
    return bytes(out)


# In icon.h: "Scenes" and the two states of "Monitor" (docs/direct-monitor.md).
ICONS = (("icon_scenes", scenes()), ("icon_monitor_on", monitor(True)),
         ("icon_monitor_off", monitor(False)))


LEVELS = 15     # of the coverage, as the pedal mixes it (ui.c, unpack)


def mix_level(c0, c1, a):
    """mix() as ui.c does it, a of LEVELS: whole numbers, c1 above c0."""
    out = 0
    for shift, bits in ((11, 5), (5, 6), (0, 5)):
        m = (1 << bits) - 1
        lo, hi = c0 >> shift & m, c1 >> shift & m
        out |= lo + ((hi - lo) * a * 2 + LEVELS) // (2 * LEVELS) << shift
    return out


def packed(levels):
    """Runs of a level, a byte each: the level and the length - 1 in its
    nibbles; a length of 16 or more, nibble 15 and a byte with length - 16.
    About half the size of the runs of the firmware, which the pedal makes
    from them when it starts (scenes.bin has 128 KB)."""
    out, i = bytearray(), 0
    while i < len(levels):
        n = 1
        while (i + n < len(levels) and levels[i + n] == levels[i] and
               n < 16 + 255):
            n += 1
        out += bytes((levels[i] << 4 | (n - 1),)) if n < 16 else \
            bytes((levels[i] << 4 | 15, n - 16))
        i += n
    return bytes(out)


def unpacked_size(data):
    """Bytes of the runs that ui.c makes: 3 for each 255 pixels or less of
    each run here."""
    n = i = 0
    while i < len(data):
        length = (data[i] & 15) + 1
        if length == 16:
            i += 1
            length += data[i]
        i += 1
        n += 3 * -(-length // 255)
    return n


def main():
    text = ("/* Made by make_icon.py: icons of GLOBAL, %d x %d: coverage in runs,\n"
            " * which ui.c makes RGB 565 in runs of a count and a pixel (the\n"
            " * firmware's own format), of ICON_RUNS bytes at most. */\n"
            "#define ICON_W %d\n#define ICON_H %d\n" % (W, H, W, H))
    most = 0
    for name, shape in ICONS:
        levels = [round(k * LEVELS) for row in coverage(shape) for k in row]
        data = packed(levels)
        most = max(most, unpacked_size(data))
        lines = [", ".join("0x%02x" % b for b in data[i:i + 12])
                 for i in range(0, len(data), 12)]
        text += "static const uint8_t %s[%d] = {\n    %s\n};\n" % (
            name, len(data), ",\n    ".join(lines))
        print(name, len(data), "bytes")
    text += "#define ICON_RUNS %d\n" % most
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.h")
    with open(path, "w") as f:
        f.write(text)


if __name__ == "__main__":
    main()
