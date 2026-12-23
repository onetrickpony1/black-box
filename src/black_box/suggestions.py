"""Suggestions: things black-box noticed and offers to do, done only once the owner says yes.

A suggestion has an id, the text the owner is shown ("📅 Dentist confirmed for Thu 10:00. Add it to your calendar?
(yes / no)"), an action (one of ACTIONS) with its data, and when it was made, sent and runs out. They live in
``suggestions.json`` in the data folder. Each is sent to the chat once; the chat's Claude answers it with the
`answer_suggestion` tool when the owner says yes or no. One that isn't answered in EXPIRE is dropped, and the same
thing (by its key: kind, date and title; an event at a set time by its time alone) is never suggested twice.

New deadlines and events found in mail are the first source (`from_mail`); other parts of black-box can add their
own with `add`, and their own actions with `register`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time as clock
import uuid
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import taps
from .store import FilingError, Store

log = logging.getLogger(__name__)

FILE = "suggestions.json"
EXPIRE = timedelta(days=7)  # unanswered for this long: dropped
KEEP = timedelta(days=90)  # answered or dropped ones are remembered this long, so nothing is suggested twice
TEXT_CHARS = 1000  # an errand's question (450) with six choices (60 each) fits whole
TOGETHER = timedelta(minutes=10)  # suggestions sent this close together can't be told apart by a bare yes or no
RECENT = timedelta(hours=6)  # one sent this recently and closed since may still be what a bare yes or no means

# "no", then "actually yes": these can be taken up again for RECENT. Starting an errand is safe, as it asks before its own
# final step. A message to a person, an errand's own question and "is that the money?" are over once answered
AGAIN = {"add_reminder", "add_calendar_event", "start_errand", "errand_next", "chase"}

# what each action does on "yes": (store, the suggestion, now, whether the chat has calendar tools) -> result
Handler = Callable[[Store, dict, datetime, bool], dict]
ACTIONS: dict[str, Handler] = {}


def register(action: str, handler: Handler) -> None:
    ACTIONS[action] = handler


# the file

def path(store: Store) -> Path:
    return store.root / FILE


def _load(store: Store, strict: bool = False) -> list[dict]:
    try:
        items = json.loads(path(store).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        if strict:
            raise FilingError(f"{FILE} can't be read ({exc}). Fix or move it; black-box won't overwrite it.") from None
        return []
    if not isinstance(items, list):
        if strict:
            raise FilingError(f"{FILE} should hold a list. Fix or move it; black-box won't overwrite it.")
        return []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str) and isinstance(i.get("key"), str)]


def _save(store: Store, items: list[dict], message: str) -> None:
    file = path(store)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, file)
    store.commit(message)


def _lines(text: str) -> str:
    """The text without stray spaces, its lines kept: a list stays one."""
    return "\n".join(line for raw in text.splitlines() if (line := " ".join(raw.split())))


def _iso(when: datetime) -> str:
    return when.isoformat(timespec="minutes")


def is_open(item: dict, now: datetime) -> bool:
    return item.get("state") == "open" and str(item.get("expires", "")) > _iso(now)


# making, sending and answering

def add(store: Store, action: str, text: str, data: dict, key: str, now: datetime | None = None,
        expires: datetime | None = None, source: str = "", whole: bool = False) -> dict | None:
    """A new suggestion, or None when the same key was suggested before (answered or not). expires defaults to
    EXPIRE from now; pass an earlier time when the thing itself is sooner. whole: the text as it is, uncut."""
    if action not in ACTIONS:
        raise FilingError(f"no such action: {action}")
    now = now or datetime.now()
    key = key.strip().casefold()
    item = {"id": uuid.uuid4().hex[:6], "key": key, "action": action, "text": text if whole else _lines(text)[:TEXT_CHARS],
            "data": data, "source": source, "created": _iso(now), "expires": _iso(min(expires or now + EXPIRE,
                                                                                         now + EXPIRE)),
            "state": "open", "pushed": ""}
    if item["expires"] <= _iso(now):
        return None
    from . import hints  # what their answers taught: some kinds aren't offered any more, others just done

    if (how := hints.taken(store, item)) == "quiet":
        return None
    if how == "auto":
        item.update(state="auto", auto=True)
    with store.locked():
        items = _load(store, strict=True)
        if any(i["key"] == key for i in items):
            return None
        oldest = _iso(now - KEEP)
        items = [i for i in items if str(i.get("created", "")) >= oldest or is_open(i, now)]
        items.append(item)
        _save(store, items, f"Suggestion: {item['text'][:60]}")
    return item


def pending(store: Store, now: datetime | None = None) -> list[dict]:
    """The open suggestions, newest first, as the chat sees them."""
    now = now or datetime.now()
    items = [i for i in _load(store) if is_open(i, now)]
    items.sort(key=lambda i: (str(i.get("pushed") or ""), str(i.get("created"))), reverse=True)
    return [{k: i.get(k) for k in ("id", "text", "action", "data", "created", "pushed", "expires")} for i in items]


def known(store: Store, key: str) -> bool:
    """Whether something with this key was suggested before, answered or not."""
    return any(i["key"] == key.strip().casefold() for i in _load(store))


def withdraw(store: Store, sid: str) -> None:
    """Takes back a suggestion that was never sent, so the same thing can be suggested again."""
    with store.locked():
        items = _load(store, strict=True)
        left = [i for i in items if i["id"] != sid or i.get("pushed")]
        if len(left) < len(items):
            _save(store, left, "Took back a suggestion that couldn't be sent")


def push_new(store: Store, send: Callable[[str], bool], now: datetime | None = None, only: str = "") -> list[str]:
    """Sends each open suggestion not sent yet, oldest first, or just the one with the id `only`. One that couldn't
    be sent goes next time. For the one with that id, `shown` keeps the moment it was really up, for consent.py: leave out
    now, as sending it takes a while."""
    given, now = now, now or datetime.now()
    todo = sorted((i for i in _load(store) if is_open(i, now) and not i.get("pushed") and only in ("", i["id"])),
                  key=lambda i: i["created"])
    sent = []
    for item in todo:
        with taps.offering(item):  # an offer can be answered with a tap
            went = send(item["text"])
        if not went:
            break
        up = given or datetime.now()
        sent.append(item["id"])
        with store.locked():
            items = _load(store, strict=True)
            for i in items:
                if i["id"] == item["id"]:
                    i["pushed"] = _iso(now)
                    if only:
                        i["shown"] = up.isoformat()
            _save(store, items, f"Suggested: {item['text'][:60]}")
    return sent


def _taken_back(item: dict, yes: bool, now: datetime) -> bool:
    """Whether this yes takes back a no of a moment ago, to an offer that still stands."""
    return yes and item.get("state") == "declined" and item.get("action") in AGAIN and str(item.get("expires", "")) > _iso(
        now) and str(item.get("answered") or "") >= _iso(now - RECENT)


def _just_declined(items: list[dict], now: datetime) -> dict:
    """The one a bare "actually yes" takes up again, with nothing open. Never a guess between several."""
    def at(i: dict) -> str:
        return max(str(i.get("pushed") or ""), str(i.get("answered") or ""))

    last = max((i for i in items if not i.get("auto")), key=at, default=None)
    if last is None or not _taken_back(last, True, now):
        raise FilingError("there is no open suggestion")
    since = _iso(datetime.fromisoformat(at(last)) - TOGETHER)
    several = [i for i in items if i.get("state") == "declined" and at(i) >= since]
    if len(several) > 1:
        raise FilingError("they said no to more than one just now: " + "; ".join(f"{i['id']} ({i['text']})" for i in several)
                          + ". Ask the owner which they want after all, then answer with its id.")
    return last


def answer(store: Store, sid: str, yes: bool, now: datetime | None = None, have_calendar: bool = True) -> dict:
    """Does what the suggestion offered (yes) or drops it (no). An empty id means the one sent last. A yes soon after a no
    takes the no back."""
    from . import hints

    now, began = now or datetime.now(), clock.monotonic()
    with store.locked():
        items = _load(store, strict=True)
        live = [i for i in items if is_open(i, now)]
        if sid.strip():
            item = next((i for i in items if i["id"] == sid.strip()), None)
            if item is None:
                raise FilingError(f"no suggestion with id {sid!r}")
            if not is_open(item, now) and not _taken_back(item, yes, now) and item.get("state") != "auto":
                was = item.get("state") if item.get("state") != "open" else "dropped"
                raise FilingError(f"that suggestion was {was} already")
        elif not live:
            if not yes:
                raise FilingError("there is no open suggestion")
            item = _just_declined(items, now)
        else:
            item = max(live, key=lambda i: (str(i.get("pushed") or ""), str(i.get("created"))))
            # an errand waiting on its question is always a candidate: the owner may be answering it, whatever
            # was sent since
            together = [i for i in live if _sent_with(i, item) or i.get("action") == "errand"]
            if len(together) > 1:  # a bare "yes" could mean any of them: never guess
                raise FilingError("these are open together, so a bare yes or no doesn't say which: "
                                  + "; ".join(f"{i['id']} ({i['text']})" for i in together)
                                  + ". Ask the owner which, then answer with its id.")
            later = [i for i in items if not is_open(i, now) and str(i.get("pushed") or "") > str(item.get("pushed")
                     or "") and str(i.get("pushed") or "") >= _iso(now - RECENT)]
            if later:  # the last thing they were asked is over: a late or second yes mustn't fall on an older one
                last = max(later, key=lambda i: str(i.get("pushed")))
                was = last.get("state") if last.get("state") != "open" else "dropped"
                which = f"{last['id']} ({last['text']})" if _taken_back(last, yes, now) else f"({last['text']})"
                raise FilingError(f"the last one sent {which} is {was} already, so a bare yes or no may "
                                  f"mean that rather than the older open one, {item['id']} ({item['text']}). Ask "
                                  "the owner which, then answer with its id.")
        if yes:
            do = hints.put_in if item.get("state") == "auto" else ACTIONS[item["action"]]
            result = do(store, item, now, have_calendar)
        else:
            result = {"done": "Left it."}
        item["state"] = "accepted" if yes else "declined"
        item["answered"] = _iso(now)
        # to the second, and after the sending: what they write meanwhile may still be about this one (consent.py)
        item["closed"] = (now + timedelta(seconds=clock.monotonic() - began)).isoformat()
        _save(store, items, f"Suggestion {'accepted' if yes else 'declined'}: {item['text'][:60]}")
    return {"id": item["id"], "suggestion": item["text"], **result, **hints.answered(store, item, yes, now)}


def settle(store: Store, sid: str, state: str, now: datetime | None = None) -> None:
    """Marks a suggestion answered without running its action, when the answer came another way (an errand's
    question answered with a choice)."""
    now = now or datetime.now()
    with store.locked():
        items = _load(store, strict=True)
        for i in items:
            if i["id"] == sid and i.get("state") == "open":
                i["state"] = state
                i["answered"] = _iso(now)
                i["closed"] = now.isoformat()
                _save(store, items, f"Suggestion {state}: {i['text'][:60]}")
                return


def close_about(store: Store, about: Callable[[dict], bool], now: datetime) -> list[dict]:
    """Drops the open suggestions that `about` says are over: what they offered no longer makes sense."""
    with store.locked():
        items = _load(store)
        gone = [i for i in items if is_open(i, now) and about(i)]
        for i in gone:
            i.update(state="withdrawn", answered=_iso(now), closed=now.isoformat())
        if gone:
            _save(store, items, f"Suggestion no longer needed: {gone[0]['text'][:60]}")
    return gone


def _sent_with(item: dict, latest: dict) -> bool:
    """Whether the suggestion went out within TOGETHER of the latest one, so the owner saw them as one batch."""
    try:
        a, b = datetime.fromisoformat(str(item.get("pushed"))), datetime.fromisoformat(str(latest.get("pushed")))
    except ValueError:
        return item is latest
    return abs(b - a) <= TOGETHER


# actions

def _just_set(rid: str) -> None:
    """So "undo that" right after the yes is about this reminder, as it is after the chat sets one."""
    from . import said

    said.made(rid)


def _add_reminder(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    """data: when (YYYY-MM-DDTHH:MM) and text; or due and what, for a deadline (when is then worked out again)."""
    from .schedule import Schedule

    data = item.get("data") or {}
    here = _owner_now(store, now)  # reminders are set in the owner's time, wherever they are
    when = deadline_reminder(str(data.get("due", "")), here) if data.get("due") else _parse(data.get("when"))
    if when is None or when <= here:
        raise FilingError("too late for that reminder now")
    text = str(data.get("text") or _deadline_text(data))  # by its date: it is read on another day than this one
    made = Schedule(store).remind(_iso(when), text, now=now, until_done=True)
    _just_set(made["id"])
    return {"done": f"Reminder set for {when:%a} {when.day} {when:%b %H:%M}: {made['text']}"}


def _add_calendar_event(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    """data: title, start, end, where. The chat's own Google Calendar tools add it; without them, a reminder."""
    data = item.get("data") or {}
    event = calendar_event(data)
    if have_calendar:
        return {"create_event": event,
                "instruction": ("Add this event now with the Google Calendar tool "
                                "(mcp__claude_ai_Google_Calendar__create_event) in the owner's primary calendar; "
                                "times are the owner's local time. Then confirm in one line. If that tool isn't "
                                "available in this session, set reminder_if_no_calendar with `remind` instead and "
                                "say a reminder was set because the calendar can't be reached from here."),
                "reminder_if_no_calendar": _event_reminder(data, _owner_now(store, now))}
    remind = _event_reminder(data, _owner_now(store, now))
    if remind is None:
        raise FilingError("too late for a reminder about it now")
    from .schedule import Schedule

    made = Schedule(store).remind(remind["when"], remind["text"], now=now)
    _just_set(made["id"])
    return {"done": f"No calendar tools here, so a reminder is set instead, for "
                    f"{(at := datetime.fromisoformat(made['when'])):%a} {at.day} {at:%b %H:%M}: {made['text']}",
            "note": "Tell the owner a reminder was set because the calendar couldn't be reached from here."}


register("add_reminder", _add_reminder)
register("add_calendar_event", _add_calendar_event)


def _owner_now(store: Store, now: datetime) -> datetime:
    """Now as wall-clock time where the owner is: the clock reminders are set on."""
    from . import travel

    return travel.local(now, travel.owner_zone(store.root, now))


def calendar_event(data: dict) -> dict:
    """An event as the calendar tool wants it: start and end local, an hour long when no end is given."""
    start = str(data.get("start", ""))
    end = str(data.get("end", ""))
    all_day = "T" not in start
    if all_day:
        day = date.fromisoformat(start)
        last = date.fromisoformat(end[:10]) if end else day
        end = (max(last, day) + timedelta(days=1)).isoformat()  # the day after: calendars' all-day end
    elif not end or "T" not in end or end <= start:
        end = _iso(datetime.fromisoformat(start) + timedelta(hours=1))
    event = {"summary": data.get("title", ""), "start": start, "end": end, "all_day": all_day}
    if data.get("where"):
        event["location"] = data["where"]
    if data.get("from"):
        event["description"] = f"From an email: {data['from']}"
    if data.get("ref"):
        event["description"] = f"Reference: {data['ref']}. {event.get('description', '')}".strip()
    return event


def _event_reminder(data: dict, now: datetime) -> dict | None:
    start = str(data.get("start", ""))
    if "T" in start:
        when = datetime.fromisoformat(start) - timedelta(hours=1)
    else:
        when = datetime.combine(date.fromisoformat(start), time(8, 0))
    if when <= now:
        return None
    where = f" at {data['where']}" if data.get("where") else ""
    at = f" at {start[11:16]}" if "T" in start else " today"
    return {"when": _iso(when), "text": f"{data.get('title')}{at}{where}" + (
        f", reference {data['ref']}" if data.get("ref") else "")}


def deadline_reminder(due: str, now: datetime) -> datetime | None:
    """Two days before a deadline at 09:00; or the day before (09:00, then 18:00) when that is sooner. None when
    even that has passed."""
    try:
        day = date.fromisoformat(due[:10])
    except ValueError:
        return None
    for when in (datetime.combine(day - timedelta(days=2), time(9, 0)),
                 datetime.combine(day - timedelta(days=1), time(9, 0)),
                 datetime.combine(day - timedelta(days=1), time(18, 0))):
        if when > now:
            return when
    return None


def _deadline_text(data: dict, now: datetime | None = None) -> str:
    return f"{data.get('what') or 'Deadline'}: due {when_text(str(data.get('due')), now)}" + (
        f" ({data['from']})" if data.get("from") else "")


def _parse(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


# from mail

def from_mail(store: Store, records: list[dict], now: datetime | None = None) -> list[dict]:
    """A suggestion for each new deadline (a reminder before it) and each event confirmed by email (in the
    calendar), unless it is past, or was suggested before."""
    from .mail import facts

    now = now or datetime.now()
    made = []
    for fact in facts([r for r in records if not r.get("backfill")]):
        sender = fact["mail"].get("from_name") or fact["mail"].get("from") or ""
        item = None
        if fact["kind"] == "deadline":
            item = _deadline(store, fact, sender, now)
        elif fact["kind"] == "event":
            item = _event(store, fact, sender, now)
        if item:
            made.append(item)
    from . import hints

    return hints.remind_now(store, made, now)


def _key(*parts: str) -> str:
    return "|".join(re.sub(r"\W+", " ", p.casefold()).strip() for p in parts)


def _deadline(store: Store, fact: dict, sender: str, now: datetime) -> dict | None:
    from . import travel

    where = travel.owner_zone(store.root, now)
    here = travel.local(now, where)  # the reminder is at the owner's 09:00 or 18:00, wherever they are
    when = deadline_reminder(fact["due"], here)
    if when is None:
        return None  # past, or too close for a reminder before it
    data = {"due": fact["due"], "what": fact["what"], "from": sender}
    on = when_text(_iso(when), here)
    text = f"📌 {_deadline_text(data, here)}. Remind you {'' if on.startswith(('today', 'tomorrow')) else 'on '}{on}? " \
        "(yes / no)"
    return add(store, "add_reminder", text, data, _key("deadline", fact["due"][:10], fact["what"]), now,
               expires=travel.pc_time(travel.aware(when, where)), source=f"mail:{fact['mail'].get('id', '')}")


def _event(store: Store, fact: dict, sender: str, now: datetime) -> dict | None:
    start = fact["start"]
    starts = datetime.fromisoformat(start) if "T" in start else datetime.combine(date.fromisoformat(start), time())
    if starts <= now if "T" in start else starts.date() < now.date():
        return None
    data = {"title": fact["title"], "start": start, "end": fact.get("end", ""), "where": fact.get("where", ""),
            "from": sender, **({"ref": fact["booking_ref"]} if fact.get("booking_ref") else {})}
    # an appointment at a set time is known by that time alone: its reminder email often names it differently
    titled = _key("event", start[:10], fact["title"])
    if "T" in start and any(i["key"] == titled for i in _load(store)):
        return None  # suggested before under the name it had then
    key = _key("event", start) if "T" in start else titled
    if known(store, key):
        return None  # before the calendar is asked, which takes a while
    from . import trips

    try:
        warning = trips.about_event(store.root, fact, now)
    except Exception:  # the event is still worth offering
        log.exception("an event couldn't be checked against the calendar")
        warning = trips.UNCHECKED
    where = f" at {fact['where']}" if fact.get("where") else ""
    text = (f"📅 {fact['title']} confirmed for {when_text(start, now)}{where}. " + (f"{warning} " if warning else "")
            + "Add it to your calendar? (yes / no)")
    return add(store, "add_calendar_event", text, data, key, now,
               expires=starts if "T" in start else starts + timedelta(days=1),
               source=f"mail:{fact['mail'].get('id', '')}")


FAR = 300  # days: a date this far off could be taken for this year's


def when_text(value: str, now: datetime | None) -> str:
    """"today 10:00", "tomorrow", "Thu 10:00" this week, "Thu 4 Mar 10:00" further off, with the year when that is most of
    a year away; the time only when there is one. Without now always the date, for what is read later."""
    day = date.fromisoformat(value[:10])
    gap = (day - now.date()).days if now else 6
    name = ("today" if gap == 0 else "tomorrow" if gap == 1 else f"{day:%a}" if 0 < gap < 6
            else f"{day:%a} {day.day} {day:%b}" + (f" {day.year}" if gap > FAR else ""))
    return name + (f" {value[11:16]}" if "T" in value else "")
