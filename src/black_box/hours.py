"""The hours of a job or an internship: asked for in the evening check-in, added up each week, and put on a sheet to sign.

Everything about the job is a setting (`set_up`): its period, the hours in all, the hours a week, the working days, how
many hours need a description, and how much must be on a set assignment. The check-in asks for the hours on working days,
in the same message; a day without an answer is asked about once more, once its week is over, and never guessed.

``hours.json`` in the data folder has each job with its days: hours, what was done, and how many of the hours were on the
assignment (None: not said). Public holidays come from the calendar's own holiday calendar of the country they work in, and
are noted in the job when seen, as the calendar's copy moves on. They don't count as hours, so they are made up later. All
days are the owner's, on the clock where they are.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta

from . import ahead, calendar, mentions, travel
from .config import load_config
from .schedule import DAYS, parse_days, runs_on
from .store import FilingError, Store, plural, slug

FILE = "hours.json"
NIGHT = 4  # before this hour a reply is still about the day before (as in diarist.LATE_REPLY_HOUR)
MISSED = timedelta(days=9)  # a day without an answer is asked about again within this, at the check-in
SLACK = 0.5  # hours: less than this is neither behind nor ahead
SHARE_FROM = 0.1  # of all hours done before the share on the assignment says anything


# the file

def _load(store: Store, strict: bool = False) -> list[dict]:
    try:
        jobs = json.loads((store.root / FILE).read_text(encoding="utf-8"))["jobs"]
        if not isinstance(jobs, list) or not all(_well_formed(j) for j in jobs):
            raise ValueError("a job in it isn't complete")
        return jobs
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if strict:
            raise FilingError(f"{FILE} can't be read ({exc}). Fix or move it; black-box won't overwrite it.") from None
        return []


def _well_formed(j: object) -> bool:
    try:
        ok = _day(j["start"]) <= _day(j["end"]) and j["total"] > 0 and isinstance(j["name"], str) and all(
            w["hours"] >= 0 and _day(w["from"]) for w in j["weekly"]) and j["weekly"]
        return bool(ok and parse_days(j["days"]) and all(_day(d) and float(e["hours"]) >= 0 for d, e in j["log"].items())
                    and all(map(_day, j["holidays"])) and isinstance(j["asked_again"], list) and isinstance(j["told"], list))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _save(store: Store, jobs: list[dict], message: str) -> None:
    from .errands import _save as write

    write(store.root / FILE, {"jobs": jobs})
    store.commit(message)


def _day(text: str) -> date:
    return date.fromisoformat(text)


def _today(store: Store, now: datetime) -> date:
    return travel.local(now, travel.owner_zone(store.root, now)).date()


def _pick(jobs: list[dict], name: str, day: date) -> dict:
    """The job that is meant: the one named, else the only one going on that day, else the last one."""
    if not jobs:
        raise FilingError("no hours are kept yet: set_hours starts it, with the period and the hours in all")
    if name.strip():
        want = calendar._plain(name)
        fits = [j for j in jobs if want in calendar._plain(j["name"]) or calendar._plain(j["name"]) in want]
        if len(fits) != 1:
            raise FilingError(f"which job? There is: {', '.join(j['name'] for j in jobs)}")
        return fits[0]
    on = [j for j in jobs if _day(j["start"]) <= day <= _day(j["end"])]
    if len(on) > 1:
        raise FilingError(f"which job? Going on then: {', '.join(j['name'] for j in on)}. Ask the owner in one line, unless "
                          "what they said tells")
    return on[0] if on else max(jobs, key=lambda j: j["end"])


# the plan

def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_number(j: dict, day: date) -> int:
    return (_monday(day) - _monday(_day(j["start"]))).days // 7 + 1


def _planned(j: dict, day: date) -> bool:
    """A working day in the period, a public holiday or not."""
    return _day(j["start"]) <= day <= _day(j["end"]) and runs_on(j["days"], day)


def works(j: dict, day: date) -> bool:
    return _planned(j, day) and day.isoformat() not in j["holidays"]


def _weekly(j: dict, day: date) -> float:
    """The hours a week that hold on a day."""
    since = [w for w in j["weekly"] if _day(w["from"]) <= day]
    return max(since, key=lambda w: w["from"])["hours"] if since else j["weekly"][0]["hours"]


def _expected(j: dict, until: date) -> float:
    """What the hours a week come to by the end of a day. A holiday's hours are in it: they are still to be made."""
    in_week = sum(runs_on(j["days"], date(2024, 1, 1) + timedelta(days=n)) for n in range(7))
    day, out = _day(j["start"]), 0.0
    while day <= min(until, _day(j["end"])):
        out += _weekly(j, day) / in_week if runs_on(j["days"], day) else 0
        day += timedelta(days=1)
    return min(out, j["total"])


def _done(j: dict, first: date | None = None, last: date | None = None) -> float:
    return sum(e["hours"] for d, e in j["log"].items() if (not first or _day(d) >= first) and (not last or _day(d) <= last))


def _last_working_day(j: dict, day: date) -> date | None:
    """Of the week a day is in."""
    week = [_monday(day) + timedelta(days=n) for n in range(7)]
    return max((d for d in week if works(j, d)), default=None)


def _n(hours: float) -> str:
    return f"{round(hours, 2):g}"


# holidays

def _see_holidays(j: dict) -> list[str]:
    """Notes the public holidays that the calendar has now. Returns the countries it has them of. None count until the
    job's own country is set."""
    cfg = load_config()
    rows = [e for p in ahead._parts() for e in p["events"]] if not cfg.calendar_ics else \
        calendar._events(cfg, _day(j["start"]), _day(j["end"]), strict=False, wait=5)
    found = [e for e in rows if calendar.is_holiday(e) and re.match(r"(?i)\s*public holiday\b", str(e["description"]))]
    countries = sorted({_country(e.get("calendar")) for e in found} - {""})
    for e in found:
        if not j["country"] or _country(e.get("calendar")) != _country(j["country"]):
            continue
        day, end = _day(e["start"][:10]), _day(e["end"][:10])
        while day == _day(e["start"][:10]) or day < end:
            if _planned(j, day) and day.isoformat() not in [*j["holidays"], *j["no_holidays"]]:
                j["holidays"][day.isoformat()] = str(e["title"])[:80]
            day += timedelta(days=1)
    return countries


def _country(name: object) -> str:
    """"Holidays in the Netherlands" and "the Netherlands" as "netherlands"."""
    words = [w for w in calendar._plain(str(name or "")).split() if w not in ("holidays", "holiday", "public", "in", "the")]
    return " ".join(words)


# setting it up

def set_up(store: Store, name: str = "", start: str = "", end: str = "", total: float | None = None,
           weekly: float | None = None, weekly_from: str = "", days: str = "", described: float | None = None,
           assignment: str = "", share: str = "", country: str = "", supervisor: str = "",
           holidays: list[str] | None = None, not_holidays: list[str] | None = None, now: datetime | None = None) -> dict:
    """Starts a record, or changes one by what is given. described: the hours that need a description. share: "20-80", the
    percentage that must be on the assignment. Returns what to tell the owner."""
    from .redact import redact

    now = now or datetime.now()
    today = _today(store, now)
    with store.locked():
        jobs = _load(store, strict=True)
        known = [j for j in jobs if name.strip() and calendar._plain(name) == calendar._plain(j["name"])]
        new = not known and bool(start and end and total)
        if new:
            j = {"name": redact(" ".join(name.split())) or "Work", "start": "", "end": "", "total": 0, "weekly": [],
                 "days": "weekdays", "described": 0, "assignment": "", "share": [], "country": "", "supervisor": "",
                 "holidays": {}, "no_holidays": [], "log": {}, "asked_again": [], "told": [], "made": today.isoformat()}
        elif not jobs:
            raise FilingError("a new record needs a name, start, end (YYYY-MM-DD) and total, the hours in all")
        else:
            j = known[0] if known else _pick(jobs, name, today)
        j["start"], j["end"] = _date(start) or j["start"], _date(end) or j["end"]
        if j["end"] < j["start"]:
            raise FilingError("the end is before the start")
        if total is not None:
            j["total"] = _positive(total, "total")
        if described is not None:
            j["described"] = max(0, float(described))
        if days:
            j["days"] = parse_days(days)
        for key, value in (("assignment", assignment), ("country", country), ("supervisor", supervisor)):
            if value.strip():
                j[key] = redact(" ".join(value.split()))
        if country.strip():  # the other country's no longer count; those the owner told do
            j["holidays"] = {d: t for d, t in j["holidays"].items() if not t}
        if share.strip():
            j["share"] = _share(share)
        if new and weekly is None:
            weeks = week_number(j, _day(j["end"]))
            weekly = round(j["total"] / weeks, 1)
        if weekly is not None:
            since = _date(weekly_from) or (j["start"] if new or j["start"] >= today.isoformat() else _monday(today).isoformat())
            j["weekly"] = sorted([w for w in j["weekly"] if w["from"] != since]
                                 + [{"from": since, "hours": _positive(weekly, "weekly")}], key=lambda w: w["from"])
        for d in map(_date, holidays or []):
            j["holidays"].setdefault(d, "")
            j["no_holidays"] = [x for x in j["no_holidays"] if x != d]
        for d in map(_date, not_holidays or []):
            j["holidays"].pop(d, None)
            j["no_holidays"] = sorted({*j["no_holidays"], d})
        countries = _see_holidays(j)
        if new:
            jobs.append(j)
        _save(store, jobs, f"Hours: {'set up' if new else 'changed'} {j['name'][:40]}")
    out: dict = {"say": _setup_text(j)}
    if j["country"] and not any(j["holidays"].values()) and not load_config().calendar_ics:
        out["holidays"] = ("The calendar shows no public holidays of that country in the coming year's working days. Say in a "
                           "few words that they should tell you when one comes.")
    if not j["country"]:
        known = " and ".join(c.title() for c in countries)
        out["ask"] = ("Which country do they work in, for the public holidays? Then call this again with country."
                      + (f" The calendar has those of {known}." if known else ""))
    from .schedule import Schedule

    if Schedule(store).jobs()["checkin"].get("off"):
        out["note"] = "The evening check-in is off, so nothing will ask for the hours: say so."
    return out


def _setup_text(j: dict) -> str:
    start, end = _day(j["start"]), _day(j["end"])
    text = (f"{j['name']}: {_n(j['total'])} hours from {start.day} {start:%b}"
            f"{f' {start.year}' if start.year != end.year else ''} to {end.day} {end:%b %Y}, "
            f"{_n(_weekly(j, max(start, _day(j['weekly'][-1]['from']))))} a week.")
    if short := _short(j):
        text += f" That comes to {_n(j['total'] - short)}, {_n(short)} short, so it has to go up at some point."
    return text


def _short(j: dict) -> float:
    """How far the hours a week, as they are now, fall short of the total."""
    short = j["total"] - _expected(j, _day(j["end"]))
    return short if short > SLACK else 0


def _date(text: str) -> str:
    if not text.strip():
        return ""
    try:
        return _day(text.strip()[:10]).isoformat()
    except ValueError:
        raise FilingError(f"a date must be YYYY-MM-DD, not {text!r}") from None


def _positive(value: float, what: str) -> float:
    if not float(value) > 0:
        raise FilingError(f"{what} must be more than 0")
    return float(value)


def _share(text: str) -> list[int]:
    found = [int(n) for n in re.findall(r"\d+", text)]
    if len(found) != 2 or not 0 <= found[0] <= found[1] <= 100:
        raise FilingError(f"share must be two percentages, like 20-80, not {text!r}")
    return found


# a day's hours

def _which_day(store: Store, jobs: list[dict], when: str, now: datetime) -> date:
    """"" is today, or yesterday after midnight; else a date, "yesterday", or a weekday, the last one there was."""
    here = travel.local(now, travel.owner_zone(store.root, now))
    today, word = here.date(), when.strip().casefold()
    if not word:
        before = today - timedelta(days=1)
        late = here.hour < NIGHT and any(works(j, before) and before.isoformat() not in j["log"] for j in jobs)
        return before if late else today
    if word in ("today", "yesterday"):
        return today - timedelta(days=word == "yesterday")
    if word[:3] in DAYS and word.isalpha():
        return today - timedelta(days=(today.weekday() - DAYS.index(word[:3])) % 7)
    return _day(_date(when))


def log(store: Store, hours: float | None = None, what: str = "", day: str = "", assignment: float | None = None,
        same: bool = False, more: bool = False, job: str = "", said: str = "", now: datetime | None = None) -> dict:
    """Notes a day's hours. assignment: how many of them were on the set assignment, None when that wasn't said. same: as on
    the last day that was worked. more: on top of what that day has. said: the owner's message, kept for the journal."""
    from .redact import redact

    now = now or datetime.now()
    today = _today(store, now)
    with store.locked():
        jobs = _load(store, strict=True)
        when = _which_day(store, jobs, day, now)
        j = _pick(jobs, job, when)
        if not _day(j["start"]) <= when <= _day(j["end"]):
            raise FilingError(f"{when} is outside {j['name']} ({j['start']} to {j['end']}). If it does count, move the start "
                              "or end with set_hours first")
        key, before = when.isoformat(), j["log"].get(when.isoformat())
        entry = {"what": redact(" ".join(what.split())), "assignment": assignment}
        if same:
            last = max((d for d, e in j["log"].items() if d < key and e["hours"]), default="")
            if not last:
                raise FilingError("there is no earlier day to take it from: ask how many hours")
            old = j["log"][last]
            hours = old["hours"] if hours is None else hours
            entry = {"what": entry["what"] or old["what"], "assignment": old["assignment"] if assignment is None else assignment}
        if hours is None and before:
            hours = 0 if more else before["hours"]  # only what was done, or on what, is put right
            entry = {"what": entry["what"] or before["what"],
                     "assignment": before["assignment"] if assignment is None else assignment} if not more else entry
        if hours is None:
            raise FilingError("how many hours? Never guess: ask in one short question")
        if more and before:
            hours += before["hours"]
            entry["what"] = "; ".join(w for w in (before["what"], entry["what"]) if w)
            both = [a for a in (before["assignment"], assignment) if a is not None]
            entry["assignment"] = sum(both) if both else None
        hours = round(float(hours), 2)
        if not 0 <= hours <= 24:
            raise FilingError(f"a day has no {_n(hours)} hours")
        if when > today and hours:
            raise FilingError(f"{when} is still to come: only a day off can be noted ahead (hours 0)")
        if entry["assignment"] is not None:
            entry["assignment"] = round(min(max(float(entry["assignment"]), 0), hours), 2)
        j["log"][key] = {"hours": hours, **entry, "at": now.isoformat(timespec="minutes")}
        _see_holidays(j)
        week = _week_due(j, when, today)
        text = _week_text(j, when) if week else _day_text(j, when, hours, today)
        if week and _monday(when).isoformat() not in j["told"]:
            j["told"].append(_monday(when).isoformat())
        _save(store, jobs, f"Hours {key}: {_n(hours)}" + (f" (was {_n(before['hours'])})" if before else ""))
    if said.strip():
        store.keep_once(text=said, when=now)
    return {"say": text}


def _day_text(j: dict, day: date, hours: float, today: date) -> str:
    name = "today" if day == today else f"{day:%a} {day.day} {day:%b}"
    return f"{_n(hours)} h for {name}, {_n(_done(j))} of {_n(j['total'])}."


# the week

def _missing(j: dict, day: date) -> list[date]:
    """The working days of a day's week that nothing is known about, up to and with that day."""
    first = max(_monday(day), _day(j["start"]), _day(j["made"]))
    return [d for n in range((day - first).days + 1) if works(j, d := first + timedelta(days=n)) and d.isoformat() not in j["log"]]


def _week_due(j: dict, when: date, today: date) -> bool:
    """Whether noting this day's hours is the moment to add the week up: it is over, for as far as it was worked."""
    last = _last_working_day(j, when)
    return last is not None and today >= last and last.isoformat() in j["log"] and _monday(when) >= _monday(today) - timedelta(7)


def _week_text(j: dict, day: date) -> str:
    """"Week 2: 16 h, 36 of 500. Wednesday's public holiday didn't count, so you're 4 behind." """
    first = _monday(day)
    last = first + timedelta(days=6)
    done = _done(j, last=last)
    out = [f"Week {week_number(j, day)}: {_n(_done(j, first, last))} h, {_n(done)} of {_n(j['total'])}."]
    behind = _expected(j, last) - done
    if missing := _missing(j, min(last, _last_working_day(j, day) or last)):
        in_week = sum(runs_on(j["days"], first + timedelta(days=n)) for n in range(7))
        behind -= sum(_weekly(j, d) / in_week for d in missing)  # a day that wasn't told isn't a day that wasn't worked
    free = [d for n in range(7) if _planned(j, d := first + timedelta(days=n)) and not works(j, d) and d.isoformat() not in j["log"]]
    if done >= j["total"]:
        out.append("That's all of them.")
    elif behind >= SLACK and free:
        what = "public holiday" if len(free) == 1 else "public holidays"
        out.append(f"{_names(free, True)} {what} didn't count, so you're {_n(behind)} behind.")
    elif abs(behind) >= SLACK:
        out.append(f"You're {_n(abs(behind))} {'behind' if behind > 0 else 'ahead'}.")
    if missing:
        out.append(f"{_names(missing)} {'is' if len(missing) == 1 else 'are'}n't in it yet.")
    if warning := _share_text(j):
        out.append(warning)
    if last >= _day(j["end"]):
        out.append("That was the last week. Say \"hours sheet\" for the one to sign.")
    return " ".join(out)


def _names(days: list[date], own: bool = False) -> str:
    names = [f"{d:%A}" + ("'s" if own else "") for d in days]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _on_assignment(j: dict, first: date | None = None, last: date | None = None) -> tuple[float, float]:
    """Hours on the assignment, and hours for which that wasn't said."""
    rows = [e for d, e in j["log"].items() if e["hours"] and (not first or _day(d) >= first) and (not last or _day(d) <= last)]
    return (sum(e["assignment"] or 0 for e in rows), sum(e["hours"] for e in rows if e["assignment"] is None))


def _share_text(j: dict) -> str:
    """Only when what is known can't be right any more, or is on its way out of the range."""
    done = _done(j)
    if not j["share"] or done < SHARE_FROM * j["total"]:
        return ""
    on, unknown = _on_assignment(j)
    low, high = (100 * on / done, 100 * (on + unknown) / done)
    if low > j["share"][1] or high < j["share"][0]:
        return f"{low if low > j['share'][1] else high:.0f}% is on the assignment; it has to be {j['share'][0]} to {j['share'][1]}%."
    return ""


# in the evening check-in

def evening(store: Store, at: datetime, now: datetime, sent: list[Callable[[], None]]) -> str:
    """What the check-in asks about the hours, "" on other days. at: the check-in's time, on the owner's clock. sent is
    given what to note once it went out."""
    today, out = at.date(), []
    with store.locked():
        jobs = _load(store, strict=True)
        before = json.dumps(jobs)
        for j in jobs:
            if _day(j["start"]) <= today <= _day(j["end"]) + timedelta(days=7):
                _see_holidays(j)
        if json.dumps(jobs) != before:
            _save(store, jobs, "Noted public holidays for the hours")
    left_out = mentions.read(store)["left_out"]
    jobs = [j for j in jobs if key(j) not in left_out]
    for j in jobs:
        name = f" ({j['name']})" if sum(works(x, today) for x in jobs) > 1 else ""
        ask = works(j, today) and today.isoformat() not in j["log"]
        again = _again(j, today)
        if week := _week_over(j, today):
            out.append(_week_text(j, week))
        if ask:
            out.append(f"Hours today, and on what?{name}" + (f" And on {_names(again)}?" if again else ""))
        elif again:
            out.append(f"How many hours on {_names(again)}, and on what?{name}")
        if again or week:
            sent.append(lambda j=j, again=again, week=week: _asked(store, j["name"], again, week))
    return "\n".join(out)


def _again(j: dict, today: date) -> list[date]:
    """The days to ask about once more: those of a week whose last working day has come, from before today."""
    days = [today - timedelta(days=n) for n in range(MISSED.days, 0, -1)]
    return [d for d in days if works(j, d) and d >= _day(j["made"]) and d.isoformat() not in [*j["log"], *j["asked_again"]]
            and (_last_working_day(j, d) or d) <= today]


def _week_over(j: dict, today: date) -> date | None:
    """A day of the week to add up now, when no answer brought that: its last working day is over, or has its hours."""
    for monday in (_monday(today) - timedelta(days=7), _monday(today)):
        last = _last_working_day(j, monday)
        if last and (last < today or last == today and today.isoformat() in j["log"]) and last >= _day(j["made"]) \
                and monday.isoformat() not in j["told"] and _done(j, monday, monday + timedelta(days=6)):
            return monday if monday >= _day(j["start"]) else _day(j["start"])
    return None


def _asked(store: Store, name: str, again: list[date], week: date | None) -> None:
    with store.locked():
        jobs = _load(store, strict=True)
        for j in jobs:
            if j["name"] == name:
                j["asked_again"] = sorted({*j["asked_again"], *(d.isoformat() for d in again)})
                j["told"] = sorted({*j["told"], *([_monday(week).isoformat()] if week else [])})
        _save(store, jobs, "Noted what the check-in said about the hours")


def answered_since(store: Store, since: datetime) -> bool:
    """Whether hours were noted since the check-in: a reply to it."""
    return any(str(e.get("at") or "") >= since.isoformat(timespec="minutes") for j in _load(store) for e in j["log"].values())


def asks(store: Store, day: date) -> bool:
    """Whether a day's hours are still wanted, for the nudge."""
    left_out = mentions.read(store)["left_out"]
    return any(works(j, day) and day.isoformat() not in j["log"] and key(j) not in left_out for j in _load(store))


def key(j: dict) -> str:
    """What the question is left out by ("stop asking about my hours")."""
    return f"hours:{calendar._plain(j['name'])}"


def things(store: Store) -> dict[str, str]:
    return {key(j): f"the evening question about hours at {j['name']}" for j in _load(store)}


# how it stands, and the sheet

def _period(store: Store, j: dict, since: str, until: str, now: datetime) -> tuple[date, date]:
    first = _day(_date(since)) if since.strip() else _day(j["start"])
    last = _day(_date(until)) if until.strip() else min(_day(j["end"]), max(_today(store, now), first))
    if last < first:
        raise FilingError("that period ends before it starts")
    return first, last


def standing(store: Store, job: str = "", since: str = "", until: str = "", sheet: bool = False,
             now: datetime | None = None) -> dict:
    now = now or datetime.now()
    today = _today(store, now)
    j = _pick(_load(store, strict=True), job, today)
    if sheet:
        return _sheet(store, j, *_period(store, j, since, until, now))
    if since.strip() or until.strip():
        first, last = _period(store, j, since, until, now)
        return {"say": f"{_n(_done(j, first, last))} h from {first.day} {first:%b} to {last.day} {last:%b}.",
                "days": {d: e for d, e in sorted(j["log"].items()) if first.isoformat() <= d <= last.isoformat()}}
    done, by = _done(j), today if today.isoformat() in j["log"] else today - timedelta(days=1)
    behind = _expected(j, by) - done if today >= _day(j["start"]) else 0
    text = f"{_n(done)} of {_n(j['total'])}"
    text += f", {_n(abs(behind))} {'behind' if behind > 0 else 'ahead'}." if abs(behind) >= SLACK else "."
    on, unknown = _on_assignment(j)
    out: dict = {"say": text, "job": j["name"], "period": f"{j['start']} to {j['end']}", "hours_a_week_now": _weekly(j, today),
                 "still_unknown": [d.isoformat() for d in _missing_all(j, by)], "holidays": j["holidays"],
                 "last_days": dict(sorted(j["log"].items())[-7:])}
    left = max(0, (_monday(_day(j["end"])) - _monday(max(today, _day(j["start"])))).days // 7 + 1)
    if left and done < j["total"]:
        out["needed_a_week_from_now"] = round((j["total"] - done - _future(j, today)) / left, 1)
    if j["described"]:
        out["described"] = f"{_n(sum(e['hours'] for e in j['log'].values() if e['what']))} of at least {_n(j['described'])}"
    if j["share"] or j["assignment"]:
        out["assignment"] = {"what": j["assignment"], "hours": on, "not_said": unknown, "must_be_percent": j["share"]}
    return out


def _future(j: dict, today: date) -> float:
    return sum(e["hours"] for d, e in j["log"].items() if _day(d) > today)


def _missing_all(j: dict, by: date) -> list[date]:
    first = max(_day(j["start"]), _day(j["made"]))
    return [d for n in range((by - first).days + 1) if works(j, d := first + timedelta(days=n)) and d.isoformat() not in j["log"]]


def _sheet(store: Store, j: dict, first: date, last: date) -> dict:
    from . import sheet

    # Only days that were worked: "sick" is not for the one who signs
    rows = sorted(((_day(d), e) for d, e in j["log"].items() if e["hours"] and first.isoformat() <= d <= last.isoformat()),
                  key=lambda row: row[0])
    if not rows:
        raise FilingError("no hours are noted in that period")
    data = sheet.hours(j, rows, first, last, _on_assignment(j, first, last), _done(j, last=last), j["holidays"])
    with store.locked():
        folder = store.root / "docs" / "work"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = store._free(folder / f"hours-{slug(j['name'], 30)}-{first}-to-{last}.pdf")
        path.write_bytes(data)
        path.chmod(0o600)
        store.commit(f"Hours sheet {first} to {last}")
    out = {"path": str(path), "say": f"{plural(len(rows), 'day')}, {_n(sum(e['hours'] for _, e in rows))} hours.",
           "do": "Give it to them with send_files: this path, and say as its caption."}
    checks = []
    if bare := [d for d, e in rows if not e["what"]]:
        checks.append("no description on " + ", ".join(f"{d.day} {d:%b}" for d in bare[:10]))
    if (j["share"] or j["assignment"]) and (unsaid := [d for d, e in rows if e["assignment"] is None]):
        checks.append("not said whether on the assignment on " + ", ".join(f"{d.day} {d:%b}" for d in unsaid[:10]))
    if checks:
        out["still_open"] = "Say this in one line, so they can fill it in: " + "; ".join(checks)
    return out
