"""The stretches of time the owner asked to forget: only from when to when, never what was in them.

The browser history, the shell history, Claude's transcripts, Gmail and so on still have what happened then, and
black-box reads them again (each night, or when a day's page is written again). Whatever falls in one of these
stretches is left out, so what was forgotten doesn't come back.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from .config import config_dir

FILE = "forgotten.json"
Stretch = tuple[datetime, datetime]


def path() -> Path:
    return config_dir() / FILE


def stretches() -> list[Stretch]:
    try:
        rows = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    # A file that can't be read raises: carrying on would quietly bring back what was forgotten
    return [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in rows]


def add(start: datetime, until: datetime) -> None:
    _write([*stretches(), (start, until)])


def take_back(start: datetime, until: datetime) -> None:
    """For a stretch that couldn't be forgotten after all."""
    _write([row for row in stretches() if row != (start, until)])


def _write(rows: list[Stretch]) -> None:
    file = path()
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump([[a.isoformat(), b.isoformat()] for a, b in rows], fh)
    os.replace(tmp, file)


def covers(when: datetime, among: list[Stretch] | None = None) -> bool:
    """Whether `when` (this computer's clock, or with a time zone) is in a forgotten stretch."""
    if when.tzinfo is not None:
        when = when.astimezone().replace(tzinfo=None)
    return any(a <= when <= b for a, b in (stretches() if among is None else among))
