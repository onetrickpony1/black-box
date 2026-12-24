"""A QR code on the errand's screen, cut out for the owner to scan with an app of theirs.

A login may show one that only their app can read. It is found in a lossless picture of the screen from a spot in it, known by
the three big squares in its corners, and drawn again large and plain: black on white, whole pixels for each of its small
squares, with the empty edge a camera needs. What it says is never read.
"""

from __future__ import annotations

from dataclasses import dataclass

QUIET = 4  # small squares of white around it: what the standard asks
SIDE = 1000  # pixels the picture is at least, on each side
LEAST, SMALLEST = 21, 60  # small squares, and pixels, on a side of the smallest one looked for
WIDEST = 97  # small squares: more don't fit a screen in a size that can be read
MARGIN = 6  # pixels around it that have to be empty at first; the smallest edge that is taken for its end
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


def _read(ink, box: tuple[int, int, int, int]) -> Code | None:
    """The code that fills this box exactly, or None."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if min(w, h) < SMALLEST or abs(w - h) > max(3, 0.03 * max(w, h)):
        return None
    pixels, best = ink.load(), (0.0, 0)
    for n in range(LEAST, WIDEST + 1, 4):
        if min(w, h) / n < 2:
            break

        def dark(r, c, n=n):
            return pixels[x0 + int((c + 0.5) * w / n), y0 + int((r + 0.5) * h / n)] > 0
        hits = sum(dark(r, c) == _corner(r, c) for r, c in _RING) + sum(dark(r, n - 1 - c) == _corner(r, c) for r, c in _RING) \
            + sum(dark(n - 1 - r, c) == _corner(r, c) for r, c in _RING)
        # and the dotted lines between the corners, which only fit the right number of small squares
        line = [dark(6, i) == (i % 2 == 0) for i in range(8, n - 8)] + [dark(i, 6) == (i % 2 == 0) for i in range(8, n - 8)]
        best = max(best, (min(hits / 192, sum(line) / len(line)), n))
    if best[0] < 0.92:
        return None
    n = best[1]
    return Code(box, n, tuple("".join("1" if pixels[x0 + int((c + 0.5) * w / n), y0 + int((r + 0.5) * h / n)] else "0"
                                      for c in range(n)) for r in range(n)))


def find(image, x: int, y: int) -> Code | None:
    """The QR code at a spot of the screen, or None when there is none that can be read there."""
    grey = image.convert("L")
    if not (0 <= x < grey.width and 0 <= y < grey.height):
        return None
    low, high = grey.crop((max(0, x - 40), max(0, y - 40), min(grey.width, x + 40), min(grey.height, y + 40))).getextrema()
    if high - low < 60:
        return None
    middle = (low + high) // 2
    plain = grey.point([255 if v <= middle else 0 for v in range(256)])
    return _grown(plain, x, y) or _grown(plain.point([255 - v for v in range(256)]), x, y)  # or a light one on a dark page


def _grown(ink, x: int, y: int) -> Code | None:
    """Grows a box from the spot until there is an empty edge on all sides, and further when that is no code yet."""
    box, edge = [x - 12, y - 12, x + 12, y + 12], MARGIN
    full = (0, 0, ink.width, ink.height)

    def inside():
        return tuple(max(a, b) if i < 2 else min(a, b) for i, (a, b) in enumerate(zip(box, full, strict=True)))

    while True:
        moved = True
        while moved:
            moved = False
            x0, y0, x1, y1 = box = list(inside())
            sides = ((x0 - edge, y0, x0, y1), (x0, y0 - edge, x1, y0), (x1, y0, x1 + edge, y1), (x0, y1, x1, y1 + edge))
            for i, strip in enumerate(sides):
                strip = (max(0, strip[0]), max(0, strip[1]), min(ink.width, strip[2]), min(ink.height, strip[3]))
                if strip[0] < strip[2] and strip[1] < strip[3] and ink.crop(strip).getbbox():
                    box[i] += -edge if i < 2 else edge
                    moved = True
        x0, y0, _, _ = inside()
        tight = ink.crop(inside()).getbbox()
        if tight:
            code = _read(ink, (x0 + tight[0], y0 + tight[1], x0 + tight[2], y0 + tight[3]))
            if code:
                return code
        if inside() == full:
            return None
        box = [box[0] - edge, box[1] - edge, box[2] + edge, box[3] + edge]


def shows(image) -> bool:
    """Whether there is a QR code anywhere on a picture of the screen."""
    return anywhere(image) is not None


def anywhere(image, rows: tuple[str, ...] = ()) -> Code | None:
    """A QR code on a picture of the screen, the one with these rows when they are given, or None."""
    grey = image.convert("L")
    for y in range(24, grey.height, 48):
        for x in range(24, grey.width, 48):
            low, high = grey.crop((x - 12, y - 12, x + 12, y + 12)).getextrema()
            if high - low >= 60 and (code := find(grey, x, y)) and (not rows or code.rows == rows):
                return code
    return None
