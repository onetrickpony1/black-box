"""Senses: each reads one source on this computer and returns what happened on a day.

A sense is a module with `NAME` and `collect(day, home) -> list[Event]`. It returns [] when its source isn't
there. A sense with `USES_DATA` reads the data folder and is given it as `root`; one with `SAVED = False`
keeps its own record there, so no copy is written under senses/. Every event's text goes through the redactor in
`run_all`, so a sense never has to remember to.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .. import forgotten
from ..config import write_whole
from ..redact import redact

log = logging.getLogger(__name__)


@dataclass
class Event:
    time: datetime
    source: str
    kind: str
    text: str
    data: dict = field(default_factory=dict)

    def to_json(self) -> str:
        d = asdict(self)
        d["time"] = self.time.isoformat(timespec="seconds")
        return json.dumps(d, ensure_ascii=False)


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1)


def modules():
    from . import browser, calendar, claude, files, git, machine, mail, photos, plex, presence, shell

    return [git, claude, shell, browser, files, calendar, plex, photos, presence, machine, mail]


def run_all(day: date, home: Path | None = None, root: Path | None = None) -> dict[str, list[Event]]:
    """Every sense for `day`, redacted. A sense that fails is logged and skipped, so one broken source never
    stops the diary. `root` is the data folder, for the senses that read it."""
    home = home or Path.home()
    left_out = forgotten.stretches()
    out: dict[str, list[Event]] = {}
    for mod in modules():
        try:
            events = mod.collect(day, home, root=root) if getattr(mod, "USES_DATA", False) else mod.collect(day, home)
            if left_out:  # an all-day event sits at midnight, but isn't something that happened then
                events = [e for e in events if (mod.NAME == "calendar" and e.time.time() == time.min)
                          or not forgotten.covers(e.time, left_out)]
            for e in events:
                e.text = redact(e.text)
                e.data = _redact_values(e.data)
        except Exception:
            log.exception("sense %s failed for %s", mod.NAME, day)
            continue
        out[mod.NAME] = sorted(events, key=lambda e: e.time)
    return out


def _redact_values(value):
    """Every string inside, redacted one by one. (Redacting the JSON text could cut through its quotes.)"""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _redact_values(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_values(v) for v in value]
    return value


def save(root: Path, day: date, found: dict[str, list[Event]]) -> list[Path]:
    """Write senses/NAME/DAY.jsonl, replacing that day's file (a day can be collected again). A sense that finds
    nothing now (Plex offline, history cleared) leaves an earlier, fuller file alone. Call it holding the store's
    lock: these files are committed with the rest."""
    from . import modules

    own_record = {mod.NAME for mod in modules() if getattr(mod, "SAVED", True) is False}
    written = []
    for name, events in found.items():
        if name in own_record:
            continue
        folder = root / "senses" / name
        path = folder / f"{day.isoformat()}.jsonl"
        if not events and path.exists() and path.stat().st_size:
            continue
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_whole(path, "".join(e.to_json() + "\n" for e in events))
        written.append(path)
    return written
