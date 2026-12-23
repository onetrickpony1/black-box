"""Whether Claude answers: since when its runs have failed, and why, until one works again.

`diarist.ask_claude` notes every run here, and an errand how its own went. The mail waiting to be sorted goes by it (mail.py), and the caretaker tells the
owner when it lasts. Kept in ``claude.json`` in the config folder; no file means that the last run worked.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import config_dir, write_whole

STATE = "claude.json"
LASTS = timedelta(minutes=20)  # failing for less than this, or tried only once, is a hiccup
LIMIT = re.compile(r"\b(?:usage|session|weekly|rate|5-hour|opus|sonnet)\W+limit|limit reached|"
                   r"(?:hit|reached) your (?:\w+ )?limit|out of (?:extra )?usage", re.IGNORECASE)
# "resets 3pm (Europe/Malta)", "resets Dec 24, 10:30am", and "limit reached|1798016400" as it was once
RESETS = re.compile(r"(?i)\bresets\s+(?:at\s+)?(?:(?P<month>[a-z]{3})[a-z]*\.?\s+(?P<day>\d{1,2})(?:,|\s+at)?\s+)?"
                    r"(?P<hour>\d{1,2})(?::(?P<minute>\d\d))?\s*(?P<half>am|pm)(?:\s*\((?P<zone>[\w/+-]+)\))?")
STAMP = re.compile(r"\|(\d{10})\b")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
SIGNED_OUT = re.compile(r"(?i)/login|invalid api key|not logged in|oauth|authentication|\b401\b")
WHY = {"limit": "Claude's usage limit is used up", "signed_out": "Claude is signed out on the computer",
       "missing": "Claude can't be started on the computer", "": "Claude isn't answering"}


def failed(said: str = "", why: str = "", now: datetime | None = None) -> None:
    """A run failed. said is what Claude or the command said; why is a key of WHY when it is known already."""
    try:
        _failed(said, why, now or datetime.now())
    except OSError:
        pass  # only the message about it is lost


def _failed(said: str, why: str, now: datetime) -> None:
    why = why or ("limit" if LIMIT.search(said) else "signed_out" if SIGNED_OUT.search(said) else "")
    before = read()
    ends = resets(said, now) if why == "limit" else None
    _write({"since": before.get("since") or _stamp(now), "last": _stamp(now), "why": why,
            **({"until": _stamp(ends)} if ends else {})})


def resets(said: str, now: datetime) -> datetime | None:
    """When the limit starts again, as the computer's time, if Claude's message says so."""
    from . import travel

    try:
        if m := STAMP.search(said):
            return datetime.fromtimestamp(int(m[1]), travel.pc_zone()).replace(tzinfo=None)
        if not (m := RESETS.search(said)):
            return None
        where = ZoneInfo(m["zone"]) if m["zone"] else travel.pc_zone()
        here = travel.local(now, where)
        at = here.replace(hour=int(m["hour"]) % 12 + (12 if m["half"].lower() == "pm" else 0), minute=int(m["minute"] or 0),
                          second=0, microsecond=0)
        if m["month"]:
            at = at.replace(month=MONTHS.index(m["month"].lower()) + 1, day=int(m["day"]))
            at = at.replace(year=at.year + 1) if at < here - timedelta(days=1) else at
        elif at <= here:
            at += timedelta(days=1)
        return travel.pc_time(travel.aware(at, where))
    except (ValueError, KeyError, OSError, OverflowError):  # an unknown zone or month: only the time isn't known
        return None


def until() -> datetime | None:
    """When the limit that was hit starts again, if that is known."""
    try:
        return datetime.fromisoformat(read()["until"])
    except (KeyError, TypeError, ValueError):
        return None


def worked() -> None:
    try:
        (config_dir() / STATE).unlink(missing_ok=True)
    except OSError:
        pass


def read() -> dict:
    """{"since", "last", "why"} while Claude's runs fail, {} when the last one worked."""
    try:
        found = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
        datetime.fromisoformat(found["since"]), datetime.fromisoformat(found["last"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return found


def away() -> str:
    """Why Claude has been unavailable for a while, in words, or "" when it answers or has only just stopped."""
    state = read()
    if not state or datetime.fromisoformat(state["last"]) - datetime.fromisoformat(state["since"]) < LASTS:
        return ""
    return WHY.get(str(state.get("why")), WHY[""])


def _stamp(now: datetime) -> str:
    return now.isoformat(timespec="seconds")


def _write(state: dict) -> None:
    path = config_dir() / STATE
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_whole(path, json.dumps(state) + "\n")  # the tick, the chat and an errand may all write it
