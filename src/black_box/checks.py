"""Repeat checks: "keep checking Example Bistro for Christmas Eve at 8", then silence until there is something to book.

A check is a line in ``checks.json`` in the data folder: what is looked for, until when, and when to look next. The
minute tick starts one look at a time, as an errand of its own (`errand_runner`) that can only look: it has no way to
ask or message the owner, isn't given their details, and ends by saying which of ANSWERS it found. The next tick reads
that answer. Only "yes" (once, with the offer to book), a site that won't be looked at, or the end of it is told.

A look is a whole Claude session, so there are few of them, in the owner's waking hours, spread over the day, and one is
stopped when an errand the owner asked for needs its place. While Claude's limit is used up or close to it there are none
(giving_way.py): what is due then is looked at as soon as there is room again.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
import uuid
from collections.abc import Callable
from datetime import datetime, time, timedelta
from pathlib import Path

from . import giving_way, travel
from .errand_runner import ANSWERS, BLOCKED, RESULT, RUN, STATUS, STOP, is_check, read_json, write_json
from .errand_runner.runner import launch
from .store import FilingError, Store

FILE = "checks.json"
KEPT = 5  # things checked for at once
PER_DAY = 12  # looks a day, all checks together
MOST = 8  # looks a day for one check, however often the owner wants it
USUAL, FAR_OFF, CLOSE = 3, 2, 6  # looks a day: as a rule, with weeks to go (or no set day), and in the last two days
FAR, NEAR = timedelta(days=14), timedelta(days=2)
OPENS, LAST_LOOK, QUIET = time(9), time(21, 30), time(22)  # the owner's clock: looks start and messages go in between
SPREAD = timedelta(minutes=10)  # between two looks
SHORTEST = timedelta(minutes=30)  # between two looks for one thing
FAILURES = 4  # looks in a row that didn't work out
STEPS, MINUTES = 40, 10  # what one look may use
NO_DAY = timedelta(days=30)  # how long it goes on when no day was given
LONGEST = timedelta(days=120)
MARGIN = timedelta(hours=2)  # it ends this long before the time itself, so there is time for another plan
WORTH_SAYING = timedelta(hours=1)  # with less time left than this, nothing is said about it not turning up
LIMITED = timedelta(hours=3)  # no looks for this long after Claude's limit was reached
KEEP = timedelta(days=14)  # one that has ended is remembered this long
KEEP_LOOK = timedelta(days=2)  # and what a look saw
WHY = {"captcha": "the site asks for a check only you can do", "signin": "the site wants you signed in",
       "refused": "the site doesn't let my browser in",
       "details": "the site shows it only after your details are filled in"}
# what is offered then: the owner can help an errand of its own with what stopped the check
WITH_YOU = {"captcha": "Want me to look now, and send you a link for the check?",
            "signin": "Want me to look now, and send you a link to sign in?",
            "details": "Want me to look now, with your details?"}
KEEP_TRYING = "Want me to keep trying?"


# the file

def path(store: Store) -> Path:
    return store.root / FILE


def _good(item: object) -> bool:
    return (isinstance(item, dict)
            and all(isinstance(item.get(k), str) and item[k] for k in ("id", "name", "what", "state"))
            and all(_at(item.get(k)) for k in ("until", "created", "next")))


def _load(store: Store, strict: bool = False) -> list[dict]:
    try:
        items = json.loads(path(store).read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError("it should hold a list")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        if strict:
            raise FilingError(f"{FILE} can't be read ({exc}). Fix or move it; black-box won't overwrite it.") from None
        return []
    return [i for i in items if _good(i)]


def _save(store: Store, items: list[dict], message: str) -> None:
    file = path(store)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, file)
    store.commit(message)


def _update(store: Store, cid: str, message: str, was: str = "on", **fields) -> bool:
    """Changes one check, unless it is no longer in the state it was in (the owner stopped it meanwhile)."""
    with store.locked():
        items = _load(store, strict=True)
        item = next((i for i in items if i["id"] == cid and i["state"] == was), None)
        if item is None:
            return False
        item.update(fields)
        _save(store, items, message)
    return True


def _at(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


# when: everything in the file is on the computer's clock, and waking hours are the owner's

def _here(store: Store, moment: datetime, now: datetime) -> datetime:
    return travel.local(moment, travel.owner_zone(store.root, now))


def _pc(store: Store, wall: datetime, now: datetime) -> datetime:
    return travel.pc_time(travel.aware(wall, travel.owner_zone(store.root, now)))


def _until(store: Store, text: str, now: datetime) -> tuple[datetime, bool]:
    """When it is too late, on the computer's clock, and whether nobody named a day. A day alone is until 20:00."""
    text = str(text or "").strip()
    here = _here(store, now, now)
    if not text:
        return _pc(store, datetime.combine((here + NO_DAY).date(), time(20)), now), True
    wall = _at(text)
    if wall is None:
        raise FilingError("until is YYYY-MM-DDTHH:MM, or YYYY-MM-DD for any time that day")
    until = _pc(store, datetime.combine(wall, time(20)) if len(text) == 10 else wall, now)
    if until <= now:
        raise FilingError("that has passed already")
    return min(until, now + LONGEST), False


def last_call(store: Store, item: dict, now: datetime) -> datetime:
    """When it ends without having turned up: a while before the time itself, and while the owner is awake."""
    until, created = _at(item["until"]), _at(item["created"])
    if item.get("open"):
        return until
    here = _here(store, until - min(MARGIN, (until - created) / 4), now)
    if here.time() > LAST_LOOK:
        here = datetime.combine(here, LAST_LOOK)
    elif here.time() < OPENS:
        here = datetime.combine(here - timedelta(days=1), LAST_LOOK)
    return _pc(store, here, now)


def _awake(store: Store, moment: datetime, now: datetime, till: time = LAST_LOOK) -> bool:
    return OPENS <= _here(store, moment, now).time() < till


def _waking(store: Store, moment: datetime, now: datetime) -> datetime:
    """That moment, or some time in the next morning when it is at night."""
    here = _here(store, moment, now)
    if OPENS <= here.time() < LAST_LOOK:
        return moment
    day = here.date() + timedelta(days=1 if here.time() >= LAST_LOOK else 0)
    return _pc(store, datetime.combine(day, OPENS) + timedelta(minutes=random.uniform(3, 75)), now)


def _times(item: dict, now: datetime) -> int:
    """How many looks a day."""
    if item.get("times"):
        return max(1, min(MOST, int(item["times"])))
    left = _at(item["until"]) - now
    return FAR_OFF if item.get("open") or left > FAR else CLOSE if left <= NEAR else USUAL


def _next(store: Store, item: dict, items: list[dict], now: datetime) -> datetime:
    """When to look again: the day's looks spread out and never quite regular, and closer together at the very end."""
    load = sum(_times(i, now) for i in items if i["state"] == "on")
    gap = timedelta(hours=12.5) / _times(item, now) * max(1.0, load / PER_DAY)
    end = last_call(store, item, now)
    if not item.get("open") and not item.get("times"):
        gap = min(gap, max((end - now) / 3, SHORTEST))
    at = now + gap * random.uniform(0.75, 1.25)
    if at.minute % 30 == 0:  # when everybody's timers go off
        at += timedelta(minutes=random.uniform(2, 9))
    at, last = _waking(store, at, now), end - timedelta(minutes=random.uniform(5, 20))
    return at if at <= last else last if last - now > SHORTEST / 2 else end


# the chat's side

def _on(items: list[dict]) -> list[dict]:
    return [i for i in items if i["state"] == "on"]


def _named(items: list[dict]) -> str:
    return "; ".join(f"\"{i['name']}\" ({i['what']})" for i in items) or "nothing"


def _pick(items: list[dict], which: str) -> dict:
    from .said import telling, words

    live = _on(items)
    want = " ".join(which.casefold().split())
    if not want:
        found = live
    else:
        telling_ = telling(want) - {"check", "checking", "checks"} or words(want)
        found = ([i for i in live if want in (i["id"], i["name"].casefold())]
                 or [i for i in live if telling_ <= words(i["name"])]
                 or [i for i in live if telling_ <= words(f"{i['name']} {i['what']}")])
    if len(found) == 1:
        return found[0]
    if found:
        raise FilingError("more than one fits, so say which by its name: " + _named(found))
    raise FilingError(f"nothing like that is being checked for. There is: {_named(live)}")


def begin(store: Store, what: str, until: str = "", name: str = "", context: str = "", start_url: str = "",
          if_none: str = "", times_a_day: int = 0, now: datetime | None = None, looked: bool = False) -> dict:
    """Starts checking for something. looked: an errand has only just looked, so the first look can wait."""
    now = now or datetime.now()
    what, context, if_none = (" ".join(str(t or "").split()) for t in (what, context, if_none))
    if not what:
        raise FilingError("say what to check for")
    if start_url and "://" not in start_url:
        start_url = f"https://{start_url}"  # "shop.example", as the owner writes it
    if start_url and not start_url.startswith(("http://", "https://")):
        raise FilingError("start_url must be an http or https address")
    when, unbounded = _until(store, until, now)
    name = " ".join(str(name or "").split())[:40] or " ".join(what.split()[:4])
    with store.locked():
        items = _load(store, strict=True)
        live = _on(items)
        same = next((i for i in live if i["what"].casefold() == what.casefold()), None)
        if same:
            return _told(store, same, now, "That is being checked for already.")
        if len(live) >= KEPT:
            raise FilingError(f"{KEPT} things are being checked for already, the most at once: {_named(live)}. Ask "
                              "which one can go, then use stop_checking")
        base, n = name, 2
        while name.casefold() in {i["name"].casefold() for i in live}:
            name, n = f"{base} {n}", n + 1
        item = {"id": uuid.uuid4().hex[:6], "name": name, "what": what[:400], "context": context[:1000],
                "start_url": start_url[:500], "if_none": if_none[:160], "until": _iso(when), "open": unbounded,
                "times": max(0, min(MOST, int(times_a_day or 0))), "created": _iso(now), "next": _iso(now),
                "state": "on", "folder": "", "failures": 0}
        first = _next(store, item, [*items, item], now) if looked else _waking(store, now, now)
        if first >= last_call(store, item, now):
            raise FilingError("there is no time left to keep checking for that. To look once, now: run_errand with "
                              "dry_run")
        item["next"] = _iso(first)
        _save(store, [*items, item], f"Checking for: {what[:60]}")
    return _told(store, item, now)


def _told(store: Store, item: dict, now: datetime, note: str = "") -> dict:
    why = giving_way.paused(now)
    return {"name": item["name"], "checking_for": item["what"], "until": _ends(store, item, now),
            **({"paused": f"{why['why']}: the next look is after that{_paused_until(store, why, now)}. Say so"} if why else {}),
            **({"no_day_given": "it goes on for a month, then asks"} if item.get("open") else {}),
            **({"note": note} if note else {}),
            "say": "Say in a few words that you'll keep checking, and until when if they didn't say. Nothing more "
                   "comes until it turns up."}


def _paused_until(store: Store, why: dict, now: datetime) -> str:
    until = giving_way.until_text(store, why, now).removeprefix(" until ")
    return f", {until}" if until else ""


def held(store: Store, now: datetime) -> list[dict]:
    """The checks a look is due for that waits for room in Claude's limit: each item, its name, and when its time is over."""
    if not _awake(store, now, now):
        return []
    return [{"item": i, "name": i["name"], "over": last_call(store, i, now)} for i in _on(_load(store))
            if not i.get("folder") and _at(i["next"]) <= now < last_call(store, i, now)]


def _ends(store: Store, item: dict, now: datetime) -> str:
    return _day(store, _iso(last_call(store, item, now)), now)


def _day(store: Store, value: str, now: datetime) -> str:
    from .suggestions import when_text

    return when_text(_here(store, _at(value), now).isoformat(timespec="minutes"), _here(store, now, now))


def change(store: Store, which: str = "", what: str = "", until: str = "", times_a_day: int = 0, context: str = "",
           now: datetime | None = None) -> dict:
    """Checks for something a little different from now on, and looks again soon."""
    now = now or datetime.now()
    what, context = " ".join(str(what or "").split()), " ".join(str(context or "").split())
    if not (what or until or times_a_day or context):
        raise FilingError("say what changes")
    with store.locked():
        items = _load(store, strict=True)
        item = _pick(items, which)
        if until:
            when, _ = _until(store, until, now)
            item.update(until=_iso(when), open=False, created=_iso(now))
        if what:
            item["what"] = what[:400]
        if context:
            item["context"] = context[:1000]
        if times_a_day:
            item["times"] = max(1, min(MOST, int(times_a_day)))
        first = _waking(store, now, now)
        if first >= last_call(store, item, now):
            raise FilingError("there is no time left to keep checking for that")
        if what or until or context:  # the look under way is for the old one
            _halt(store, item)
            item.update(folder="", url="", failures=0, next=_iso(first))
        else:
            item["next"] = _iso(_next(store, item, items, now))
        _save(store, items, f"Checking for: {item['what'][:60]}")
    return _told(store, item, now)


def stop(store: Store, which: str = "", now: datetime | None = None) -> str:
    """Stops checking for one thing, or for everything with "all"."""
    now = now or datetime.now()
    with store.locked():
        items = _load(store, strict=True)
        gone = _on(items) if which.strip().casefold() in ("all", "everything") else [_pick(items, which)]
        if not gone:
            return "Nothing is being checked for."
        for item in gone:
            _halt(store, item)
            item.update(state="ended", why="stopped", folder="", ended=_iso(now))
        _save(store, items, f"No longer checking for: {', '.join(i['name'] for i in gone)[:60]}")
    return "No longer checking for " + ", ".join(f"\"{i['name']}\"" for i in gone) + ". No other message comes."


def _halt(store: Store, item: dict) -> None:
    from .errand_runner import chat

    folder = _folder(store, item)
    if folder and chat.is_running(folder):
        (folder / STOP).write_text(_iso(datetime.now()) + "\n", encoding="utf-8")


def _folder(store: Store, item: dict) -> Path | None:
    """The errand folder of the look under way, or of the one that found it."""
    name = Path(str(item.get("folder") or "")).name
    return store.root / "errands" / name if name else None


ENDED = {"stopped": "the owner stopped it", "found": "it turned up, and the owner was told",
         "late": "it hadn't turned up in time", "failures": "the site couldn't be looked at several times in a row"}


def listed(store: Store, now: datetime | None = None) -> dict:
    """For "what are you checking for me?"."""
    now = now or datetime.now()
    items = _load(store)
    out: dict = {"checking": [
        {"name": i["name"], "for": i["what"], "until": "no set day" if i.get("open") else _ends(store, i, now),
         "last_looked": f"{_day(store, i['looked'], now)}" + (", not there yet" if not i.get("failures") else
                                                               ", but the look didn't work out")
         if _at(i.get("looked")) else "looking now" if i.get("folder") else "not yet",
         "next_look": _day(store, i["next"], now)} for i in _on(items)]}
    if out["checking"] and (why := giving_way.paused(now)):
        out["paused"] = f"no looks{giving_way.until_text(store, why, now) or ' for now'}: {why['why']}. They go on by themselves"
    ended = [i for i in items if i["state"] != "on"][-5:]
    if ended:
        out["ended"] = [{"name": i["name"], "for": i["what"], "why": ENDED.get(str(i.get("why"))) or
                         WHY.get(str(i.get("why")), "it has ended")} for i in ended]
    return out


def names(store: Store) -> list[str]:
    return [i["name"] for i in _on(_load(store))]


def things(store: Store) -> dict[str, str]:
    """For `leave_out`: what is being checked for, by key."""
    return {f"check:{i['id']}": f"checking for {i['name']}: {i['what']}" for i in _on(_load(store))}


# the minute tick's side

def tick(store: Store, send: Callable[[str], bool], now: datetime | None = None, launcher=None) -> list[str]:
    """Reads what the last look found, tells the owner what there is to tell, and starts the next look when one is due.
    Returns what it did, for the log."""
    if not path(store).exists():
        return []
    now = now or datetime.now()
    done: list[str] = []
    for step in (_settle, _finish, _tell, _look):
        for item in _load(store):
            try:
                if step is _tell:
                    line = _tell(store, item, send, now)
                elif step is _look:
                    line = _look(store, item, now, launcher or launch)
                else:
                    line = step(store, item, now)
            except Exception as exc:  # noqa: BLE001 - the others are still looked after, and this one next minute
                print(f"a repeat check couldn't be looked after: {type(exc).__name__}: {exc}", file=sys.stderr)
                continue
            if line:
                done.append(line)
    _tidy(store, now)
    return done


def _settle(store: Store, item: dict, now: datetime) -> str:
    """A look that has ended: what it found decides what comes next."""
    from .errand_runner import chat

    folder = _folder(store, item)
    if item["state"] != "on" or folder is None or chat.is_running(folder, now):
        return ""
    result = read_json(folder / RESULT) or {}
    status = read_json(folder / STATUS) or {}
    answer = result.get("found") if result.get("found") in ANSWERS else ""
    what, late = f"Checked for: {item['name']}", timedelta(minutes=random.uniform(12, 35))
    if answer == "yes":
        run = read_json(folder / RUN, {}) or {}
        end = _here(store, _at(item["until"]), now).isoformat(timespec="minutes")
        offered = _at(result.get("offer_until"))
        write_json(folder / RESULT, {**result, "offer_until": min(end, offered.isoformat(timespec="minutes")) if offered
                                     else end})
        write_json(folder / RUN, {**run, "found": True})  # from here on it is an errand like any other
        _update(store, item["id"], what, state="found", why="found", ended=_iso(now), looked=_iso(now))
        return f"found {item['name']}"
    if answer in BLOCKED:
        seen = str(result.get("url") or item.get("start_url") or "")
        yourself = f" You can look yourself: <{seen}>" if answer == "refused" and _plain_address(seen) else ""
        return _over(store, item, answer, f"{WHY[answer]}, so I've stopped checking.{yourself}", now)
    keep = {"folder": "", "looked": _iso(now)}
    if answer == "no":
        url = str(result.get("url") or "")
        _update(store, item["id"], what, **keep, failures=0, url=url if _plain_address(url) else "",
                next=_iso(_next(store, item, _load(store), now)))
        return ""
    shutil.rmtree(folder / "profile", ignore_errors=True)  # its copy of the sign-ins, when it was cut off
    if result.get("outcome") == "stopped" or not folder.exists() or _cut_off(status):
        # it made room for an errand, or the computer went down: just later
        _update(store, item["id"], what, folder="", next=_iso(_waking(store, now + late, now)))
        return ""
    if result.get("limit"):
        if giving_way.paused(now):  # they stay due, and go on when it is over
            _update(store, item["id"], what, folder="")
            return ""
        with store.locked():
            items = _load(store, strict=True)
            for i in _on(items):
                if i["id"] == item["id"]:
                    i["folder"] = ""
                i["next"] = max(i["next"], _iso(_waking(store, now + LIMITED + late, now)))
            _save(store, items, "Repeat checks wait for Claude's limit")
        return ""
    failures = int(item.get("failures") or 0) + 1
    if failures >= FAILURES:
        return _over(store, item, "failures", f"I couldn't get an answer from the site {failures} times "
                     "in a row, so I've stopped checking.", now)
    _update(store, item["id"], what, **keep, failures=failures, next=_iso(_next(store, item, _load(store), now)))
    return ""


def _plain_address(url: str) -> bool:
    """Whether a page is worth starting at next time, and holds nothing that shouldn't be kept."""
    from .redact import redact

    return url.startswith(("http://", "https://")) and len(url) <= 300 and redact(url) == url


def _cut_off(status: dict) -> bool:
    """Whether the computer started again after the look began."""
    from .errand_runner import chat

    booted, since = chat._booted(), _at(status.get("since"))
    return bool(status.get("state") != "done" and booted and since and since < booted)


def _over(store: Store, item: dict, why: str, say: str, now: datetime, ask: bool = False) -> str:
    """The check has ended. say: what the owner is told about it, "" for nothing."""
    _update(store, item["id"], f"No longer checking for: {item['name']}", state="ended", why=why, folder="",
            ended=_iso(now), looked=_iso(now), say=say, ask=ask)
    return f"no longer checking for {item['name']}"


def _finish(store: Store, item: dict, now: datetime) -> str:
    """The end of the time for it, with nothing found."""
    if item["state"] != "on" or item.get("folder") or now < last_call(store, item, now):
        return ""
    if item.get("open"):
        return _over(store, item, "late", item.get("if_none") or f"{item['name']}: nothing after a month.", now,
                     ask=True)
    say = item.get("if_none") or f"{item['name']}: nothing came up, so I've stopped checking."
    if giving_way.paused(now) and _at(item["next"]) <= now:  # "no table came free" would say more than is known
        seen = f" It wasn't there when I last looked, {_day(store, item['looked'], now)}." if _at(item.get("looked")) and not item.get(
            "failures") else ""
        say = f"{item['name']}: I couldn't look at the end, as Claude's limit left no room, and now it's too late.{seen}"
    return _over(store, item, "late", say if _at(item["until"]) - now >= WORTH_SAYING else "", now)


def _tell(store: Store, item: dict, send: Callable[[str], bool], now: datetime) -> str:
    """Sends what there is to say about a check that has ended, once it is a decent hour. Kept until it got through."""
    from .errand_runner import next_step
    from .errand_runner.channel import LiveChannel, headed

    found = item["state"] == "found"
    if item["state"] == "on" or not (found or item.get("say")):
        return ""
    folder = _folder(store, item)
    late = found and (not folder or not (folder / RUN).exists() or now >= _at(item["until"])) or (
        not found and item.get("why") == "late" and not item.get("open")
        and _at(item["until"]) - now < WORTH_SAYING / 2)
    if late:
        _update(store, item["id"], "A repeat check is over", item["state"], state="ended", say="")
        return ""
    if not _awake(store, now, now, QUIET):
        return ""
    channel = LiveChannel(store.root, send=send)
    if found:
        run, result = read_json(folder / RUN, {}) or {}, read_json(folder / RESULT, {}) or {}
        ok = next_step.tell(channel, folder, run, result, None, now)
    elif item.get("why") in WITH_YOU:
        look = {"request": f"See if this can be had: {item['what']}", "context": " ".join(p for p in (
            item.get("context"), "The owner said you may fill in their details to see it." if item["why"] == "details"
            else "") if p), "start_url": item.get("start_url") or "", "name": item["name"]}
        ok = channel.offer(f"🧭 {headed(item['name'], item['say'])}", WITH_YOU[item["why"]], {"look": look},
                           f"check|look|{item['id']}", None, min(now + next_step.OPEN_FOR, _at(item["until"])))
    elif item.get("why") == "failures":
        again = {k: item.get(k) or "" for k in ("what", "name", "context", "start_url", "if_none")}
        again["until"] = "" if item.get("open") else _here(store, _at(item["until"]), now).isoformat(timespec="minutes")
        ok = channel.offer(f"🧭 {headed(item['name'], item['say'])}", KEEP_TRYING, {"check": again},
                           f"check|again|{item['id']}", None, min(now + next_step.OPEN_FOR, _at(item["until"])))
    elif item.get("ask"):
        again = {k: item.get(k) or "" for k in ("what", "name", "context", "start_url", "if_none")}
        ok = channel.offer(f"🧭 {item['say']}", next_step.KEEP_CHECKING, {"check": again},
                           f"check|again|{item['id']}", None, now + next_step.OPEN_FOR)
    else:
        say = headed(item["name"], item["say"]) if item.get("why") in WHY else item["say"]
        ok = channel.say(f"🧭 {say}", None)
    if not ok:
        return ""
    _update(store, item["id"], f"Told about: {item['name']}", item["state"], state="ended", say="")
    if found:
        from .errand_runner.runner import _note

        _note(run, result)
    return f"told about {item['name']}"


def _look(store: Store, item: dict, now: datetime, launcher) -> str:
    """Starts a look at this one, if it is its turn."""
    from .errand_runner import chat, runner

    if giving_way.paused(now):
        return ""
    items = _load(store)
    due = sorted((i for i in _on(items) if not i.get("folder") and _at(i["next"]) <= now),
                 key=lambda i: str(i.get("started") or ""))
    if not due or due[0]["id"] != item["id"] or not _awake(store, now, now):
        return ""
    if any(i.get("folder") for i in _on(items)) or chat.checking(store.root):
        return ""  # one at a time
    if len(chat.running(store.root)) + 1 >= chat.AT_ONCE:
        return ""  # a place stays free for what the owner asks
    started = [s for i in items if (s := _at(i.get("started")))]
    today = _here(store, now, now).date().isoformat()
    used = sum(int(i["looks"].get("n") or 0) for i in items if isinstance(i.get("looks"), dict)
               and i["looks"].get("day") == today)
    if used >= PER_DAY or any(timedelta() <= now - s < SPREAD for s in started):
        return ""
    mine = item["looks"].get("n") if isinstance(item.get("looks"), dict) and item["looks"].get("day") == today else 0
    folder = runner.prepare(
        store.root, f"See if this can be had now: {item['what']}", item.get("context") or "",
        item.get("url") or item.get("start_url") or "", True, now, name=item["name"], look=True, check=item["id"],
        steps=STEPS, minutes=MINUTES, answer_wait=1, owner={}, **chat._whereabouts(store, now))
    # noted first: a look nobody knows of would be started again
    if not _update(store, item["id"], f"Looking for: {item['name']}", folder=folder.name, started=_iso(now),
                   looks={"day": today, "n": int(mine or 0) + 1}):
        shutil.rmtree(folder, ignore_errors=True)
        return ""
    try:
        launcher(folder)
    except Exception as exc:  # noqa: BLE001 - counts as a look that failed
        print(f"a repeat check couldn't be started: {exc}", file=sys.stderr)
        write_json(folder / STATUS, {"state": "done", "outcome": "failed", "ended": _iso(now)})
    return f"a look for {item['name']}"


def _tidy(store: Store, now: datetime) -> None:
    """Takes out the folders of looks that found nothing, but each check's last one, and the checks that ended long
    ago."""
    from .errand_runner import chat

    root = store.root / "errands"
    busy = {i.get("folder") for i in _load(store) if i.get("folder")}
    last: set[str] = set()
    for folder in sorted(root.iterdir(), reverse=True) if root.is_dir() else []:
        run = read_json(folder / RUN, {}) or {}
        if not is_check(run) or folder.name in busy or chat.is_running(folder, now):
            continue
        made = _at(run.get("created"))
        if run["check"] in last or made is None or now - made > KEEP_LOOK:
            shutil.rmtree(folder, ignore_errors=True)
        last.add(run["check"])
    old = _iso(now - KEEP)
    if any(_long_over(i, old) for i in _load(store)):
        with store.locked():
            _save(store, [i for i in _load(store, strict=True) if not _long_over(i, old)], "Old repeat checks are gone")


def _long_over(item: dict, old: str) -> bool:
    return item["state"] == "ended" and str(item.get("ended") or "") < old


# `!forget`

def forgotten(new: bytes, old: bytes | None, gone: Callable[[object], bool]) -> bytes:
    """The file without the checks made in the forgotten stretch; one changed in it gets its old words back. How each
    stands stays as it is, so one that was stopped doesn't start again."""
    def read(data: bytes | None) -> list[dict]:
        try:
            items = json.loads(data or b"[]")
        except ValueError:
            return []
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    before = {i.get("id"): i for i in read(old)}
    kept = []
    for item in read(new):
        was = before.get(item.get("id"))
        if was is None:
            if not gone(item.get("created")):
                kept.append(item)
            continue
        item.update({k: was.get(k) for k in ("what", "context", "until", "open", "times", "created", "url")})
        if gone(item.get("ended")):
            item["say"] = ""
        kept.append(item)
    return (json.dumps(kept, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
