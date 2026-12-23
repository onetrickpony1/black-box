"""The hours sheet to sign, as a PDF: a table of days, the totals, and room for two signatures.

Written by hand, as it needs little: text in Helvetica, which every reader has, and lines. That font has the letters of
Western Europe only, so others lose their mark (ħ becomes h).
"""

from __future__ import annotations

import unicodedata
from datetime import date

from .schedule import runs_on

WIDE, HIGH, EDGE = 595, 842, 50  # A4 in points
SIZE, STEP = 9.5, 13
# Helvetica's widths, in thousandths, from the space to the tilde
WIDTHS = [int(w) for w in """278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556
556 556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 611 722 667
944 667 667 611 278 278 278 469 556 333 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 278 556
500 722 500 500 500 334 260 334 584""".split()]
OWN = str.maketrans({"ħ": "h", "Ħ": "H", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ı": "i", "−": "-", " ": " "})


def _plain(text: object) -> str:
    """The text in the letters the font has."""
    out = ""
    for ch in unicodedata.normalize("NFC", str(text)).translate(OWN):
        try:
            ch.encode("cp1252")
            out += ch
        except UnicodeEncodeError:
            out += unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode() or "?"
    return "".join(ch if ch.isprintable() else " " for ch in out)


def width(text: str, size: float = SIZE) -> float:
    total = 0
    for ch in text:
        base = unicodedata.normalize("NFKD", ch)[0]
        total += WIDTHS[ord(base) - 32] if 32 <= ord(base) < 127 else 600
    return total * size / 1000


def wrap(text: str, room: float) -> list[str]:
    lines = [""]
    for word in _plain(text).split():
        while width(word) > room:  # one endless word
            cut = next(n for n in range(len(word), 0, -1) if width(word[:n]) <= room)
            lines += [word[:cut]] if lines[-1] else []
            lines[-1] = word[:cut]
            lines.append("")
            word = word[cut:]
        tried = f"{lines[-1]} {word}".strip()
        if width(tried) <= room:
            lines[-1] = tried
        else:
            lines.append(word)
    return lines


class _Pages:
    def __init__(self) -> None:
        self.pages: list[list[str]] = []
        self.new()

    def new(self) -> None:
        self.pages.append([])
        self.y = HIGH - EDGE - 10

    def text(self, x: float, text: str, size: float = SIZE, bold: bool = False, right: bool = False) -> None:
        text = _plain(text)
        x -= width(text, size) * (1.07 if bold else 1) if right else 0  # bold is a little wider
        raw = text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        self.pages[-1].append(f"BT /{'B' if bold else 'R'} {size} Tf {x:.1f} {self.y:.1f} Td ({raw.decode('latin-1')}) Tj ET")

    def line(self, x1: float, x2: float, weight: float = 0.5) -> None:
        self.pages[-1].append(f"{weight} w {x1:.1f} {self.y:.1f} m {x2:.1f} {self.y:.1f} l S")

    def room(self, height: float) -> bool:
        return self.y - height > EDGE

    def pdf(self) -> bytes:
        count = len(self.pages)
        objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
                   f"<< /Type /Pages /Count {count} /Kids [{' '.join(f'{5 + 2 * n} 0 R' for n in range(count))}] >>".encode()]
        objects += [f"<< /Type /Font /Subtype /Type1 /BaseFont /{f} /Encoding /WinAnsiEncoding >>".encode()
                    for f in ("Helvetica", "Helvetica-Bold")]
        for n, page in enumerate(self.pages, 1):
            foot = f"BT /R 8 Tf {WIDE - EDGE - 45} 28 Td (Page {n} of {count}) Tj ET"
            body = "\n".join([*page, foot]).encode("latin-1")
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDE} {HIGH}] /Resources << /Font << /R 3 0 R /B 4 0 R "
                           f">> >> /Contents {4 + 2 * n} 0 R >>".encode())
            objects.append(b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream")
        out, places = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", []
        for n, body in enumerate(objects, 1):
            places.append(len(out))
            out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
        start = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
        out += b"".join(b"%010d 00000 n \n" % p for p in places)
        return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)


def _date(day: date) -> str:
    return f"{day:%a} {day.day} {day:%b %Y}"


def _n(hours: float) -> str:
    return f"{round(hours, 2):g}"


def hours(job: dict, rows: list[tuple[date, dict]], first: date, last: date, assignment: tuple[float, float],
          so_far: float, holidays: dict[str, str]) -> bytes:
    """assignment: hours on it, and hours for which that wasn't said. so_far: all hours up to the period's end."""
    split = bool(job["share"] or job["assignment"])
    p, right = _Pages(), WIDE - EDGE
    hour_at, what_at = EDGE + 125, EDGE + 140
    room = (right - 85 if split else right) - what_at

    for line in wrap(f"Hours: {job['name']}", (right - EDGE) * SIZE / 16 / 1.07):  # as wide in the title's letters
        p.text(EDGE, line, 16, True)
        p.y -= 20
    p.text(EDGE, f"{_date(first)} to {_date(last)}")
    for label, value in (("Supervisor", job["supervisor"]), ("Assignment", job["assignment"])):
        for n, line in enumerate(wrap(f"{label}: {value}", right - EDGE) if value else []):
            p.y -= STEP
            p.text(EDGE, line)

    def heading() -> None:
        p.y -= 24
        p.text(EDGE, "Date", bold=True)
        p.text(hour_at, "Hours", bold=True, right=True)
        p.text(what_at, "What was done", bold=True)
        if split:
            p.text(right, "On assignment", bold=True, right=True)
        p.y -= 5
        p.line(EDGE, right, 1)
        p.y -= STEP

    heading()
    for day, e in rows:
        lines = wrap(e["what"], room)
        if not p.room(min(len(lines), 40) * STEP):
            p.new()
            heading()
        p.text(EDGE, _date(day))
        p.text(hour_at, _n(e["hours"]), right=True)
        if split and e["hours"]:
            p.text(right, "" if e["assignment"] is None else _n(e["assignment"]), right=True)
        for n, line in enumerate(lines):
            if n and not p.room(STEP):
                p.new()
                heading()
            p.text(what_at, line)
            p.y -= STEP
        p.y += STEP - 5
        p.line(EDGE, right, 0.25)
        p.y -= STEP
    total = sum(e["hours"] for _, e in rows)
    free = [f"{_date(date.fromisoformat(d))}" + (f" ({name})" if name else "") for d, name in sorted(holidays.items())
            if first.isoformat() <= d <= last.isoformat() and runs_on(job["days"], date.fromisoformat(d))]
    notes = [f"Total up to {_date(last)}: {_n(so_far)} of {_n(job['total'])} hours."]
    if split and total:
        on, unsaid = assignment
        notes.append(f"On the assignment: {_n(on)} hours ({100 * on / total:.0f}%)."
                     + (f" Not noted for {_n(unsaid)} hours." if unsaid else ""))
    if free:
        notes.append(f"Public holidays, not counted: {', '.join(free)}.")
    notes = [line for note in notes for line in wrap(note, right - EDGE)]
    if not p.room(len(notes) * STEP + 130):  # the totals and the signatures stay together
        p.new()
    p.text(EDGE, "Total", bold=True)
    p.text(hour_at, _n(total), bold=True, right=True)
    if split and not assignment[1]:  # else it isn't all of it: the line below says so
        p.text(right, _n(assignment[0]), bold=True, right=True)
    p.y -= 10
    for line in notes:
        p.y -= STEP
        p.text(EDGE, line)
    p.y -= 34
    half = (right - EDGE) / 2
    for n, who in enumerate(("Worked by", "Supervisor")):
        p.text(EDGE + n * half, who, bold=True)
    for label in ("Name", "Signature", "Date"):
        p.y -= 26
        for n in (0, 1):
            x = EDGE + n * half
            p.text(x, label)
            if label == "Name" and n and job["supervisor"]:
                p.text(x + 55, job["supervisor"])
            p.y -= 2
            p.line(x + 52, x + half - 15)
            p.y += 2
    return p.pdf()
