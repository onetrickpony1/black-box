"""The evening: what the check-in asks about the day that was, and what it says about tomorrow morning.

"How was today?" with nothing to hold on to is homework, so it names one or two things of the day: something with a person
the owner has a note about, an exam, a plan they told the chat. Never anything from the mail, nothing that is still going on,
and nothing they'd rather not see on a locked phone (PRIVATE). When they have told most of the day already it only asks
whether there is more.

Tomorrow is said when it starts before the morning brief or soon after it, and for a journey or an exam: in the evening there
is still time to set an alarm. What comes every day or every week isn't news. The brief leaves an early start to this line,
except a journey, which is worth knowing a day ahead; that one is said here as a time to set the alarm for.

The calendar is read from its kept copy (ahead.py), so none of this takes a Claude run.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import ahead, brief, calendar, diarist, mentions, people, travel
from .schedule import Schedule, _clock, runs_on
from .store import Store, plural

log = logging.getLogger(__name__)

TOLD_ENOUGH = "🌙 Anything to add about today?"
HOURS_ONLY = "🌙 Still up for your hours today?"
ALONE = "evening.tomorrow"  # in tick.json: the day it last looked whether to say tomorrow by itself
KEY = "tomorrow:"  # what the line about tomorrow is left out by
EARLY = "early:"  # what the brief knew that morning about the next day, in mentions.json
AFTER_BRIEF = timedelta(minutes=90)
NIGHT = 4  # before this hour it is still tonight
FROM = time(16)  # a check-in set to an earlier hour isn't the evening
AROUND = timedelta(days=14)  # how far each way the same thing makes it a habit
LONG = 25  # words that tell of a day by themselves
NUMBERS = ("", "a", "two", "three", "four", "five")

JOURNEY = re.compile(r"(?i)\b(?:flights?|fly(?:ing)?|ferry|eurostar|airport|boarding|vlucht|trein|veerboot|"
                     r"(?:train|bus|coach)(?= (?:to|from|home|back)\b))\b|^train$")
PRIVATE = re.compile(r"(?i)\b(?:doctors?|dr|gp|clinic\w*|hospitals?|surgery|operation|therap\w*|psych\w*|counsel\w*|"
                     r"dentist|scan|mri|blood|test results|treatment|funerals?|burial|memorial|wake|lawyers?|solicitor|court|"
                     r"police|divorce|huisarts|tandarts|ziekenhuis|begrafenis|uitvaart)\b")
PASTIME = re.compile(r"(?i)^(?:lunch|dinner|breakfast|brunch|coffee|drinks?|tea|call|walk|visit|party|meeting|movie|film|"
                     r"cinema|gym|padel|tennis|football|run|study|studying)\b")
EXAM = re.compile(r"(?i)\b(?:exam|resit|retake|midterm|quiz|test|viva|presentation|tentamen|toets)$")


# the calendar

def _events(store: Store, day: date, now: datetime) -> list[dict] | None:
    """The calendar two weeks either side of a day, on the owner's clock, or None when that day isn't known."""
    from .config import load_config

    owner = travel.owner_zone(store.root, now)
    try:
        known = ahead.at_once(load_config(), day - AROUND, day + AROUND, now, store.root)
    except Exception as exc:  # noqa: BLE001 - the evening goes on without the calendar
        log.warning("the calendar couldn't be read for the evening: %s", type(exc).__name__)
        return None
    if any(a <= day <= b for a, b in known["missing"]):
        return None
    return known["events"] if travel.same(owner, travel.pc_zone()) else [
        travel.event_time(e, owner) for e in known["events"]]


def _habit(e: dict, events: list[dict]) -> bool:
    """Whether it comes back: at this hour of this weekday, on many days, or, for a lecture, at all."""
    name, start = mentions.plain(e["title"]) or e["title"], e["start"]
    same = [x["start"] for x in events if (mentions.plain(x["title"]) or x["title"]) == name and x["start"] != start]
    day = date.fromisoformat(start[:10])
    week = {(day + timedelta(days=n)).isoformat() + start[10:] for n in (-14, -7, 7, 14)}
    return calendar.is_class(e) and bool(same) or bool(week & set(same)) or _daily(e, events)


def _daily(e: dict, events: list[dict]) -> bool:
    day = date.fromisoformat(e["start"][:10])
    return len({x["start"][:10] for x in events if x["title"] == e["title"]
                and abs((date.fromisoformat(x["start"][:10]) - day).days) < 7}) >= brief.ROUTINE


# tomorrow

@dataclass
class Start:
    at: datetime  # on the owner's clock
    words: str
    told: bool = False  # the brief said it this morning
    timed: bool = True


def leaves_early(store: Store, e: dict) -> bool:
    """For the brief: whether something early tomorrow can wait for this evening's line."""
    return not JOURNEY.search(e["title"]) and not mentions.is_out(store, KEY)


def noted(e: dict, told: bool) -> tuple[str, dict]:
    """What the brief keeps of something early tomorrow: the evening has it even when the calendar can't be read then."""
    return EARLY + brief._event_key(e), {"day": e["start"][:10], "start": e["start"], "words": _words(e), "told": told}


def _words(e: dict) -> str:
    title = brief.calendar_title({**e, "all_day": True}) if calendar.is_deadline(e) else e["title"]
    where = brief._place(e["where"])
    return brief._brief(title) + ("" if e["all_day"] else f" {e['start'][11:16]}") + (f", {where}" if where else "")


def _starts(store: Store, schedule: Schedule, now: datetime) -> list[Start]:
    """What there is tomorrow that is worth knowing tonight, soonest first."""
    from .said import telling

    here = travel.local(now, travel.owner_zone(store.root, now))
    day = here.date() + timedelta(days=1)
    first = datetime.combine(day, time(*(_clock(schedule.jobs()["brief"]["at"]) or (9, 0))))
    state = mentions.read(store)
    briefed = schedule._brief_today(now) == "said"
    out: list[Start] = []

    flights = [f for f in travel.bookings(store.root, now)[0]
               if f["departs"][:10] == day.isoformat() and f["departs"][11:16] < "12:00"]
    booked = [f["flight"].casefold() for f in flights]
    for f in flights[:1]:  # the others are changes of planes
        route = f" {f['from']} to {f['to']}" if f["from"] and f["to"] else ""
        out.append(Start(datetime.fromisoformat(f["departs"]).replace(tzinfo=None),
                         f"{f['flight']}{route} {f['departs'][11:16]}", briefed))

    events = _events(store, day, now)
    kept = [v for k, v in state["said"].items() if k.startswith(EARLY) and v.get("day") == day.isoformat()]
    if events is None:
        out += [Start(datetime.fromisoformat(v["start"]), str(v["words"]), bool(v.get("told"))) for v in kept]
    told = {v["start"] + str(v["words"]) for v in kept if v.get("told")}
    for e in events or []:
        if e["start"][:10] != day.isoformat() or people.is_birthday_event(e) or calendar.is_holiday(e) \
                or brief._event_key(e) in state["left_out"] or brief._is_journey(e, booked):
            continue
        due = calendar.is_deadline(e)
        at = datetime.fromisoformat(e["start"][:16])
        if e["all_day"]:
            if due:
                out.append(Start(datetime.combine(day, time.max), _words(e), timed=False))
            continue
        journey = bool(JOURNEY.search(e["title"])) and at.hour < 12
        if not due and (_habit(e, events) or not journey and (at > first + AFTER_BRIEF or at.hour < NIGHT)):
            continue
        out.append(Start(at, _words(e), e["start"] + _words(e) in told))
    # what they asked to be reminded of before the brief: not what comes back, nor what is only still to do
    for r in schedule.reminders():
        at = schedule.local_when(r, now)
        if at.date() != day or not NIGHT <= at.hour or at >= first or r.get("repeat") or r.get("until_done") or r.get("person"):
            continue
        text = brief._brief(r["text"])
        if any(telling(text) & telling(s.words) for s in out):
            continue
        out.append(Start(at, f"{at:%H:%M} {text}" if re.search(r"\d", text) else f"{text} {at:%H:%M}"))
    return sorted(out, key=lambda s: s.at)


def tomorrow(store: Store, schedule: Schedule, now: datetime, alone: bool = False) -> str:
    """"Tomorrow starts early: Statistics exam 09:00, room C1.04.", or "". alone: with no check-in around it, only for what
    starts before the brief comes."""
    if mentions.is_out(store, KEY):
        return ""
    starts = _starts(store, schedule, now)
    here = travel.local(now, travel.owner_zone(store.root, now))
    first = datetime.combine(here.date() + timedelta(days=1), time(*(_clock(schedule.jobs()["brief"]["at"]) or (9, 0))))
    if alone:
        starts = [s for s in starts if s.at < first]
    if not starts:
        return ""
    lead = starts[0]
    head = "Tonight" if lead.at.hour < NIGHT else "Time to set an alarm" if lead.told and lead.at <= first else \
        "Tomorrow starts early" if lead.at <= first else "Tomorrow morning" if lead.at.hour < 12 else "Tomorrow"
    return f"{head}: {', then '.join(s.words.rstrip('.') for s in starts[:2])}."


def _time(schedule: Schedule) -> tuple[time, bool]:
    """When the evening is, and whether the check-in comes then."""
    at = time(*(_clock(schedule.jobs()["checkin"]["at"]) or (20, 0)))
    return (at, True) if at >= FROM else (time(20), False)


def tick(store: Store, schedule: Schedule, send: Callable[[str], bool], now: datetime) -> list[str]:
    """From the minute tick: tomorrow's line by itself, at the check-in's time, on an evening without a check-in."""
    here = travel.local(now, travel.owner_zone(store.root, now))
    at, with_checkin = _time(schedule)
    today = here.date().isoformat()
    if here.time() < at or schedule._ran().get(ALONE) == today:
        return []
    entry = schedule.jobs()["checkin"]
    if with_checkin and not entry.get("off") and today not in (entry.get("skip") or []) and runs_on(entry["days"], here.date()):
        return []
    text = tomorrow(store, schedule, now, alone=True)
    if text and not send(f"🌅 {text}"):
        return []  # wrong-number is down: again next minute
    schedule._note({ALONE: today})
    return ["what starts early tomorrow"] if text else []


def with_tomorrow(store: Store, schedule: Schedule, text: str, now: datetime) -> str:
    """The check-in with tomorrow's line under it."""
    if not _time(schedule)[1]:
        return text
    line = tomorrow(store, schedule, now)
    return f"{text}\n{line}" if line else text


def things(store: Store) -> dict[str, str]:
    """For "stop telling me about tomorrow"."""
    return {KEY: "the evening line about what starts early tomorrow"}


# today

def question(store: Store, now: datetime) -> str:
    """The first line of the check-in."""
    have = told(store, now)
    if have:
        return f"{TOLD_ENOUGH} I have {have}."
    named = hooks(store, now)
    return f"{brief.CHECKIN.partition('?')[0]}? {named}." if named else brief.CHECKIN


def hooks(store: Store, now: datetime) -> str:
    """"Lunch with Nina, and the Statistics exam", from today's calendar, or ""."""
    from . import plans

    here = travel.local(now, travel.owner_zone(store.root, now))
    today = here.date().isoformat()
    events = _events(store, here.date(), now) or []
    out = mentions.read(store)["left_out"]
    known = [(p, _called(p)) for p in people.load(store)]
    planned = {(calendar._plain(p["title"]), plans._event(p)["start"]) for p in plans._load(store.root) if p["state"] == "on"}
    owner = travel.owner_zone(store.root, now)
    planned = {(title, travel.event_time({"start": s, "end": s, "all_day": len(s) == 10}, owner)["start"]) for title, s in planned}
    found: list[tuple[int, str, str]] = []
    for e in events:
        if e["all_day"] or e["start"][:10] != today or e["end"][:16] > here.isoformat(timespec="minutes") \
                or PRIVATE.search(f"{e['title']} {e['where']}") or people.is_birthday_event(e) or brief._event_key(e) in out:
            continue
        exam = calendar.is_deadline(e)
        if not exam and (calendar.is_class(e) or _daily(e, events)):
            continue  # the stand-up with Sam of every morning
        someone = [p for p, names in known if any(n.search(e["title"]) for n in names)]
        if someone and _theirs(e, known):
            continue
        if not exam and not someone and (calendar._plain(e["title"]), e["start"]) not in planned:
            continue
        title = brief._brief(brief.calendar_title({**e, "all_day": True}) if exam else e["title"], 40)
        found.append((0 if exam else 1 if someone else 2, e["start"], title))
    # an exam counts most, then people. It is named last: "Lunch with Nina, and the Statistics exam"
    best = sorted(sorted(found)[:2], key=lambda f: (f[0] == 0, f[1]))
    words = list(dict.fromkeys(f"the {t}" if EXAM.search(t) and not re.match(r"(?i)the |my ", t) else t for _, _, t in best))
    words[1:] = [w[:1].lower() + w[1:] if PASTIME.match(w) else w for w in words[1:]]
    text = ", and ".join(words)
    return text[:1].upper() + text[1:]


def _called(p: people.Person) -> list[re.Pattern]:
    """The names a person goes by, as they are written: "Will" is a person, "will" isn't."""
    parts = p.title.split()
    names = [*p.names, *(parts[:1] if len(parts) == 2 and len(parts[0]) > 2 else [])]
    return [re.compile(r"(?<!\w)" + re.escape(n.strip()) + r"(?!\w)") for n in names if n.strip()[:1].isupper()]


def _theirs(e: dict, known: list) -> bool:
    """Whether it is only in the calendar of somebody else."""
    names = [str(c) for c in e.get("calendars") or [] if c]
    return bool(names) and all(any(n.search(c) for _, patterns in known for n in patterns) for c in names)


def told(store: Store, now: datetime) -> str:
    """What the owner has told of today already, "what you said about Nina and two receipts", or "" when that isn't enough
    to call the day told."""
    here = travel.local(now, travel.owner_zone(store.root, now))
    start = travel.pc_time(travel.aware(datetime.combine(here.date(), time(NIGHT)), travel.owner_zone(store.root, now)))
    if here.hour < NIGHT:
        return ""
    texts = [t for p, at in _kept(store, start, now) if (t := diarist._message_text(p))]
    notes, receipts = _filed(store, start, now)
    # a message kept and a note made of it are one thing told
    if not (texts or notes) or max(len(texts), len(notes)) + receipts < 2 and sum(len(t.split()) for t in texts) < LONG:
        return ""
    names = [n for n in notes if not PRIVATE.search(n)]
    parts = [f"what you said about {' and '.join(names[:2])}"] if names else ["what you told me"]
    if receipts:
        parts.append(f"{NUMBERS[receipts]} {'receipt' if receipts == 1 else 'receipts'}" if receipts < len(NUMBERS)
                     else plural(receipts, "receipt"))
    return " and ".join(parts) if len(names) < 2 or len(parts) < 2 else ", and ".join(parts)


def _kept(store: Store, start: datetime, until: datetime) -> list:
    days = {start.date(), until.date()}
    found = [(p, datetime.combine(d, diarist._stamp(p))) for d in sorted(days) for p in diarist._inbox(store, d)]
    return [(p, at) for p, at in found if start <= at < until]


def _filed(store: Store, start: datetime, until: datetime) -> tuple[list[str], int]:
    """The titles of the notes written since, and how many receipts the owner gave: those found in the mail don't count."""
    from . import mailreceipts
    from .store import read_front_matter

    since, to = (at.astimezone().isoformat() for at in (start, until))
    lines = store._git("log", "--reverse", f"--since={since}", f"--until={to}", "--format=%s", check=False).stdout.splitlines()
    notes = []
    for line in lines:
        if not (m := re.fullmatch(r"(?:Started|Added to) ((?:people|things|places|projects)/[^/]+\.md)", line)):
            continue
        try:
            text = (store.root / m[1]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # taken back since
        title = str(read_front_matter(text)[0].get("title") or "")
        if title and title not in notes:
            notes.append(title)
    by_mail = sum(r.get("state") == "filed" and start.isoformat() <= str(r.get("at")) < until.isoformat()
                  for r in mailreceipts.entries(store.root))
    return notes, max(0, sum(line.startswith("Filed receipt: ") for line in lines) - by_mail)
