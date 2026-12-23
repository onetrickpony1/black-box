"""When you were at the computer, from the presence watcher's log (keyboard and mouse input, not idle time)."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import Event, day_bounds

NAME = "presence"
STATES = ("active", "away", "stop", "here")
MIN_SECONDS = 60  # shorter spans (a bump of the mouse) aren't worth a line


def _started(now: datetime) -> datetime | None:
    """When this computer was last turned on, or None when it can't tell."""
    try:
        return now - timedelta(seconds=time.clock_gettime(time.CLOCK_BOOTTIME))  # the time asleep counts
    except (OSError, AttributeError):
        return None


def collect(day: date, home: Path, path: Path | None = None, now: datetime | None = None) -> list[Event]:
    from ..presence import HERE_SECONDS, log_path

    now = now or datetime.now()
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
    spans, since, seen, after = [], None, None, ""  # seen: the last time the log says you were still there
    for when, state in changes:
        if when >= end:
            after = state
            break
        if state == "here":
            seen = when
        elif state == "active":
            # "active" while already active means the watcher was restarted without writing "stop" (a crash, a
            # power cut): the earlier span ended after it was last seen going on, so it isn't stretched up to this one
            if since is not None:
                spans.append((since, seen))
            since = seen = when
        elif since is not None:  # away or stop
            spans.append((since, when))
            since = None
    if since is not None:
        # Still active at the end of the day. A line after it that isn't "active" says you were there until then. With
        # nothing after it you can be there now, so today it runs up to now, unless the computer was turned on again since
        # then and nobody has logged in yet, or it stopped saying "here". (A watcher from before that says it never does)
        on = _started(now)
        if after and after != "active":
            seen = end
        elif not after and start <= now < end and (on is None or on <= since) \
                and (seen == since or (now - seen).total_seconds() < 2 * HERE_SECONDS):
            seen = now
        spans.append((since, seen))
    out = []
    for a, b in spans:
        a, b = max(a, start), min(b, end)
        if (b - a).total_seconds() >= MIN_SECONDS:
            out.append(Event(a, NAME, "active", f"at the computer {a:%H:%M}-{b:%H:%M}",
                             {"until": b.isoformat(timespec="seconds"), "minutes": round((b - a).total_seconds() / 60)}))
    return out
