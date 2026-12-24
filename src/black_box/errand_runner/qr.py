"""A QR code on the errand's screen, cut out for the owner to scan with an app of theirs.

A login may show one that only their app can read. It is found in a lossless picture of the screen from a spot in it, known by
the three big squares in its corners, and drawn again large and plain: black on white, whole pixels for each of its small
squares, with the empty edge a camera needs. What it says is never read.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

QUIET = 4  # small squares of white around it: what the standard asks
SIDE = 1000  # pixels the picture is at least, on each side
LEAST, SMALLEST = 21, 60  # small squares, and pixels, on a side of the smallest one looked for
WIDEST = 97  # small squares: more don't fit a screen in a size that can be read
LEVELS = (128, 190, 70)  # what counts as dark, tried in turn: most codes are black on white
MOST = 200  # corners, and squares of them, that are looked at for each: a photo mustn't keep it busy
_RUNS = re.compile(rb"\x00+|\xff+")
_RING = [(r, c) for r in range(8) for c in range(8)]  # a corner square and the empty line beside it


@dataclass
class Code:
    box: tuple[int, int, int, int]  # on the screen: left, top, right, bottom
    size: int  # small squares on a side
    rows: tuple[str, ...]  # "1" for each dark one: tells one code from another

    @property
    def middle(self) -> tuple[int, int]:
        return (self.box[0] + self.box[2]) // 2, (self.box[1] + self.box[3]) // 2

    def picture(self):
        """The code by itself, as an image."""
        from PIL import Image

        whole = self.size + 2 * QUIET
        small = Image.new("L", (whole, whole), 255)
        for y, row in enumerate(self.rows):
            for x, dark in enumerate(row):
                if dark == "1":
                    small.putpixel((x + QUIET, y + QUIET), 0)
        each = -(-SIDE // whole)
        return small.resize((whole * each, whole * each), Image.Resampling.NEAREST)


def _corner(r: int, c: int) -> bool:
    """Whether a small square of a corner is dark: a ring, a gap and a block."""
    return max(r, c) < 7 and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))


def _sampled(ink, left: float, top: float, across: float, down: float) -> Code | None:
    """The code whose upper left and other two corner squares have their middles there, or None. across and down: how far apart
    those are."""
    pixels, best = ink.load(), (0.0, 0)

    def reader(n: int):
        w, h = across / (n - 7), down / (n - 7)
        x0, y0 = left - 3.5 * w, top - 3.5 * h
        return lambda r, c: pixels[min(ink.width - 1, max(0, int(x0 + (c + 0.5) * w))), min(ink.height - 1, max(0, int(y0 + (r + 0.5) * h)))] > 0

    for n in range(LEAST, WIDEST + 1, 4):
        if min(across, down) / (n - 7) < 2:
            break
        dark = reader(n)
        hits = sum(dark(r, c) == _corner(r, c) for r, c in _RING) + sum(dark(r, n - 1 - c) == _corner(r, c) for r, c in _RING) \
            + sum(dark(n - 1 - r, c) == _corner(r, c) for r, c in _RING)
        # and the dotted lines between the corners, which only fit the right number of small squares
        line = [dark(6, i) == (i % 2 == 0) for i in range(8, n - 8)] + [dark(i, 6) == (i % 2 == 0) for i in range(8, n - 8)]
        best = max(best, (min(hits / 192, sum(line) / len(line)), n))
    if best[0] < 0.92:
        return None
    n = best[1]
    w, h, dark = across / (n - 7), down / (n - 7), reader(n)
    box = tuple(round(v) for v in (left - 3.5 * w, top - 3.5 * h, left + (n - 3.5) * w, top + (n - 3.5) * h))
    if min(box) < 0 or box[2] > ink.width or box[3] > ink.height or min(box[2] - box[0], box[3] - box[1]) < SMALLEST:
        return None
    return Code(box, n, tuple("".join("1" if dark(r, c) else "0" for c in range(n)) for r in range(n)))


def _fits(gap: int, core: int, other: int) -> bool:
    """Whether a light run beside a dark one of three small squares, and what comes after it, can be those of a corner."""
    return 0.4 * core <= 3 * gap <= 1.9 * core and 3 * other >= 0.5 * core


def _upright(pixels, height: int, x: int, y: int, core: int) -> float | None:
    """The middle, from top to bottom, of the block of a corner that has (x, y) in it, or None when it isn't one that way too."""
    def run(at: int, step: int, dark: bool, most: int) -> int:
        n = 0
        while n < most and 0 <= at + n * step < height and (pixels[x, at + n * step] > 0) == dark:
            n += 1
        return n
    up, down = run(y, -1, True, core + 2), run(y + 1, 1, True, core + 2)
    tall = up + down
    if abs(tall - core) > max(2, 0.25 * core):
        return None
    top, bottom = y - up, y + down + 1
    over, under = run(top, -1, False, core), run(bottom, 1, False, core)
    if not _fits(over, core, run(top - over, -1, True, core)) or not _fits(under, core, run(bottom + under, 1, True, core)):
        return None
    return (top + 1 + bottom) / 2


def _corners(ink) -> list[tuple[float, float, float]]:
    """The middle of each block that has a light ring and then something dark around it, as the corners of a code do, and how
    wide it is. What is dark may go on: on a dark page the code's edge can run into it."""
    pixels, raw, width, found, seen = ink.load(), ink.tobytes(), ink.width, [], set()
    for y in range(0, ink.height, 2):
        runs = [m.span() for m in _RUNS.finditer(raw, y * width, (y + 1) * width)]
        for i in range(2, len(runs) - 2):
            a, b = runs[i]
            core = b - a
            if core < 5 or raw[a] == 0 or not _fits(runs[i - 1][1] - runs[i - 1][0], core, runs[i - 2][1] - runs[i - 2][0]) or \
                    not _fits(runs[i + 1][1] - runs[i + 1][0], core, runs[i + 2][1] - runs[i + 2][0]):
                continue
            x = (a + b) / 2 - y * width
            if (int(x), y - 2) in seen:  # the next line of one that was found
                seen.add((int(x), y))
                continue
            middle = _upright(pixels, ink.height, int(x), y, core)
            if middle is not None:
                found.append((x, middle, core))
                seen.add((int(x), y))
    return sorted(found, key=lambda c: -c[2])[:MOST]  # a photo can have any number of them


def _codes(ink) -> Iterator[Code]:
    """The codes in dark and light: each three corners that stand in a square, as far as there is a code between them."""
    corners, tries = _corners(ink), 0
    for x, y, core in corners:
        near = 0.5 * core
        for x2, y2, core2 in corners:
            across = x2 - x
            if across < 14 / 3 * core * 0.8 or abs(y2 - y) > near or abs(core2 - core) > max(2, 0.25 * core):
                continue
            for x3, y3, core3 in corners:
                if abs(x3 - x) > near or abs(y3 - y - across) > max(near, 0.03 * across) or abs(core3 - core) > max(2, 0.25 * core):
                    continue
                tries += 1
                if tries > MOST:
                    return
                if code := _sampled(ink, (x + x3) / 2, (y + y2) / 2, across, y3 - y):
                    yield code


def _on(image) -> Iterator[Code]:
    """The codes on a picture of the screen, dark on light or the other way round, whatever is around them."""
    grey = image.convert("L")
    low, high = grey.getextrema()
    for middle in LEVELS:
        if low < middle <= high:
            for dark in (True, False):
                yield from _codes(grey.point([255 if (v < middle) == dark else 0 for v in range(256)]))


def find(image, x: int, y: int) -> Code | None:
    """The QR code at a spot of the screen, or None when there is none that can be read there."""
    for code in _on(image):
        edge = QUIET * (code.box[2] - code.box[0]) / code.size
        if code.box[0] - edge <= x < code.box[2] + edge and code.box[1] - edge <= y < code.box[3] + edge:
            return code
    return None


def shows(image) -> bool:
    """Whether there is a QR code anywhere on a picture of the screen."""
    return anywhere(image) is not None


def anywhere(image, rows: tuple[str, ...] = ()) -> Code | None:
    """A QR code on a picture of the screen, the one with these rows when they are given, or None."""
    return next((code for code in _on(image) if not rows or code.rows == rows), None)
