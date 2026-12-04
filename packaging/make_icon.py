r"""Writes gm_advisor.ico (no imaging library needed): three bars in the panel's blue, red and
yellow on a dark rounded tile. Run once: py packaging\make_icon.py"""
import struct
from pathlib import Path

BG, EDGE = (0x16, 0x1b, 0x24), (0x2a, 0x32, 0x42)
BARS = [((0x4d, 0x8d, 0xff), 0.55), ((0xff, 0x5c, 0x5c), 0.80), ((0xf4, 0xc4, 0x30), 0.40)]


def pixel(x, y, n):
    """RGBA at (x, y), y from the top, in an n x n icon."""
    r, m = n * 0.18, 0.5
    cx, cy = min(max(x + m, r), n - r), min(max(y + m, r), n - r)
    d = ((x + m - cx) ** 2 + (y + m - cy) ** 2) ** 0.5
    if d > r:
        return (0, 0, 0, 0)
    a = 255 if d < r - 1 else int(255 * (r - d))
    c = EDGE if d > r - max(1, n / 32) else BG
    pad, gap = n * 0.2, n * 0.06
    w = (n - 2 * pad - 2 * gap) / 3
    for i, (col, h) in enumerate(BARS):
        x0 = pad + i * (w + gap)
        if x0 <= x < x0 + w and n - pad - h * (n - 2 * pad) <= y < n - pad:
            c = col
    return (*c, a)


def image(n):
    rows = b"".join(bytes(v for x in range(n) for v in (lambda p: (p[2], p[1], p[0], p[3]))(pixel(x, y, n)))
                    for y in reversed(range(n)))
    mask = b"\0" * (((n + 31) // 32) * 4 * n)
    return struct.pack("<IiiHHIIiiII", 40, n, 2 * n, 1, 32, 0, len(rows) + len(mask), 0, 0, 0, 0) + rows + mask


sizes = [16, 24, 32, 48, 64, 128, 256]
imgs = [image(n) for n in sizes]
out = struct.pack("<HHH", 0, 1, len(sizes))
off = 6 + 16 * len(sizes)
for n, im in zip(sizes, imgs):
    out += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(im), off)
    off += len(im)
Path(__file__).with_name("gm_advisor.ico").write_bytes(out + b"".join(imgs))
