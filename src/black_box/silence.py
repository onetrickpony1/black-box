"""Says so when black-box wasn't there for a while: with nobody at the computer, a power cut looks like a quiet day.

Every tick notes that it ran. When the last one was more than LONG ago, the gap is kept, and told once by day, after the mail
of that time has been read: from when to when, what was caught up and what didn't go out. A gap at the hours the computer has one
on other days too (it is turned off at night) is not told. The length is measured with the computer's own running clock, so a
clock that was put right, summer time or a new time zone is no gap.

Kept in ``seen.json`` in the config folder. The caretaker's word on a chat that was down goes into the same message when it was
the same time (`took`).
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from . import travel
from .config import config_dir, write_whole
from .store import Store, plural

STATE = "seen.json"
LONG = timedelta(hours=2)
NOTED = timedelta(minutes=1)
ALIKE = timedelta(hours=1)  # how far a gap may begin before, or end after, the one of another day
TIMES = 2  # days that had such a gap in the last week make it usual
WEEK = timedelta(days=7)
A_NIGHT = timedelta(hours=20)  # longer than this is never usual
CATCHING_UP = timedelta(minutes=30)  # how long the mail gets
STALE = timedelta(days=3)
BESIDES = timedelta(minutes=30)  # the chat was down this much longer than the computer: worth saying
DAYTIME = (9, 22)
TOLD_JOBS = ("brief", "digest", "checkin", "house")  # those the owner would miss, and that always say something


def clocks() -> tuple[str, float, float] | None:
    """(which start of the computer this is, seconds since it with sleep counted, and without). None when unknown."""
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
        return boot, time.clock_gettime(time.CLOCK_BOOTTIME), time.clock_gettime(time.CLOCK_MONOTONIC)
    except (OSError, AttributeError):
        return None


# noticing

def look(store: Store, schedule, now: datetime) -> bool:
    """At the start of each tick, before anything is sent. True when there was a gap."""
    state, at, clock = _read(), _epoch(now), clocks()
    last = state.get("last")
    if last is None:  # the first time ever, also right after the update that brought this
        _write({**state, "last": _mark(at, clock)})
        return False
    gone, how = at - last["at"], "off"
    if clock and last.get("boot") == clock[0]:  # the same start: its own clock knows, whatever the time of day was set to
        gone = clock[1] - last["up"]
        how = "on" if clock[2] - last["ran"] > gone / 2 else "asleep"
    if 0 <= gone < NOTED.total_seconds() and 0 <= at - last["at"] < NOTED.total_seconds():
        return False
    state["last"] = _mark(at, clock)
    if gone <= LONG.total_seconds():
        _write(state)
        return False
    gap = {"from": at - gone, "to": at, "how": how}
    usual = _usual(gap, state["gaps"])
    state["gaps"] = [g for g in state["gaps"] if at - g["to"] < 2 * WEEK.total_seconds()] + [gap]
    if not usual:
        try:
            gap = {**gap, **_missed(schedule, _pc(gap["from"]), now)}
        except Exception:  # noqa: BLE001 - told without them
            pass
        state["pending"] = state["pending"] + [gap]
    _write(state)
    return True


def _mark(at: float, clock: tuple[str, float, float] | None) -> dict:
    return {"at": at, **({"boot": clock[0], "up": clock[1], "ran": clock[2]} if clock else {})}


def _usual(gap: dict, before: list[dict]) -> bool:
    """Whether the computer had a gap around these hours on other days of the last week."""
    if gap["to"] - gap["from"] > A_NIGHT.total_seconds():
        return False
    day, days = 86400, set()
    for g in before:
        if g["to"] - g["from"] > A_NIGHT.total_seconds():
            continue
        back = round((gap["from"] - g["from"]) / day)
        if 1 <= back <= WEEK.days and gap["from"] >= g["from"] + back * day - ALIKE.total_seconds() \
                and gap["to"] <= g["to"] + back * day + ALIKE.total_seconds():
            days.add(back)
    return len(days) >= TIMES


def _missed(schedule, start: datetime, now: datetime) -> dict:
    """What was to go out in the gap: how many reminders, late now, and the jobs that no longer will."""
    from .schedule import _clock, moment_of, runs_on

    pc = travel.pc_zone()
    begun = travel.aware(start, pc)
    reminders = sum(1 for r in schedule.due(now) if moment_of(r) >= begun)
    late, jobs = dict(schedule.jobs_due(now)), []
    for name, entry in schedule.jobs().items():
        hm = _clock(entry["at"])
        if name not in TOLD_JOBS or entry.get("off") or hm is None:
            continue
        where = schedule.zone_for(name, now)
        here = travel.local(now, where)
        day = travel.local(start, where).date()
        while day <= here.date():
            wall = datetime.combine(day, datetime.min.time()).replace(hour=hm[0], minute=hm[1])
            goes = name in late and travel.local(late[name], where).date() == day and (name != "checkin" or day == here.date())
            if begun <= travel.aware(wall, where) < travel.aware(now, pc) and runs_on(entry["days"], day) \
                    and day.isoformat() not in (entry.get("skip") or []) and not goes \
                    and not schedule.ran_for(name, day, where):
                jobs.append(name)
            day += timedelta(days=1)
    return {"reminders": reminders, "jobs": jobs}


# telling

def tell(store: Store, now: datetime, send: Callable[[str], bool]) -> bool:
    """At the end of a tick: the one message about it, when it is day where the owner is and the mail has been read."""
    from . import caretaker

    state = _read()
    gaps = [g for g in state["pending"] if _epoch(now) - g["to"] < STALE.total_seconds()]
    if not gaps:
        if state["pending"]:
            _write({**state, "pending": []})
        return False
    if not DAYTIME[0] <= travel.local(now, travel.owner_zone(store.root, now)).hour < DAYTIME[1]:
        return False
    waited = now - _pc(gaps[-1]["to"]) >= CATCHING_UP
    mail, settled = _mail(store, gaps, now)
    if not settled and not waited:
        return False
    outage = caretaker.read_state().get("outage")
    if isinstance(outage, dict):
        took(outage.get("since"), outage.get("last"))
        chat = _read().get("chat") or {}
    else:
        chat = state.get("chat") or {}
    if not send(message(store, gaps, mail, chat, now)):
        return False
    _write({k: v for k, v in _read().items() if k != "chat"} | {"pending": []})
    return True


def took(since: object, last: object) -> bool:
    """For the caretaker: whether an outage of the chat (the computer's times) was this gap, so it needs no message of its
    own. What it lasted beyond the gap is said with it."""
    try:
        begun, until = (_epoch(datetime.fromisoformat(str(t or since))) for t in (since, last))
    except ValueError:
        return False
    state, near = _read(), BESIDES.total_seconds()
    for g in reversed(state["gaps"]):
        if begun > g["to"] + near or until < g["from"] - near:
            continue
        beyond = max(g["from"] - begun, until - g["to"]) > near
        if any(p["to"] == g["to"] for p in state["pending"]):
            if beyond:
                had = state.get("chat") or {}
                _write({**state, "chat": {"from": min(begun, had.get("from", begun)), "to": max(until, had.get("to", until))}})
            return True
        return not beyond
    return False


HOW = {"off": "The computer was off", "asleep": "The computer was asleep", "on": "I wasn't running"}


def message(store: Store, gaps: list[dict], mail: str, chat: dict, now: datetime) -> str:
    first, end = gaps[0], gaps[-1]
    hows = {g["how"] for g in gaps}
    head = HOW[first["how"]] if len(hows) == 1 else "The computer was off or asleep"
    spans = [_span(store, g["from"], g["to"], now) for g in gaps[-3:]]
    times = "" if len(gaps) == 1 else "twice, " if len(gaps) == 2 else f"{len(gaps)} times, the last three "
    text = f"ℹ️ {head} {times}{' and '.join([', '.join(spans[:-1]), spans[-1]] if len(spans) > 1 else spans)}" \
           f"{travel.stamp_zone(store.root, now)}" + ("" if "on" in hows else ", so I was too") + "."
    late = sum(g.get("reminders") or 0 for g in gaps)
    unread = mail if mail.startswith("I ") else ""
    came = [p for p in ("" if unread else mail, plural(late, "reminder") if late else "") if p]
    if came:
        text += f" Caught up since: {' and '.join(came)}."
    if unread:
        text += f" {unread}."
    jobs = Counter(j for g in gaps for j in g.get("jobs") or [])
    if jobs:
        from .schedule import NAMES

        names = [NAMES[j] + ("" if n == 1 else " (twice)" if n == 2 else f" ({n} times)") for j, n in jobs.items()]
        said = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
        text += f" {said[:1].upper()}{said[1:]} didn't go out."
    if not came and not jobs and not unread:
        text += " Nothing came in or was due meanwhile."
    if chat:
        near = BESIDES.total_seconds()
        when = [f"from {_time(store, chat['from'], now)}"] if first["from"] - chat["from"] > near else []
        when += [f"until {_time(store, chat['to'], now)}"] if chat["to"] - end["to"] > near else []
        if when:
            text += f" This chat was down {' '.join(when)}: if you wrote something and got no answer, send it again."
    return text


def _mail(store: Store, gaps: list[dict], now: datetime) -> tuple[str, bool]:
    """What came by mail in the gaps, in words, and whether all of it has been read and sorted."""
    from . import mail

    accounts = mail.load_accounts_safe()
    if not accounts:
        return "", True
    states, end = mail.read_state()["accounts"], _pc(gaps[-1]["to"])
    unread = [a.short for a in accounts if (states.get(a.address) or {}).get("ok") is False
              or str((states.get(a.address) or {}).get("checked") or "") < end.isoformat()]
    if unread:
        return f"I haven't been able to read the mail to {' and '.join(unread)} since", False
    days = (now.date() - _pc(gaps[0]["from"]).date()).days
    spans = [(_pc(g["from"]).isoformat(), _pc(g["to"]).isoformat()) for g in gaps]
    rows = [r for r in mail.recent(store.root, now, days)
            if not r.get("backfill") and any(a <= str(r.get("time")) <= b for a, b in spans)]
    real = [r for r in rows if not r.get("bulk")]
    if not real:
        return "only newsletters and other automatic mail" if rows else "", True
    waiting = sum(1 for r in real if mail.unsorted(r))
    matter = sum(1 for r in real if r.get("important"))
    if len(real) == 1:
        return f"1 email, {'still to be sorted' if waiting else 'an important one' if matter else 'not important'}", not waiting
    how = [f"{matter} important" if matter else "" if waiting else "none important",
           f"{waiting} still to be sorted" if waiting else ""]
    return ", ".join([plural(len(real), "email"), *(h for h in how if h)]), not waiting


def _span(store: Store, start: float, end: float, now: datetime) -> str:
    a, b = _time(store, start, now), _time(store, end, now)
    day, _, clock = b.rpartition(" ")
    return f"from {a} to {clock if a.rpartition(' ')[0] == day else b}"


def _time(store: Store, at: float, now: datetime) -> str:
    """"07:40" today, "yesterday 23:10", "Sat 19 Dec 23:10", on the owner's clock."""
    where = travel.owner_zone(store.root, now)
    here, today = travel.local(_pc(at), where), travel.local(now, where).date()
    gap = (today - here.date()).days
    return f"{here:%H:%M}" if gap == 0 else f"yesterday {here:%H:%M}" if gap == 1 else f"{here:%a} {here.day} {here:%b %H:%M}"


def _epoch(now: datetime) -> float:
    return travel.aware(now, travel.pc_zone()).timestamp()


def _pc(at: float) -> datetime:
    return datetime.fromtimestamp(at, travel.pc_zone()).replace(tzinfo=None)


# the file

def _good(gap: object) -> bool:
    return isinstance(gap, dict) and all(isinstance(gap.get(k), (int, float)) for k in ("from", "to")) and gap.get("how") in HOW


def _read() -> dict:
    try:
        state = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    last = state.get("last")
    if not isinstance(last, dict) or not isinstance(last.get("at"), (int, float)) or "boot" in last and not all(
            isinstance(last.get(k), (int, float)) for k in ("up", "ran")):
        state["last"] = None
    for key in ("gaps", "pending"):
        found = state.get(key)
        state[key] = [g for g in found if _good(g)] if isinstance(found, list) else []
    return state


def _write(state: dict) -> None:
    path = config_dir() / STATE
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_whole(path, json.dumps(state) + "\n")
