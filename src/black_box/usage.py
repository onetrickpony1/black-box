"""What black-box knows about Claude's usage: its own runs, counted by what they were for, and how much of the limit is used.

Nothing is asked for this. Every Claude Code run that gives its record as stream-json says in a `rate_limit_event` (documented
with the Agent SDK) how much of the subscription's limits is used, by everything together, and when they start again. The last
one is kept in ``claude-use.json`` in the config folder until its limit starts again, beside the counts of the last weeks. A
run that was refused is in claude_up.py, with the time its message gives.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta

from . import claude_up, travel
from .config import config_dir, write_whole
from .store import plural

log = logging.getLogger(__name__)
STATE = "claude-use.json"
CLOSE = 0.9  # this much of a limit used is close to it
KEPT = 21  # days of counts
RETRY = timedelta(hours=3)  # a limit that didn't say when it ends is thought over this long after it was last hit
WARNED = timedelta(hours=5)  # and a warning without a time after this
WINDOWS = {"five_hour": "5-hour limit", "seven_day": "weekly limit"}
_job: ContextVar[str] = ContextVar("claude_job", default="other")


# what runs are for

@contextmanager
def job(name: str):
    """Claude runs started in here are counted under name: mail, calendar, journal, profile."""
    token = _job.set(name)
    try:
        yield
    finally:
        _job.reset(token)


def counted(name: str, ask):
    """ask, with its runs counted under name."""
    def run(*args, **kw):
        with job(name):
            return ask(*args, **kw)
    return run


def count(name: str = "", now: datetime | None = None) -> None:
    """One more run. Never stops the run itself."""
    day = (now or datetime.now()).date()

    def add(state: dict) -> None:
        days = {d: n for d, n in state["days"].items() if d > (day - timedelta(days=KEPT)).isoformat()}
        mine = days.setdefault(day.isoformat(), {})
        key = name or _job.get()
        mine[key] = int(mine.get(key) or 0) + 1
        state["days"] = days
    _change(add)


def week_line(now: datetime) -> str:
    """For the Sunday house report: "My own use of Claude this week: 212 small runs for mail and the calendar, 9 errands"."""
    days = read()["days"]
    first = (now.date() - timedelta(days=6)).isoformat()
    total: dict[str, int] = {}
    for day, names in days.items():
        if first <= day <= now.date().isoformat():
            for name, n in names.items():
                total[name] = total.get(name, 0) + n
    if not total:
        return ""
    small = [word for name, word in (("mail", "mail"), ("calendar", "the calendar")) if total.get(name)]
    small += ["other small things"] if set(total) - {"mail", "calendar", "errand", "check", "journal", "profile"} else []
    few = sum(n for name, n in total.items() if name not in ("errand", "check", "journal", "profile"))
    parts = [f"{plural(few, 'small run')} for {_and(small)}"] if few else []
    parts += [plural(total[name], *words) for name, words in (
        ("errand", ("errand",)), ("check", ("look for something you're waiting to come free", "looks for things you want to come free")),
        ("journal", ("journal page",)), ("profile", ("update of your profile", "updates of your profile"))) if total.get(name)]
    begun = min(days)  # counted for less than a week yet
    since = f"since {(d := date.fromisoformat(begun)):%a} {d.day} {d:%b}" if begun > first else "this week"
    return f"My own use of Claude {since}: {', '.join(parts)}"


def _and(parts: list[str]) -> str:
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


# how much of the limit is used

def result(stdout: str) -> dict | None:
    """What a run ended with, from its record (stream-json) or its one JSON result. None when there is none."""
    found = None
    for entry in _entries(stdout):
        if entry.get("type") == "result" or "type" not in entry and "result" in entry:
            found = entry
    return found


def note(stdout: str, now: datetime | None = None) -> None:
    """Keeps what a run's record says of the limits, if it says anything."""
    last = None
    for entry in _entries(stdout):
        if entry.get("type") == "rate_limit_event" and isinstance(entry.get("rate_limit_info"), dict):
            last = entry["rate_limit_info"]
    if last is None:
        return
    try:
        reading = _reading(last, now or datetime.now())
    except (TypeError, ValueError, OverflowError) as exc:
        log.warning("what a run said of the usage limits couldn't be read: %s", exc)
        return
    _change(lambda state: state.update(reading=reading))


def _entries(stdout: str):
    for line in stdout.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def _reading(info: dict, now: datetime) -> dict:
    windows = info.get("unifiedWindows")
    rows = [(name, w) for name, w in windows.items() if isinstance(w, dict)] if isinstance(windows, dict) else []
    # the one this run counts for, which is all the documentation promises
    name = str(info.get("rateLimitType") or "")
    if info.get("status") == "rejected" or not any(n == name for n, _ in rows):
        rows = [(n, w) for n, w in rows if n != name] + [(name, info)]
    out = []
    for name, w in rows:
        used = w.get("utilization")
        out.append({"name": name, "status": str(w.get("status") or ""), "used": float(used) if used is not None else None,
                    "resets": float(w["resetsAt"]) if w.get("resetsAt") else None})
    return {"at": _epoch(now), "windows": out}


def tight(now: datetime) -> dict | None:
    """Claude's limit is used up, or close to it: {"kind": "limit" or "close", "why": in words, "until": the computer's
    time it starts again, or None when nobody said}. None when there is room, or nothing is known."""
    try:
        return _tight(now)
    except (TypeError, ValueError, KeyError, OverflowError, OSError) as exc:
        log.warning("Claude's limits couldn't be told: %s", exc)
        return None


def _tight(now: datetime) -> dict | None:
    failed = claude_up.read()
    if failed.get("why") == "limit":
        until = claude_up.until()
        if until is None and now < datetime.fromisoformat(failed["last"]) + RETRY or until and now < until:
            return {"kind": "limit", "why": claude_up.WHY["limit"], "until": until}
    reading = read().get("reading") or {}
    found = []
    for w in reading.get("windows") or []:
        used, resets = w.get("used"), w.get("resets")
        ends = resets or float(reading["at"]) + WARNED.total_seconds()
        name = WINDOWS.get(w.get("name"), "usage limit")
        if _epoch(now) >= ends:
            continue
        until = datetime.fromtimestamp(resets, travel.pc_zone()).replace(tzinfo=None) if resets else None
        if w.get("status") == "rejected" or used is not None and used >= 1:
            found.append((ends, "limit", f"Claude's {name} is used up", until))
        elif used is not None and used >= CLOSE:
            found.append((ends, "close", f"Claude's {name} is {int(used * 100)}% used", until))
        elif used is None and w.get("status") == "allowed_warning":
            found.append((ends, "close", f"Claude warns that its {name} is close", until))
    if not found:
        return None
    _, kind, why, until = max(found, key=lambda f: f[0])  # with both, the one that lasts
    return {"kind": kind, "why": why, "until": until}


def _epoch(now: datetime) -> float:
    return travel.aware(now, travel.pc_zone()).timestamp()


# the file

def read() -> dict:
    try:
        state = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    days = state.get("days")
    state["days"] = {d: {k: n for k, n in names.items() if isinstance(n, int)} for d, names in days.items()
                     if isinstance(names, dict) and _is_day(d)} if isinstance(days, dict) else {}
    if not isinstance(state.get("reading"), dict):
        state.pop("reading", None)
    return state


def _is_day(text: str) -> bool:
    try:
        return bool(date.fromisoformat(text))
    except ValueError:
        return False


def _change(change) -> None:
    """The tick, the chat and the errands all count here, each in its own process."""
    path = config_dir() / STATE
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(path.with_name("claude-use.lock"), "a+") as fh:
            try:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX)
            except ImportError:
                pass
            state = read()
            change(state)
            write_whole(path, json.dumps(state) + "\n")
    except OSError as exc:
        log.warning("Claude's use couldn't be noted: %s", exc)
