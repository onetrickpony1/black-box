"""What the computer did on its own: runs of your systemd user timers (backups, watchers, syncs), from the
journal. These are not things you did, and the diarist keeps them apart."""

from __future__ import annotations

import json
import subprocess
from datetime import date, datetime
from pathlib import Path

from . import Event, day_bounds

NAME = "machine"
SKIP_PREFIX = "black-box-"  # black-box's own units (the tick, the drive reading): their work shows up elsewhere
MAX_RUNS = 48  # a unit that ran more often than this (every minute, every 5) is summed up in one line
STARTING, FINISHED, FAILED = ("7d4958e842da4a758f6c1cdc7b36dcc5", "39f53479d3a045ac8e11786248231fbf",
                              "be02cf6855d2428ba40df7e9d022f03d")


def _run(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=60, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def timer_services() -> list[str]:
    try:
        timers = json.loads(_run(["systemctl", "--user", "list-timers", "--all", "--output=json"]) or "[]")
    except ValueError:
        return []
    return wanted(t.get("activates") for t in timers if isinstance(t, dict))


def wanted(units) -> list[str]:
    """The units worth a line in the journal: not black-box's own."""
    return sorted({u for u in units if isinstance(u, str) and u and not u.startswith(SKIP_PREFIX)})


def collect(day: date, home: Path, journal=None, units: list[str] | None = None) -> list[Event]:
    start, end = day_bounds(day)
    journal = journal or (lambda unit: _run(
        ["journalctl", "--user", "-u", unit, "-o", "json", "--no-pager",
         "--since", start.isoformat(sep=" "), "--until", end.isoformat(sep=" ")]))
    out = []
    for unit in units if units is not None else timer_services():
        out += squash(runs(unit, journal(unit)))
    return out


def squash(events: list[Event]) -> list[Event]:
    """Runs as they are, or for a unit that runs all the time, one line for the day plus its failures."""
    if len(events) <= MAX_RUNS:
        return events
    failed = [e for e in events if e.data["failed"]]
    name = events[0].data["unit"]
    text = (f"{name} ran {len(events)} times, {events[0].time:%H:%M} to {events[-1].time:%H:%M}"
            + (f", {len(failed)} failed" if failed else ", all fine"))
    summary = Event(events[0].time, NAME, "ran", text, {"unit": name, "until": events[-1].data["until"],
                                                         "runs": len(events), "failed": bool(failed)})
    return [summary] + failed[:10]


def runs(unit: str, text: str) -> list[Event]:
    """One event per run of `unit`: when it started and finished, whether it failed, and what it said."""
    name = unit.removesuffix(".service")
    out: list[Event] = []
    current: dict | None = None

    def close(until: datetime, failed: bool) -> None:
        nonlocal current
        if current is None:
            return
        said = [s for s in current["said"] if s][-3:]
        text = f"{name} ran" + (" and failed" if failed else "") + (": " + "; ".join(said) if said else "")
        out.append(Event(current["start"], NAME, "ran", text[:300],
                         {"unit": name, "until": until.isoformat(timespec="seconds"), "failed": failed}))
        current = None

    for line in text.splitlines():
        try:
            row = json.loads(line)
            when = datetime.fromtimestamp(int(row["__REALTIME_TIMESTAMP"]) / 1e6)
        except (ValueError, KeyError, TypeError):
            continue
        msg_id, message = row.get("MESSAGE_ID"), row.get("MESSAGE")
        if not isinstance(message, str):
            message = ""
        if msg_id == STARTING:
            close(when, False)
            current = {"start": when, "said": []}
        elif msg_id in (FINISHED, FAILED):
            if current is None:  # started before midnight
                current = {"start": when, "said": []}
            close(when, msg_id == FAILED or row.get("JOB_RESULT") not in (None, "done"))
        elif current is not None and row.get("SYSLOG_IDENTIFIER") != "systemd":
            current["said"].append(message.strip()[:120])
    if current is not None:  # still running at the end of the record
        close(min(datetime.now(), current["start"].replace(hour=23, minute=59, second=59)), False)
    return out
