"""Steps back when Claude's limit is used up or close to it (usage.py), so what is left is there for the owner's own work.

What gives way is fixed: first the repeat checks, as each look is a whole session, then catching up on old mail
(mail.sort_waiting) and the weekly profile. Sorting new mail and errands the owner asked for never do. All of it goes on by
itself once the limit starts again.

The owner is told once, and only of a check that is held up for a while: a table could be missed. The rest is in the Sunday
house report. When mail waits too because the limit is used up, that is one message, the caretaker's.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta

from . import travel, usage
from .config import config_dir, load_config, write_whole
from .store import Store

STATE = "giving-way.json"
SHORT = timedelta(hours=2)  # a pause of less than this makes no difference anyone would notice
AGAIN = timedelta(hours=24)  # a pause that keeps coming back is told once in this time, unless it now lasts far longer
LONGER = timedelta(hours=12)


def paused(now: datetime) -> dict | None:
    """Why the work that can wait is waiting, and until when: see usage.tight. None when it isn't."""
    return usage.tight(now)


def until_text(store: Store, why: dict, now: datetime) -> str:
    """" until today 15:00", or "" when nobody said."""
    from .suggestions import when_text

    if not why["until"]:
        return ""
    where = travel.owner_zone(store.root, now)
    said = when_text(travel.local(why["until"], where).isoformat(timespec="minutes"), travel.local(now, where))
    return f" until {said.removeprefix('today ')}{travel.stamp_zone(store.root, now)}"


def hold_profile(now: datetime) -> bool:
    """Whether the profile's update has to wait. It is then written by `tick` when there is room again."""
    if paused(now) is None:
        _note(profile=None)
        return False
    _note(profile=now.isoformat(timespec="minutes"))
    return True


def tick(store: Store, schedule, now: datetime, send: Callable[[str], bool]) -> list[str]:
    """From the minute tick: says what is paused when that is worth saying, and does later what was put off."""
    why = paused(now)
    if why is None:
        if not _read().get("profile"):
            return []
        _note(profile=None)  # first: one that fails isn't tried every minute
        if schedule.jobs()["profile"].get("off"):
            return []
        from .profile import write_profile

        write_profile(store, load_config())
        return ["the profile, which had waited"]
    return ["said what is paused"] if _tell(store, schedule, why, now, send) else []


def _tell(store: Store, schedule, why: dict, now: datetime, send: Callable[[str], bool]) -> bool:
    from . import caretaker, checks

    held = checks.held(store, now)
    if not held or not _worth(why, held, now) or told_before(why, now):
        return False
    if why["kind"] == "limit" and (caretaker.read_state()["problems"].get("claude") or {}).get("told"):
        return False  # they know, and what is paused was in it
    late = [h for h in held if why["until"] and h["over"] <= why["until"]]
    text = message(store, schedule, why, held, late, now)
    if not (_ask(store, text, late[0]["item"], late[0]["over"], send) if len(late) == 1 else send(text)):
        return False
    told(why, now)
    return True


def _ask(store: Store, text: str, item: dict, over: datetime, send: Callable[[str], bool]) -> bool:
    """With the offer of one more look: a yes starts it as an errand of the owner's, and those never wait."""
    from .errand_runner.channel import LiveChannel

    look = {"request": f"See if this can be had: {item['what']}", "context": item.get("context") or "",
            "start_url": item.get("url") or item.get("start_url") or "", "name": item["name"]}
    return LiveChannel(store.root, send=send).offer(text, "Want me to look once more now?", {"look": look},
                                                    f"check|paused|{item['id']}", None, over)


def _worth(why: dict, held: list[dict], now: datetime) -> bool:
    return why["until"] is None or why["until"] - now >= SHORT or any(h["over"] <= why["until"] for h in held)


def told_before(why: dict, now: datetime, kind: str = "") -> bool:
    """Whether the owner knows of this pause already; with kind, from a message about just that."""
    last = _read().get("told") or {}
    if kind and last.get("kind") != kind:
        return False
    try:
        at, until = datetime.fromisoformat(last["at"]), last.get("until")
        until = datetime.fromisoformat(until) if until else None
    except (KeyError, TypeError, ValueError):
        return False
    if until and why["until"] and why["until"] > until + LONGER:
        return False
    return now - at < AGAIN or until is not None and until == why["until"]


def told(why: dict, now: datetime) -> None:
    _note(told={"at": now.isoformat(timespec="minutes"), "kind": why["kind"],
                "until": why["until"].isoformat(timespec="minutes") if why["until"] else ""})


def message(store: Store, schedule, why: dict, held: list[dict], late: list[dict], now: datetime) -> str:
    until = until_text(store, why, now)
    what = checks_text([h["name"] for h in held])
    if why["until"] and (nxt := schedule.status(now)["profile"]["next"]) and _pc(nxt) < why["until"]:
        what += " and the weekly update of your profile"
    if why["kind"] == "limit":
        text = f"{why['why']}{until}, so I've paused {what}. New mail is sorted after that too, and nothing gets lost."
        text = text if until else text.replace("after that too", "once there is room again")
    else:
        text = f"{why['why']}, so I've paused {what}{until}. New mail, reminders and your errands carry on."
    if late:
        text += " That is too late for " + ("it." if len(held) == 1 else f"{_and([h['name'] for h in late])}.")
    return f"⏸️ {text}"


def checks_text(names: list[str]) -> str:
    return f"the {names[0]} check" if len(names) == 1 else f"the checks for {_and(names)}"


def _and(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _pc(text: str) -> datetime:
    return datetime.fromisoformat(text)  # the profile is on the computer's clock


def report_line(store: Store, now: datetime) -> str:
    """For the Sunday house report: what waits now."""
    from . import checks

    why = paused(now)
    if why is None:
        return ""
    names = [i["name"] for i in checks.held(store, now)]
    what = ([checks_text(names)] if names else []) + (["the update of your profile"] if _read().get("profile") else [])
    return f"On pause{until_text(store, why, now)}: {_and(what)} ({why['why']})" if what else ""


# the file

def _read() -> dict:
    try:
        state = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _note(**what) -> None:
    before = _read()
    state = {k: v for k, v in (before | what).items() if v is not None}
    if state != before:
        path = config_dir() / STATE
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_whole(path, json.dumps(state) + "\n")
