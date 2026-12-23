"""The owner's wishes about black-box itself, and telling them once that one came true.

`pass_on` writes each as a point under its day in ``notes/wishes-for-black-box.md``. Whoever builds black-box ticks it when the
change is live, with what to tell the owner after "=>":

    ## 2026-12-20

    - the brief is too long about parcels
    - [x] less about parcels in the brief => for the brief to say less about parcels. It does now.

The next morning brief says it as "You asked on 20 Dec for the brief to say less about parcels. It does now.": what follows
"for", "about", "if", "to", "why" or "whether" reads on from the day, anything else comes after the wish itself. One a brief,
the oldest first, each once (mentions.py). `black-box wishes` lists them and ticks one.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta

from . import mentions
from .store import FilingError, Store, slug

TITLE = "wishes for black-box"
OLDEST = timedelta(days=300)  # asked longer ago than this it is no answer any more
DAY = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")
WISH = re.compile(r"^\s*[-*]\s+(?:\[([ xX])\]\s*)?(.+?)\s*$")
TELL = re.compile(r"\s*(?:=>|→)\s*")
READS_ON = re.compile(r"(?i)(?:for|about|if|to|why|whether)\b")
LONG = 120  # characters of a wish that are said back


def path(store: Store):
    return store.root / "notes" / f"{slug(TITLE)}.md"


def listed(store: Store) -> list[dict]:
    """All of them, oldest first: the line it is on, the day, the wish, whether it is done, and what to tell."""
    try:
        lines = path(store).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out, day = [], None
    for n, line in enumerate(lines):
        if m := DAY.match(line):
            try:
                day = date.fromisoformat(m[1])
            except ValueError:
                day = None
        elif day and (m := WISH.match(line)):
            wish, *tell = TELL.split(m[2], maxsplit=1)
            out.append({"line": n, "day": day, "wish": wish.strip(), "done": (m[1] or " ") in "xX", "tell": (tell or [""])[0].strip()})
    return out


def _key(w: dict) -> str:
    return "wish:" + hashlib.sha256(f"{w['day']}|{w['wish'].casefold()}".encode()).hexdigest()[:12]


def said(w: dict, today: date) -> str:
    """"You asked on 20 Dec for the brief to say less about parcels. It does now." """
    on = f"You asked on {w['day'].day} {w['day']:%b}" + (f" {w['day'].year}" if (today - w["day"]).days > 180 else "")
    tell = w["tell"] and w["tell"].rstrip() + ("" if w["tell"].rstrip()[-1] in ".!?" else ".")
    if READS_ON.match(tell):
        return f"{on} {tell[:1].lower()}{tell[1:]}"
    wish = w["wish"].rstrip(".")
    wish = wish if len(wish) <= LONG else wish[:LONG].rsplit(" ", 1)[0] + "…"
    return f"{on}: \"{wish}\". {tell[:1].upper() + tell[1:] or 'That is done now.'}"


def news(store: Store, state: dict, today: date) -> tuple[str, dict]:
    """For the brief: the line about the oldest wish that came true and wasn't told, and what to note once it went out."""
    for w in listed(store):
        if w["done"] and _key(w) not in state["said"] and today - w["day"] <= OLDEST:
            return said(w, today), {_key(w): {}}
    return "", {}


def tick(store: Store, number: int, tell: str = "") -> str:
    """Ticks the wish with that number (as `black-box wishes` counts them) and keeps what to tell. Returns how it will be said."""
    with store.locked():
        all_ = listed(store)
        if not 1 <= number <= len(all_):
            raise FilingError(f"there is no wish {number}: `black-box wishes` lists them")
        w = all_[number - 1]
        w["tell"] = " ".join(tell.split()) or w["tell"]
        lines = path(store).read_text(encoding="utf-8").splitlines()
        lines[w["line"]] = f"- [x] {w['wish']}" + (f" => {w['tell']}" if w["tell"] else "")
        path(store).write_text("\n".join(lines) + "\n", encoding="utf-8")
        store.commit(f"A wish came true: {w['wish'][:60]}")
    return said(w, datetime.now().date())


def show(store: Store) -> str:
    told = mentions.read(store)["said"]
    return "\n".join(f"{n}. {'done' if w['done'] else 'open'}{', told' if _key(w) in told else ''}  {w['day']}  {w['wish']}"
                     + (f" => {w['tell']}" if w["tell"] else "") for n, w in enumerate(listed(store), 1)) or "No wishes."
