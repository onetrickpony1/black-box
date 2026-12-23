"""When you were at the computer, from the presence watcher's log (keyboard and mouse input, not idle time)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from . import Event, day_bounds

NAME = "presence"
STATES = ("active", "away", "stop")
MIN_SECONDS = 60  # shorter spans (a bump of the mouse) aren't worth a line


def collect(day: date, home: Path, path: Path | None = None) -> list[Event]:
    from ..presence import log_path

    path = path or log_path()
    if not path.exists():
        return []
    start, end = day_bounds(day)
    changes = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
            when, state = datetime.fromisoformat(row["time"]), row["state"]
        except (ValueError, KeyError, TypeError):
            continue
        if state in STATES and when.tzinfo is None:  # a hand edit or a garbled line is skipped, not fatal
            changes.append((when, state))
    changes.sort()
    spans, since = [], None
    for when, state in changes:
        if when >= end:
            break
        if state == "active":
            # "active" while already active means the watcher was restarted without writing "stop" (a crash, a
            # power cut): when the earlier span ended is unknown, so it isn't stretched up to this one
            since = when
        elif since is not None:  # away or stop
            spans.append((since, when))
            since = None
    if since is not None:
        # still active at the end of the record: up to now, or to the end of the day
        spans.append((since, min(end, datetime.now())))
    out = []
    for a, b in spans:
        a, b = max(a, start), min(b, end)
        if (b - a).total_seconds() >= MIN_SECONDS:
            out.append(Event(a, NAME, "active", f"at the computer {a:%H:%M}-{b:%H:%M}",
                             {"until": b.isoformat(timespec="seconds"), "minutes": round((b - a).total_seconds() / 60)}))
    return out
