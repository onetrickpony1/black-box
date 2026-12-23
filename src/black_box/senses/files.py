"""Files you made or changed that day in your everyday folders."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

from . import Event, day_bounds

NAME = "files"
FOLDERS = ("Documents", "Downloads", "Desktop", "Pictures", "Videos", "Music")
MAX_DEPTH = 4
MAX_FILES = 20000  # per folder, so a huge tree can't make the diary slow


def collect(day: date, home: Path) -> list[Event]:
    start, end = day_bounds(day)
    lo, hi = start.timestamp(), end.timestamp()
    events = []
    for name in FOLDERS:
        base = home / name
        if not base.is_dir():
            continue
        seen = 0
        for dirpath, dirnames, filenames in os.walk(base):
            depth = Path(dirpath).relative_to(base).parts
            dirnames[:] = [d for d in dirnames if not d.startswith(".")] if len(depth) < MAX_DEPTH else []
            for f in filenames:
                seen += 1
                if seen > MAX_FILES:
                    break
                if f.startswith("."):
                    continue
                path = Path(dirpath) / f
                try:
                    st = path.stat()
                except OSError:
                    continue
                if lo <= st.st_mtime < hi:
                    rel = path.relative_to(home).as_posix()
                    events.append(Event(datetime.fromtimestamp(st.st_mtime), NAME, "changed", f"~/{rel}",
                                        {"size": st.st_size}))
            if seen > MAX_FILES:
                break
    return events
