"""Draw the app icon (blue tile with three rising bars) as a 1024px PNG, no dependencies."""

import math
import struct
import sys
import zlib

SIZE = 1024


def rounded_rect_sdf(px, py, cx, cy, hw, hh, r):
    qx = abs(px - cx) - hw + r
    qy = abs(py - cy) - hh + r
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


def coverage(d):
    return max(0.0, min(1.0, 0.5 - d))


def lerp(a, b, t):
    return a + (b - a) * t


TOP, BOTTOM = (0x45, 0x93, 0xEC), (0x1C, 0x5C, 0xAB)
TILE = (512, 512, 412, 412, 92)  # cx, cy, half-w, half-h, radius (macOS icon grid: 824px tile)
# three bars, bottom-aligned, increasing height
BASE = 682
BARS = [(352, 120), (512, 230), (672, 340)]  # (center x, height)
BAR_HW, BAR_R = 58, 26


def pixel(x, y):
    px, py = x + 0.5, y + 0.5
    # soft drop shadow under the tile
    ds = rounded_rect_sdf(px, py - 12, *TILE)
    shadow = max(0.0, min(1.0, -ds / 28 + 0.5)) * 0.28
    a_tile = coverage(rounded_rect_sdf(px, py, *TILE))
    t = (py - 100) / 824
    col = [lerp(TOP[i], BOTTOM[i], max(0, min(1, t))) for i in range(3)]
    a_bar = 0.0
    for cx, h in BARS:
        cy = BASE - h / 2
        a_bar = max(a_bar, coverage(rounded_rect_sdf(px, py, cx, cy, BAR_HW, h / 2, BAR_R)))
    col = [lerp(c, 255, a_bar) for c in col]
    alpha = a_tile + shadow * (1 - a_tile)
    if alpha <= 0:
        return (0, 0, 0, 0)
    # composite tile over black shadow
    r, g, b = (c * a_tile / alpha for c in col)
    return (int(r), int(g), int(b), int(alpha * 255))


def write_png(path):
    raw = bytearray()
    for y in range(SIZE):
        raw.append(0)
        for x in range(SIZE):
            raw.extend(pixel(x, y))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


if __name__ == "__main__":
    write_png(sys.argv[1])
