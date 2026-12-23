"""The day's calendar events, for the journal."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from . import Event

NAME = "calendar"


def collect(day: date, home: Path) -> list[Event]:
    from .. import calendar
    from ..config import load_config

    cfg = load_config()
    if not cfg.calendar_ics and not cfg.calendar_connector:
        return []
    out = []
    for e in calendar.events(cfg, day, day):
        try:
            at = datetime.fromisoformat(e["start"]) if not e["all_day"] else datetime.combine(day, datetime.min.time())
        except ValueError:
            continue  # one odd event is skipped, not the whole calendar
        out.append(Event(at, NAME, "event", calendar.describe(e), {"where": e["where"]}))
    return out
