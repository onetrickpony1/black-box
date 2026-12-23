"""Plans the owner mentions ("meeting Nina at 10 tomorrow"), for their calendar.

black-box can't write to the calendar itself: only the chat's Claude has the Google Calendar tools. So `plan` checks it
against the calendar's kept copy (ahead.py) and the trips, notes it, and hands back exactly what to give the calendar tool: the
primary calendar, no guests, and no notices to anyone. If the calendar can't be reached, the plan becomes a reminder.

``plans.json`` in the data folder has the plans made this way. Questions about the calendar are answered from a copy
that is read once or twice a day, so until the next copy a plan is laid over it (`over`): put in, moved or taken out.
After that only the calendar itself counts, so one that never got there drops out by itself.

A plan's start and end are wall-clock times in its tz: where the owner is, or will be by then. A day alone is all day.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from . import ahead, calendar, travel, trips
from .config import Config, load_config
from .store import FilingError, Store
from .suggestions import FAR

FILE = "plans.json"
KEEP = timedelta(days=60)  # after it was over
LATE = timedelta(minutes=15)  # "I'm meeting Nina now" still counts
TOOL = "mcp__claude_ai_Google_Calendar__"
CLOCK = re.compile(r"\d{1,2}:\d{2}")


# the file

def _load(root: Path, strict: bool = False) -> list[dict]:
    try:
        rows = json.loads((root / FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        if strict:
            raise FilingError(f"{FILE} can't be read ({exc}). Fix or move it; black-box won't overwrite it.") from None
        return []
    good = [p for p in rows if _well_formed(p)] if isinstance(rows, list) else []
    if strict and (not isinstance(rows, list) or len(good) < len(rows)):
        raise FilingError(f"{FILE} has an entry that isn't a plan. Fix or remove it; black-box won't overwrite the file.")
    return good


def _well_formed(p: object) -> bool:
    if not isinstance(p, dict) or not all(isinstance(p.get(k), str) for k in (
            "id", "title", "start", "end", "where", "tz", "state", "changed")):
        return False
    try:
        datetime.fromisoformat(p["changed"])
        return len(p["start"]) == len(p["end"]) and datetime.fromisoformat(p["start"]) <= datetime.fromisoformat(p["end"])
    except ValueError:
        return False


def _save(store: Store, rows: list[dict], message: str, now: datetime) -> None:
    from .errands import _save as write

    write(store.root / FILE, [p for p in rows if _moments(p)[1] > now - KEEP])
    store.commit(message)


# times

def _all_day(p: dict) -> bool:
    return "T" not in p["start"]


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="minutes")


def _moments(p: dict) -> tuple[datetime, datetime]:
    """Its start and end on the computer's clock."""
    start, end = datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"])
    if _all_day(p):
        return start, end + timedelta(days=1)
    where = travel.zone(p["tz"])
    return travel.pc_time(travel.aware(start, where)), travel.pc_time(travel.aware(end, where))


def _event(p: dict) -> dict:
    """The plan as the calendar's copy has its events."""
    start, end = map(_iso, _moments(p))
    if _all_day(p):
        start, end = start[:10], end[:10]  # the day after its last
    return {"start": start, "end": end, "all_day": _all_day(p), "title": p["title"], "where": p["where"],
            "description": "", "calendar": ""}


def _time(text: str, old: str = "") -> str:
    """YYYY-MM-DDTHH:MM, or a day for all day. For a plan that moves, an hour alone keeps its day and a day alone its
    hour."""
    text = text.strip().replace(" ", "T", 1)
    if old and CLOCK.fullmatch(text):
        text = f"{old[:10]}T{text.zfill(5)}"
    elif len(text) == 10 and "T" in old:
        text += old[10:]
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        raise FilingError(f"a time must be YYYY-MM-DDTHH:MM, or YYYY-MM-DD for all day, not {text!r}") from None
    return text if len(text) == 10 else _iso(when.replace(tzinfo=None))


def _end(end: str, start: str, long: timedelta | None) -> str:
    """long: how long it was before it moved."""
    begin = datetime.fromisoformat(start)
    if "T" not in start:
        last = _time(end[:10]) if end.strip() else (begin + (long or timedelta())).date().isoformat()
        return max(last, start)
    if not end.strip():
        return _iso(begin + (long or timedelta(hours=1)))
    stop = datetime.fromisoformat(_time(end, start))
    if stop <= begin and CLOCK.fullmatch(end.strip()):
        stop += timedelta(days=1)  # from 22:00 to 01:00
    return _iso(stop if stop > begin else begin + timedelta(hours=1))


def _zone_then(root: Path, start: str, now: datetime) -> str:
    """The zone the owner means: where they will be by then, as far as is known, else the one they are in."""
    here = travel.owner_zone(root, now)
    if "T" not in start:
        return travel.zone_name(here)
    moment = travel.pc_time(travel.aware(datetime.fromisoformat(start), here))
    if there := trips.at(root, moment, now):
        return there["tz"]
    return travel.zone_name(travel.pc_zone() if trips.at(root, now, now) else here)


def _said(p: dict, here: datetime, zone_now: str) -> str:
    """"Nina, Wed 10:00", with the date when it is further off, and the place when its clock is another one."""
    start = datetime.fromisoformat(p["start"])
    gap = (start.date() - here.date()).days
    day = "today" if gap == 0 else f"{start:%a}" if 0 < gap < 7 else f"{start:%a} {start.day} {start:%b}"
    day += f" {start.year}" if gap > FAR else ""
    other = "" if _all_day(p) or p["tz"] == zone_now else f" ({travel.place_of(p['tz'])} time)"
    return f"{p['title']}, {day}" + ("" if _all_day(p) else f" {start:%H:%M}") + other


# over the calendar's copy

def over(root: Path, events: list[dict], read: datetime, first: date, last: date) -> list[dict]:
    """Events read from the calendar at `read`, with what was planned, moved or called off since."""
    try:
        since = [p for p in _load(root) if datetime.fromisoformat(p["changed"]) > read]
        gone = {(calendar._plain(w["title"]), w["start"]) for p in since for w in p.get("was") or []}
        new = [_event(p) for p in since if p["state"] == "on"]
    except (KeyError, TypeError, ValueError):
        return events
    if not since:
        return events
    kept = [e for e in events if (calendar._plain(e["title"]), e["start"]) not in gone]
    kept += [e for e in new if calendar._overlaps(e, first, last)]
    return sorted(kept, key=lambda e: (e["start"][:10], not e["all_day"], e["start"]))


def _around(root: Path, cfg: Config, p: dict, now: datetime) -> list[dict] | None:
    """The calendar around a plan, without asking Claude: None when that part of it isn't kept."""
    start, end = _moments(p)
    first, last = start.date(), max(start, end - timedelta(minutes=1)).date()
    try:
        known = ahead.at_once(cfg, first, last, now, root)
    except calendar.Unread:
        return None
    return None if known["missing"] else known["events"]


def _clashes(events: list[dict], p: dict) -> list[dict]:
    if _all_day(p):
        return []
    start, end = map(_iso, _moments(p))
    return [e for e in events if not e["all_day"] and e["start"] < end and (e["end"] > start or e["start"] == start)]


def _there_already(events: list[dict], p: dict) -> bool:
    """Whether the calendar has it: Gmail puts some there itself, and the owner may say a thing twice."""
    from .said import telling

    mine = _event(p)
    return any(e["start"] == mine["start"] and e["all_day"] == mine["all_day"] and (
        calendar._plain(e["title"]) == calendar._plain(p["title"]) or telling(e["title"]) & telling(p["title"]))
        for e in events)


def _away(root: Path, p: dict, now: datetime) -> str:
    """"You'll be in Rome until Thu 4 Mar." when that is in the way. What they plan in the place they are in now is taken
    to be there, unless they say otherwise."""
    start = _moments(p)[0]
    span = trips.on(root, start.date(), now) if _all_day(p) else trips.at(root, start, now)
    if span is None or trips.ONLINE.search(f"{p['where']} {p['title']}"):
        return ""
    if p["where"] and trips._in(p["where"], span):
        return ""
    if span["from"] <= now and not (p["where"].casefold() in travel.HOME_WORDS or travel._fact_zone("", p["where"])):
        return ""
    return trips._upper(trips.away_text(span, now)) + "."


# what the chat's tool does

def plan(store: Store, title: str = "", start: str = "", end: str = "", where: str = "", change: str = "",
         off: bool = False, calendar_tool: bool = True, now: datetime | None = None) -> dict:
    """A new plan; or with change (its id or a few words of it) one made this way that moves, is reworded or is off.
    calendar_tool: False when the chat's calendar tools aren't there or refused what this last handed back."""
    from .redact import redact

    now = now or datetime.now()
    title, where = redact(" ".join(title.split())), redact(" ".join(where.split()))
    if change.strip():
        return _change(store, change, title, start, end, where, off, calendar_tool, now)
    if off:
        raise FilingError("say which plan is off: change, with a few words of it")
    if not title or not start.strip():
        raise FilingError("a plan needs a title and a start")
    begin = _time(start)
    p = {"id": uuid.uuid4().hex[:6], "title": title, "start": begin, "end": _end(end, begin, None), "where": where,
         "tz": _zone_then(store.root, begin, now), "state": "on", "created": now.isoformat(), "changed": now.isoformat(),
         "was": [], "before": {"op": "add"}}
    _not_past(store, p, now)
    events = _around(store.root, load_config(), p, now)
    if events and _there_already(events, p):
        return {"say": f"It's in your calendar already: {_text(store, p, now)}."}
    with store.locked():
        rows = _load(store.root, strict=True)
        rows.append(p)
        out = {} if calendar_tool else _refused(store, p, now)
        _save(store, rows, f"Planned: {title[:60]}", now)
    if out:
        return out
    return {"create_event": _google(p), "do": (
        f"Call {TOOL}create_event now with exactly these fields: no attendees, no other calendar. Then say `say` and "
        f"nothing more. {_if_refused(p)}"), "say": _line("In your calendar", store, p, events, now), "id": p["id"]}


def _change(store: Store, words: str, title: str, start: str, end: str, where: str, off: bool, calendar_tool: bool,
            now: datetime) -> dict:
    with store.locked():
        rows = _load(store.root, strict=True)
        p = _find(rows, words, store, now, refused=not calendar_tool)
        if not (off or title or start.strip() or end.strip() or where):
            if calendar_tool:
                raise FilingError("say what changes: off, or the new start, end, title or where")
            out = _refused(store, p, now)
            _save(store, rows, f"Not in the calendar: {p['title'][:60]}", now)
            return out
        was = {k: p[k] for k in ("title", "start", "end", "where", "tz", "state")}
        if not off:
            long = datetime.fromisoformat(p["end"]) - datetime.fromisoformat(p["start"])
            begin = _time(start, p["start"]) if start.strip() else p["start"]
            new = {"title": title or p["title"], "where": where or p["where"], "start": begin,
                   "end": _end(end, begin, long), "tz": _zone_then(store.root, begin, now) if start.strip() else p["tz"]}
            if start.strip():
                _not_past(store, {**p, **new}, now)
        old = _event(p)
        _drop_reminder(store, p, now)
        p["before"] = {**was, "op": "off" if off else "move"}
        p["changed"] = now.isoformat()
        if off:
            p["state"] = "off"
        else:
            p.update(new)
        if was["state"] == "reminder":  # it never was in the calendar
            out = {"say": f"Off: {_text(store, p, now)}."} if off else _remind(store, p, now, "Reminder moved")
            p["before"] = None
        else:
            p["was"] = [*(p.get("was") or []), {"title": old["title"], "start": old["start"]}]
            out = {} if calendar_tool else _refused(store, p, now)
        _save(store, rows, f"{'Off' if off else 'Changed'}: {p['title'][:60]}", now)
    if out:
        return out
    which = (f"eventId is the id create_event gave for it. If you no longer have that, find it with {TOOL}list_events in "
             f"the primary calendar: \"{was['title']}\" at {was['start']}, and no other event.")
    if off:
        return {"delete_event": {"eventId": "", "notificationLevel": "NONE"},
                "do": f"Call {TOOL}delete_event now. {which} Then say `say` and nothing more. {_if_refused(p)}",
                "say": f"Taken out of your calendar: {_text(store, p, now)}.", "id": p["id"]}
    events = _around(store.root, load_config(), p, now)
    return {"update_event": {"eventId": "", **_google(p)},
            "do": f"Call {TOOL}update_event now with exactly these fields. {which} Then say `say` and nothing more. "
                  f"{_if_refused(p)}",
            "say": _line("In your calendar", store, p, events, now), "id": p["id"]}


def _if_refused(p: dict) -> str:
    return (f"If that tool isn't there, or it is refused or fails, don't try another way: call plan with "
            f"change=\"{p['id']}\" and calendar_tool=false, and say what that gives instead.")


def _google(p: dict) -> dict:
    """The plan in the calendar tool's own words."""
    end = p["end"] if not _all_day(p) else (date.fromisoformat(p["end"]) + timedelta(days=1)).isoformat()
    full = (lambda t: f"{t}T00:00:00" if _all_day(p) else f"{t}:00")
    return {"summary": p["title"], "startTime": full(p["start"]), "endTime": full(end), "timeZone": p["tz"],
            **({"allDay": True} if _all_day(p) else {}), **({"location": p["where"]} if p["where"] else {}),
            "notificationLevel": "NONE"}


def _not_past(store: Store, p: dict, now: datetime) -> None:
    here = travel.local(now, travel.owner_zone(store.root, now))
    if _moments(p)[0] < now - LATE if not _all_day(p) else p["end"] < here.date().isoformat():
        raise FilingError(f"{p['start'].replace('T', ' ')} has passed (it is now {here:%a %Y-%m-%d %H:%M}): take the next "
                          "time that fits what they said, or if it is about something that was, file it as a note")


def _text(store: Store, p: dict, now: datetime) -> str:
    zone = travel.owner_zone(store.root, now)
    return _said(p, travel.local(now, zone), travel.zone_name(zone))


def _line(head: str, store: Store, p: dict, events: list[dict] | None, now: datetime) -> str:
    """"In your calendar: Nina, Wed 10:00. It overlaps Dentist at 10:30." """
    mine = _event(p)
    clashes = [e for e in _clashes(events or [], p) if (e["title"], e["start"]) != (mine["title"], mine["start"])]
    out = [f"{head}: {_text(store, p, now)}."]
    if clashes:
        zone = travel.zone(p["tz"])
        out.append("It overlaps " + " and ".join(
            f"{e['title']} at {travel.local(datetime.fromisoformat(e['start']), zone):%H:%M}" for e in clashes[:2]) + ".")
    if away := _away(store.root, p, now):
        out.append(away)
    return " ".join(out)


def _find(rows: list[dict], words: str, store: Store, now: datetime, refused: bool = False) -> dict:
    from .said import telling, words as split

    if p := next((p for p in rows if p["id"] == words.strip()), None):
        if p["state"] == "off" and not refused:
            raise FilingError("that plan is off already: for a new one, give title and start without change")
        return p
    could = [p for p in rows if (p["state"] in ("on", "reminder") or refused and p.get("before"))
             and _moments(p)[1] > now - timedelta(days=1)]
    want = telling(words) or split(words)
    fits = [p for p in could if want & split(f"{p['title']} {p['where']}")]
    if len(fits) == 1:
        return fits[0]
    listed = "; ".join(f"{p['id']} ({_text(store, p, now)})" for p in fits or could) or "none"
    if fits:
        raise FilingError(f"more than one fits: {listed}. Ask the owner which in one line, unless what they said tells, then "
                          "give its id")
    raise FilingError(f"no plan made with this tool fits {words!r}. There is: {listed}. If one of those is meant, give its "
                      "id. An event that came into their calendar another way can have guests, so don't change it: say it "
                      "is one they have to change in Google Calendar themselves")


# without the calendar

def _drop_reminder(store: Store, p: dict, now: datetime) -> None:
    from .schedule import Schedule

    if rid := p.pop("reminder", ""):
        try:
            Schedule(store).cancel(rid, now=now)
        except FilingError:
            pass  # it went off, or they cancelled it


def _remind(store: Store, p: dict, now: datetime, head: str) -> dict:
    """A reminder an hour before, or in the morning of an all-day one."""
    from .schedule import Schedule

    owner = travel.owner_zone(store.root, now)
    start = datetime.fromisoformat(p["start"])
    # all day: at 08:00 on the clock they are on
    begins = travel.local(_moments(p)[0], owner) if not _all_day(p) else start.replace(hour=8)
    here = travel.local(now, owner)
    at = next((t for m in ((60, 15, 0) if not _all_day(p) else (0,)) if (t := begins - timedelta(minutes=m)) > here), None)
    if at is None:
        return {"say": f"I couldn't put it in your calendar, and it's too close for a reminder: {_text(store, p, now)}."}
    text = p["title"] + (" today" if _all_day(p) else f" at {start:%H:%M}") + (f" ({p['where']})" if p["where"] else "")
    p["reminder"] = Schedule(store).remind(_iso(at), text, now=now)["id"]
    zone = travel.zone_name(owner)
    return {"say": f"{head}: {_said(p, here, zone)}. I'll remind you at {at:%H:%M}"
                   + (f" on {at:%a} {at.day} {at:%b}" if at.date() != start.date() else "") + "."}


def _refused(store: Store, p: dict, now: datetime) -> dict:
    """The calendar tool didn't do what was handed back last: the calendar is as it was before."""
    if p["state"] == "reminder":
        return {"say": f"It's a reminder, not in your calendar: {_text(store, p, now)}."}
    before, p["before"] = p.get("before"), None
    if not before:
        raise FilingError("nothing about that plan is waiting for the calendar")
    if before["op"] == "add":
        p["state"] = "reminder"
        return _remind(store, p, now, "I couldn't reach your calendar, so it's a reminder")
    was = {k: v for k, v in before.items() if k != "op"}
    if before["op"] == "off":
        p.update(was)
        p["was"] = p["was"][:-1]
        return {"say": f"I couldn't take it out of your calendar: {_text(store, p, now)} is still in it."}
    out = _remind(store, p, now, "I couldn't change it in your calendar, so that has the old one. It's now")
    p.update(was)
    p["was"] = p["was"][:-1]
    return out


# !forget

def forget(was: str, text: str) -> str:
    """The plans as they were before, without those called off since."""
    try:
        now = {p["id"]: p for p in json.loads(text)}
        kept = [p for p in json.loads(was) if now.get(p["id"], {}).get("state", "off") != "off"]
    except (ValueError, KeyError, TypeError, AttributeError):
        kept = []
    return json.dumps(kept, indent=2, ensure_ascii=False) + "\n"


def put_in_since(text: str, start: datetime, since) -> bool:
    """Whether the calendar was given something in that time: it still has it."""
    try:
        return any(p["state"] == "on" and since(p["changed"], start) for p in json.loads(text))
    except (ValueError, KeyError, TypeError):
        return False
