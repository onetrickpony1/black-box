"""What comes after an errand, so the owner needn't ask again: a reminder for what they have to do themselves by a date,
and a question whose yes starts the next errand ("19:00 is free for two. Want me to book it?").

The reminder is set without asking, and the last message says so. Something that can only be done at home waits until
they are back from a trip. The yes to a question only starts an errand: like every one, it asks again before anything
final, since the approvals guard.py counts are given inside that errand and nowhere else.

`catch_up`, from the minute tick, clears up after an errand that was cut off (the computer went down), tells the owner about
it and sends a result that couldn't be sent.
"""

from __future__ import annotations

import logging
import shutil
from datetime import datetime, time, timedelta
from pathlib import Path

from . import QUESTION, RESULT, RUN, STATUS, STOP, codes, committed, opening, read_json, write_json
from .runner import launch

log = logging.getLogger(__name__)

ACTION = "errand_next"
OPEN_FOR = timedelta(days=2)  # how long the question at the end stays open, unless the errand says when it is too late
TRIES = 3  # after this many tries in a row at the same thing, no more are offered
SOON = timedelta(days=3)  # a reminder with time to spare comes this long after the errand
HOUR = time(10)  # and at this hour
CUT_OFF_FOR = timedelta(days=1)  # an errand that was cut off longer ago than this is old news
STARTING_FOR = timedelta(minutes=10)
AGAIN = "Try again?"
KEEP_CHECKING = "Want me to keep checking?"
STILL = "Still want it?"
PRESSED = "The last button had been pressed, so check whether it went through."


def parse(value: object) -> datetime | None:
    """A date or a date and time as the errand gives it, no zone; a date alone is the end of that day."""
    text = str(value or "").strip()
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (datetime.combine(when, time(23, 59)) if len(text) == 10 else when).replace(tzinfo=None)


# the reminder

def reminder_time(root: Path, due: datetime, at_home: bool, now: datetime, what: str = "",
                  open_: str = "") -> tuple[datetime, str] | None:
    """When to remind of something due (the owner's clock): in a few days, two days before at the latest; when it can only be
    done while somebody is open (open_, or office hours when `what` is to phone or go there), on a day they are; and when it
    can only be done at home, on a day they are there. Returns the computer's time and what to say about it, or None
    when there is no time left for one."""
    from .. import travel, trips

    where = travel.owner_zone(root, now)
    here = travel.local(now, where)

    def pc(wall: datetime) -> datetime:
        return travel.pc_time(travel.aware(wall, where))

    def day(offset_from: datetime, days: int, at: time = HOUR) -> datetime:
        return datetime.combine(offset_from.date() + timedelta(days=days), at)

    choices = [min(day(here, SOON.days), day(due, -2)), day(due, -1), day(due, -1, time(18)), day(due, 0),
               due - timedelta(hours=2)]
    when = next((c for c in choices if here + timedelta(minutes=30) < c < due), None)
    if when is None:
        return None
    hours, closed = opening.parse(open_) or opening.needed(what), ""
    if hours:
        if open_day := opening.best(hours, here, due, choices[0]):
            when = open_day
        else:
            closed, hours = "though they aren't open again before it's due" if opening.parse(open_) else "", None
    at, last = pc(when), pc(due)
    if not at_home:
        return at, closed
    for _ in range(5):  # one trip may follow another
        span = trips.at(root, at, now)
        if span is None:
            return at, closed
        back = span["back"] or span["to"]
        if back is not None:
            home = datetime.combine(back.date() + timedelta(days=1), HOUR)  # the computer's clock is home's
            if home >= last:
                home = back + timedelta(hours=2)
            if hours:
                home = next(opening.moments(hours, home, last, now=False), last)
            if home < last:
                if trips.at(root, home, now) is None:
                    return home, "when you're back"
                at = home
                continue
        leave = datetime.combine(span["from"].date() - timedelta(days=1), HOUR)
        if hours and leave > now:
            leave = max(opening.moments(hours, now, datetime.combine(leave.date(), time(23, 59))), default=now)
        if leave > (now if hours else now + timedelta(minutes=30)):
            return leave, "before you leave"
        return at, f"but you're only back on {trips.day_text(back)}" if back else "though you're away"
    return at, closed


def _words(what: str, by: str) -> str:
    """The reminder's own words."""
    due = parse(by)
    return f"{what.rstrip('.')} (by {due:%a} {due.day} {due:%b}" + (f" {due:%H:%M}" if len(by.strip()) > 10 else "") + ")"


def remind(run: dict, result: dict, now: datetime | None = None) -> str:
    """Sets the reminder for what the owner has to do themselves, and returns the line that says so, or ""."""
    todo = result.get("todo") or {}
    due = parse(todo.get("by"))
    if result.get("reminder"):  # set already: this is the message being sent again
        return str(result.get("reminder_line") or "")
    if not todo.get("what") or due is None or result.get("outcome") not in ("done", "needs_owner"):
        return ""
    from .. import said, suggestions, travel, trips
    from ..schedule import Schedule
    from ..store import Store
    from .chat import name_of

    now = now or datetime.now()
    store = Store(Path(run["data"]))
    found = reminder_time(store.root, due, bool(todo.get("at_home")), now, str(todo["what"]), str(todo.get("open") or ""))
    if found is None:
        return ""
    moment, why = found
    where = travel.owner_zone(store.root, now)
    wall, here = travel.local(moment, where), travel.local(now, where)
    text = _words(str(todo["what"]), str(todo["by"]))
    schedule = Schedule(store)
    when = wall.isoformat(timespec="minutes")
    old = _same(schedule, run, text, bool(todo.get("replaces")))
    if old:
        item = schedule.change(old, when, text, now=now)
    else:
        name = name_of(Path(run["data"]) / "errands" / run["id"])
        item = schedule.remind(when, text, now=now, until_done=True, about=name if said.names(name, text) else "")
    said.made(item["id"], now)
    result["reminder"] = item["id"]
    day = suggestions.when_text(wall.date().isoformat(), here)
    day = f"today at {wall:%H:%M}" if day == "today" else day if day == "tomorrow" else f"on {trips.day_text(wall)}"
    result["reminder_line"] = f"I'll remind you {day}" + (f", {why}." if why else ".")
    return result["reminder_line"]


def _left(schedule, run: dict) -> dict[str, str]:
    """The open reminders set by the errands this one goes on from, and by others that went on from those, newest first."""
    from . import chat

    if not run.get("follows"):
        return {}
    runs = {f.name: read_json(f / RUN, {}) or {} for f in chat.folders(Path(run["data"]))}

    def first(name: str) -> str:
        seen = set()
        while name in runs and runs[name].get("follows") and name not in seen:
            seen.add(name)
            name = str(runs[name]["follows"])
        return name

    start = first(str(run["follows"]))
    still = {r["id"]: r["text"] for r in schedule.reminders()}
    ids = [(read_json(Path(run["data"]) / "errands" / name / RESULT) or {}).get("reminder")
           for name in sorted(runs, reverse=True) if name != run.get("id") and first(name) == start]
    return {rid: still[rid] for rid in ids if rid in still}


def standing(run: dict, what: str, by: str) -> list[str]:
    """The reminders earlier errands of this one left that may be for the same thing as what the owner is now to do. The errand is
    asked, since the same thing is seldom put in the same words. [] when one says exactly this: that one is changed anyway."""
    from ..schedule import Schedule
    from ..store import Store

    left = list(_left(Schedule(Store(Path(run["data"]))), run).values()) if run.get("follows") else []
    return [] if _words(what, by).casefold() in (text.casefold() for text in left) else left


def _same(schedule, run: dict, text: str, replaces: bool) -> str:
    """The open reminder an earlier errand of this one left, when it says the same or this one takes its place: of several, the one
    most like it."""
    from .. import said

    left = _left(schedule, run)
    for rid, old in left.items():
        if old.casefold() == text.casefold():
            return rid
    return max(left, key=lambda rid: len(said.telling(left[rid]) & said.telling(text)), default="") if replaces else ""


# the question at the end

def follow(folder: Path, run: dict, result: dict) -> tuple[str, dict] | None:
    """What to ask at the end and what a yes starts, or None: the errand's own offer; or whether they still want it, when
    its question ran out; or whether to try again, when it failed."""
    outcome = result.get("outcome")
    if outcome in ("stopped", "declined"):
        return None
    data = {"folder": str(folder), "dry_run": bool(run.get("dry_run"))}
    if result.get("lapsed") and outcome != "done":
        return STILL, data | {"text": "the owner saw your question too late, and does want this. Carry on to where it was, "
                                      "and ask again before anything final"
                                      + (". Look first whether what was pressed already went through"
                                         if committed(folder) else "")}
    if outcome == "failed" and committed(folder):
        return None  # it may have gone through: never offer to do it twice
    if result.get("offer"):
        return result["offer"], data | {"text": f"the owner said yes to your question \"{result['offer']}\"",
                                        "dry_run": False}
    if (result.get("check") or {}).get("what") and not committed(folder):  # it isn't to be had now, but may be later
        return KEEP_CHECKING, data | {"check": {"name": str(run.get("name") or ""),
                                                "context": str(run.get("context") or ""),
                                                "start_url": result.get("url") or run.get("start_url") or "",
                                                **result["check"]}}
    if outcome == "failed" and int(run.get("tries") or 1) < TRIES:
        return AGAIN, data | {"text": "", "again": True}
    return None


def offer(folder: Path, run: dict, result: dict, now: datetime | None = None) -> dict | None:
    """The question at the end, while it isn't too late for it: {"question", "expires", "data"}, or None."""
    from .. import travel

    now = now or datetime.now()
    found = follow(folder, run, result)
    if found is None:
        return None
    question, data = found
    expires, until = now + OPEN_FOR, parse(result.get("offer_until"))
    if data.get("check"):
        until = parse(data["check"].get("until"))
    if until and question in (result.get("offer"), KEEP_CHECKING):
        expires = min(expires, travel.pc_time(travel.aware(until, travel.owner_zone(Path(run["data"]), now))))
    return {"question": question, "expires": expires, "data": data} if expires > now + timedelta(minutes=1) else None


def key(folder: Path) -> str:
    return f"errand|next|{Path(folder).name}"


def _yes(store, item: dict, now: datetime, have_calendar: bool) -> dict:
    from ..store import FilingError
    from . import chat

    data = item.get("data") or {}
    if data.get("look"):  # what a repeat check couldn't see, looked at once more with the owner there to help
        try:
            started = chat.start(store, **data["look"], dry_run=True, launcher=launch, now=now)
        except chat.ErrandError as exc:
            raise FilingError(str(exc)) from None
        return {"errand": started["name"], "say": started["say"]}
    if data.get("check"):
        from .. import checks

        return checks.begin(store, **data["check"], now=now, looked=True)
    folder = Path(str(data.get("folder", "")))
    if not (folder / RUN).exists():
        return {"done": "Nothing was started: that errand isn't kept any more."}
    later = [f for f in chat.folders(store.root) if (read_json(f / RUN, {}) or {}).get("follows") == folder.name]
    if later:
        return {"done": f"Nothing new was started: \"{chat.name_of(later[-1])}\" has taken it up already."}
    try:
        started = chat.follow_up(store, data.get("text", ""), data.get("dry_run"), launcher=launch, now=now,
                                 which=folder.name, again=bool(data.get("again")), offered=True)
    except chat.ErrandError as exc:  # three are running: the question stays open
        raise FilingError(str(exc)) from None
    return {"errand": started["name"], "say": started["say"]}


def register() -> None:
    from .. import suggestions

    suggestions.register(ACTION, _yes)


register()


# the last message

ICONS = {"done": "✅", "ready": "🧭", "declined": "🧭", "needs_owner": "✋", "failed": "⚠️", "stopped": "⏹️"}


def tell(channel, folder: Path, run: dict, result: dict, shot: Path | None, now: datetime | None = None) -> bool:
    """The end of an errand, in a line or two: its name, how it went, the reminder that was set, and a question when
    there is something to do next. True when it got through."""
    from .channel import headed
    from .chat import short_name

    name = " ".join(str(run.get("name") or "").split()) or short_name(str(run.get("request") or ""))
    icon = "🧭" if run.get("check") else ICONS.get(result["outcome"], "🧭")
    parts = [f"{icon} {headed(name, str(result.get('summary') or ''))}"]
    if result["outcome"] == "failed" and int(run.get("tries") or 1) >= TRIES and not committed(folder):
        parts.append(f"That was try {run['tries']}, so I've left it. \"Again\" still starts another.")
    if run.get("channel") == "live":
        try:
            parts.append(remind(run, result, now))
        except Exception as exc:  # noqa: BLE001 - the result still goes, without saying that a reminder was set
            log.warning("the reminder after the errand couldn't be set: %s", exc)
        try:  # after the reminder: a refund's days begin once that is done
            from .. import loose_ends
            from ..store import Store

            loose_ends.from_errand(Store(Path(run["data"])), run, result, now)
        except Exception as exc:  # noqa: BLE001 - the result still goes
            log.warning("what the errand waits for couldn't be kept: %s", exc)
    text = " ".join(p for p in parts if p)
    shot = shot if shot and shot.exists() else None
    following = None
    try:
        following = offer(folder, run, result, now)
    except Exception as exc:  # noqa: BLE001
        log.warning("what comes next couldn't be worked out: %s", exc)
    if following:
        return channel.offer(text, following["question"], following["data"], key(folder), shot, following["expires"])
    return channel.say(text, shot)


# errands that were cut off, and results that didn't get through

def _cut(folder: Path, status: dict, now: datetime) -> bool:
    """Whether an errand was cut off: it began and hasn't ended, and it isn't running any more."""
    from . import chat

    since = parse(status.get("since"))
    return status.get("state") in ("running", "starting") and not chat.is_running(folder, now) and \
        (status["state"] == "running" or since is None or now - since > STARTING_FOR)


def _clear_up(store, now: datetime) -> None:
    """However long ago an errand was cut off, and a look for a repeat check too: its copy of the browser profile, with the
    sign-ins, is deleted, and its open question closed."""
    from . import chat

    for left in [p for name in ("profile", QUESTION) for p in (store.root / "errands").glob(f"*/{name}")]:
        folder = left.parent
        status = read_json(folder / STATUS, {}) or {}
        if status.get("state") != "done" and not _cut(folder, status, now):
            continue
        if left.name == "profile":
            shutil.rmtree(left, ignore_errors=True)
        else:
            chat._settle(store, folder, (read_json(left) or {}).get("n"), "closed")
            codes.forget(folder)
            left.unlink(missing_ok=True)


def catch_up(store, send, now: datetime | None = None) -> list[str]:
    """Run by the minute tick. Returns the names of the errands told about."""
    from . import chat
    from .channel import LiveChannel

    now = now or datetime.now()
    _clear_up(store, now)
    told = []
    for folder in chat.folders(store.root)[-20:]:
        run, status = read_json(folder / RUN, {}) or {}, read_json(folder / STATUS, {}) or {}
        if run.get("channel") != "live":
            continue
        since = parse(status.get("ended") or status.get("since"))
        if since is None or now - since > CUT_OFF_FOR:
            continue
        unsent = status.get("state") == "done" and status.get("told") is False
        cut = _cut(folder, status, now)
        if not unsent and not cut:
            continue
        channel = LiveChannel(store.root, run.get("chat", ""), send=send)
        result = read_json(folder / RESULT) or {}
        if cut:
            codes.forget(folder)
            result = read_json(folder / RESULT) or {"outcome": "failed", "summary": "It was cut off: the computer or the browser stopped "
                                "halfway. " + (PRESSED if committed(folder) else "Nothing final was done.")}
            result.setdefault("at", now.isoformat(timespec="seconds"))
        if cut and (folder / STOP).exists() and not committed(folder):
            result, ok = {**result, "outcome": "stopped", "summary": "Stopped."}, True  # the chat has said so
        else:
            ok = tell(channel, folder, run, result, None, now)
        write_json(folder / RESULT, result)
        write_json(folder / STATUS, {**status, "state": "done", "outcome": result.get("outcome"),
                                     "summary": result.get("summary", ""), "told": ok,
                                     "ended": status.get("ended") or now.isoformat(timespec="seconds")})
        if ok and result.get("outcome") != "stopped":
            told.append(chat.name_of(folder))
    return told
