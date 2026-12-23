"""Commands typed in fish that day (fish keeps a time for each). Bash keeps no times, so it is left out."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from . import Event, day_bounds

NAME = "shell"


def collect(day: date, home: Path) -> list[Event]:
    path = home / ".local" / "share" / "fish" / "fish_history"
    if not path.is_file():
        return []
    start, end = day_bounds(day)
    events = []
    cmd = None
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("- cmd: "):
                cmd = line[7:].rstrip("\n").replace("\\n", "\n")
            elif line.startswith("  when: ") and cmd is not None:
                try:
                    at = datetime.fromtimestamp(int(line[8:].strip()))
                except ValueError:
                    continue
                if start <= at < end:
                    events.append(Event(at, NAME, "command", cmd[:500]))
                cmd = None
    return events
