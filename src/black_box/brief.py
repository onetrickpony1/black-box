"""The morning brief and the Sunday digest, made from the data folder with no model call.

Each returns the message text, or None when there is nothing worth sending.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import calendar, mentions, travel
from .schedule import Schedule
from .store import Store, plural, read_front_matter

SOON = 30  # days ahead that a due date, an expiry or a warranty end is first mentioned


@dataclass
class Item:
    """One line of the brief."""
    line: str
    key: str = ""  # what it is known by, to leave it out (mentions.py)
    short: str = ""  # the few words for the first line; "" when it isn't worth being there
    whole: bool = False  # the few words say all of it: no second time further down
    said: dict | None = None  # what to note once it went out


@dataclass
class Coming:
    """A date ahead: a bill's last day, a passport, the last day to take something back."""
    when: date
    what: str
    key: str
    stages: tuple[int, ...]  # how many days before it the brief mentions it, besides the day itself


FIRST_LINE = 3  # things in the first line, at most


def morning(store: Store, schedule: Schedule, now: datetime, mail: str = "", waiting: str = "",
            sent: list[Callable[[], None]] | None = None, clear: Callable[[], bool] | None = None) -> str:
    """Sent every morning, even when there is nothing on, so a quiet day reads as quiet, not as a broken brief. Its first
    line, all a phone shows, is what matters most today. `mail` is the mail that came since the last digest (from
    mail.digest), left out when there was none. `waiting` is mail still waiting for the owner's answer (from
    mail.waiting_lines). `sent` is given what to call once the brief has gone out: only then does it count as said.
    `clear` tells whether nothing at all is open (all_clear.py): a day with nothing on then says so."""
    owner = schedule.owner_zone(now)
    today = travel.local(now, owner).date()  # the owner's day, wherever they are
    from . import evening, people

    state = mentions.read(store)
    out = state["left_out"]

    # the week ahead, for birthdays and deadlines, on the owner's clock (the calendar gives the computer's). Away, a day
    # either side, as moving the times can move an event onto another day
    end = today + timedelta(days=max(people.AHEAD, *DEADLINE))
    if travel.same(owner, travel.pc_zone()):
        read = _calendar(today, end)
        week = read or []
    else:
        read = _calendar(today - timedelta(days=1), end + timedelta(1))
        week = [e for e in (travel.event_time(e, owner) for e in read or [])
                if calendar._overlaps(e, today, end)]
    here = travel.local(now, owner)
    often = {t for t, n in Counter(e["title"] for e in week).items() if n >= ROUTINE}
    week = [e for e in week if not _over(e, here)]  # a night shift that ended at six, or a brief that is late
    events = [e for e in week if calendar._overlaps(e, today, today)]
    birthdays, about = people.brief_lines(store, today, week, sent)

    lines, booked = travel.travel_day(store.root, today, now)
    trip = [_plain_item(line, _journey(line)) for line in lines]
    todays: list[tuple[str, Item]] = [("", _plain_item(line, line.removeprefix("🎂 ").removesuffix(" is today"), True))
                                      for line in birthdays]
    ahead = sorted(coming(store, today) + _deadlines(week, today), key=lambda c: (c.when, c.what))
    todays += [("0", Item(c.what[:1].upper() + c.what[1:], c.key, _brief(c.what), True)) for c in ahead
               if c.when == today and not c.key.startswith("event:")]
    # a birthday reminder kept by set_birthday is said by the birthday line instead
    again = []
    for r in schedule.reminders():
        at = schedule.local_when(r, now)
        if at.date() != today or r.get("person"):
            continue
        text = _brief(r["text"])
        if r.get("asked"):
            again.append((r, text))  # it asks by itself, at its own time: here only what it is
        else:
            # one with a time in its words has its own time first: "Be home by 18:30 18:00" can't be read
            short = f"{at:%H:%M} {text}" if re.search(r"\d:\d\d", text) else f"{text} {at:%H:%M}"
            todays.append((f"1{at:%H:%M}", Item(f"{at:%H:%M} ⏰ {text}", f"reminder:{r['id']}", short, True)))
    holiday = False
    from . import papers

    known = papers.references(store, today, now) if events else []
    for e in events:
        if people.is_birthday_event(e) or holiday and calendar.is_holiday(e):
            continue  # one name for a day that is a holiday in two countries
        if _is_journey(e, booked):
            continue  # said under Travel: Gmail puts flights and hotels in the calendar too
        holiday = holiday or calendar.is_holiday(e)
        rank, line, short = _today_line(e, today)
        ref = papers.reference(known, e, line)
        todays.append((rank, Item(line + ref, _event_key(e), short, not ref and line.count("(") <= short.count("("))))
    day = [item for _, item in sorted(todays, key=lambda t: (t[0], t[1].line)) if item.key not in out]
    soon = [c for c in ahead if c.when > today and mentions.worth(state, c.key, (c.when - today).days, c.stages)]
    unpaid = _unpaid(store, today, state)
    arriving = [_plain_item(_arriving(line), PARCEL.sub(r"\2 arriving \1", line))
                for line in _errands("arriving", store, today)]
    leaving = [i for line in _errands("heads_up", store, today)
               if (i := _plain_item(line, known=line.partition(" takes ")[0])).key not in out]
    about = [_plain_item(line, known=line.partition(": ")[0]) for line in about]
    trip, about = ([i for i in items if i.key not in out] for items in (trip, about))
    early = [] if read is None else [i for i in _early(week, today, schedule, booked, often) if i.key not in out
                                     and not any(i.key == c.key for c in soon)]
    # what can wait for the evening is said then, not twice in a day; what is said now it says as a time for the alarm
    known = [evening.noted(e, told=not evening.leaves_early(store, e))
             for e in week if any(i.key == _event_key(e) for i in early)]
    early = [i for i in early if not any(i.key == _event_key(e) and evening.leaves_early(store, e) for e in week)]
    waits = [_plain_item(text := line.removeprefix("- "), known=text.rpartition(" (asked ")[0])
             for line in waiting.splitlines()]
    waits = [i for i in waits if i.key not in out]

    # the first line: a journey, then the day, then what is pressing
    first = [i for i in (*trip, *day) if i.short][:FIRST_LINE]
    paper_name = lambda c: _brief(re.sub(r", \d\d:\d\d$", "", c.what))
    pressing = early[:1] + [i for i in unpaid if i.short] + [
        Item("", short=f"{paper_name(c)} {_in(c.when, today)}") for c in soon if (c.when - today).days <= 2] + [
        i for i in arriving if "arriving today" in i.short]
    first = [*first[:FIRST_LINE - 1 if pressing else FIRST_LINE], *pressing][:FIRST_LINE]
    if important := mail.count("❗"):
        first.append(Item("", short=plural(important, "important email")))
    if again and len(first) < FIRST_LINE:
        first.append(Item("", short=f"{plural(len(again), 'thing')} still to do" if len(again) > 1 else
                          f"still to do: {again[0][1]}"))
    if not first and waits:
        first = [Item("", short=f"{plural(len(waits), 'email')} waiting for your answer")]
    if not first:
        quiet = clear and read is not None and not (soon or unpaid or arriving or leaving or early or again) and clear()
        first = [Item("", short="Nothing on today, and nothing open: no bills, nothing waiting, nothing to do") if quiet else
                 Item("", short="Nothing on today" if read is not None else "Nothing on today that I know of")]
    head = " · ".join(i.short[:1].upper() + i.short[1:] for i in first)
    said_whole = [i for i in first if i.whole]

    # the most pressing first: a journey today, then the day, then what is further off, and mail. Each part is a block of
    # its own: a heading straight under a list item would join that item in Markdown. What the first line says whole isn't
    # said again, unless it had no room for the whole day: a list of the day with gaps in it would be misread
    whole_day = all(any(i is f for f in first) for i in day)
    left = [i for i in day if not (whole_day and any(i is f for f in said_whole))]
    early = [i for i in early if not any(i is f for f in said_whole)]
    blocks: list[str] = []
    # one that asks in a moment is only counted: the same list twice within the hour is once too many
    later = [(r, text) for r, text in again if schedule.local_when(r, now) - here > ASKS_SOON]
    todo = [Item(f"⏰ {text}", f"reminder:{r['id']}") for r, text in later] if len(again) > 1 or not any(
        "still to do: " in i.short for i in first) else []
    for heading, items in (("Travel", trip), ("Today", left), ("Early tomorrow", early), ("Still to do", todo),
                           ("Unpaid", unpaid), ("Payments", leaving), ("Arriving", arriving)):
        if items:
            blocks.append(_section(heading, [i.line for i in items]))
        if heading == "Early tomorrow" and read is None:  # beside the day it may be missing from
            blocks.append("⚠️ I couldn't read your calendar this morning, so something may be missing here.")
        if heading == "Unpaid" and items:
            blocks[-1] += "\nPaid, not yours, or leave it?"
    if soon:
        blocks.append(_section("Coming up", [f"{c.when:%a} {c.when.day} {c.when:%b}: {c.what}" for c in soon]))
    if about:
        blocks.append(_section("People", [i.line for i in about]))
    if ticked := schedule.ticked_off(now):
        blocks.append(_section("Reminders", [*ticked, "If that's wrong, say so and it comes back."]))
    if waits:
        blocks.append(_section("Waiting for your answer", [i.line for i in waits]))
    if mail:
        blocks.append("**Mail**\n" + mail)
    wish, told = _wish(store, state, today)
    if wish:
        blocks.append(wish)

    if sent is not None:
        said = {c.key: {"stage": mentions.stage((c.when - today).days, c.stages)} for c in soon}
        said |= {i.key: i.said for i in unpaid if i.said} | dict(known) | told
        lines = [{"key": i.key, "text": i.line} for i in (*trip, *day, *early, *about, *leaving, *unpaid, *waits) if i.key]
        lines += [{"key": f"reminder:{r['id']}", "text": text} for r, text in again]
        lines += [{"key": c.key, "text": c.what} for c in soon]
        sent.append(lambda: mentions.note(store, said, lines, now))
    return "\n\n".join([f"Good morning{travel.stamp_zone(store.root, now)}. {head.rstrip('.')}.", *blocks])


# "📦 Arriving today, 10:00 to 12:00: kettle from Example Shop (DHL)": the day, and what
PARCEL = re.compile(r"^📦 Arriving (\w+)(?:, [^:]+(?::\d\d[^:]*)*)?: (.+?)(?: from .*)?(?: \(.*)?$")
ASKS_SOON = timedelta(minutes=90)
PLACE = 45  # characters of where something is
ROUTINE = 3  # times in the coming days: every day's early shift isn't news the day before


def _over(e: dict, here: datetime) -> bool:
    """Whether something with a set time is behind the owner already."""
    if e["all_day"]:
        return False
    start, end = e["start"][:16], max(e["end"], e["start"])[:16]
    now = here.isoformat(timespec="minutes")
    return end <= now if end > start else start < now


def _today_line(e: dict, today: date) -> tuple[str, str, str]:
    """(what it sorts by, its line, the few words for the first line) for an event today. What began on an earlier day
    says until when it goes on, and comes last."""
    title, first, last = _brief(e["title"]), date.fromisoformat(e["start"][:10]), date.fromisoformat(e["end"][:10])
    where = _place(e["where"])
    where = f" ({where})" if where else ""
    if calendar.is_holiday(e):
        return "2", e["title"], title
    if e["all_day"]:
        last = max(first, last - timedelta(days=1))
        if first == last:
            return "0", e["title"] + where, title
        until = " (last day)" if last == today else f" (until {_day(last)})"
        return "3" if first < today else "0", e["title"] + until, title + until
    start, end = e["start"][11:16], e["end"][11:16]
    if first < today:
        until = f"until {end if last == today else _day(last)}"
        return ("100:00" if last == today else "3"), f"{e['title']}, {until}{where}", f"{title} {until}"
    hours = start if e["end"] <= e["start"] else f"{start}-{end}"
    if (last - first).days > 1:
        hours = f"{start} (until {_day(last)})"
    return f"1{start}", f"{hours} {e['title']}{where}", f"{title} {start}"


def _day(day: date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def _place(where: str) -> str:
    """Where something is, short enough for a phone: the first parts of an address, and "online" for a link."""
    where = " ".join(where.split())
    if re.match(r"(?i)https?://|microsoft teams|google meet|zoom\b", where):
        return "online"
    if len(where) <= PLACE:
        return where
    kept = ""
    for part in where.split(", "):
        if len(more := f"{kept}, {part}".strip(", ")) > PLACE:
            break
        kept = more
    return kept or where[:PLACE].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _is_journey(e: dict, booked: list[str]) -> bool:
    """A booked flight, or a stay at the hotel. Dinner at that hotel, at a set time, isn't."""
    title = re.sub(r"\W+", "", e["title"]).casefold()
    return any(b in title for b in booked if e["all_day"] or re.fullmatch(r"\w{2}\d{1,4}[a-z]?", b))


def _early(week: list[dict], today: date, schedule: Schedule, booked: list[str], often: set[str]) -> list[Item]:
    """What starts tomorrow before that day's brief can say so: a train at seven."""
    at, tomorrow = schedule.jobs()["brief"]["at"], (today + timedelta(days=1)).isoformat()
    out = []
    for e in week:
        if e["all_day"] or e["start"][:10] != tomorrow or e["start"][11:16] >= at.zfill(5) or e["title"] in often \
                or _is_journey(e, booked):
            continue
        _, line, short = _today_line(e, today + timedelta(days=1))
        title, _, clock = short.rpartition(" ")
        out.append(Item(line, _event_key(e), f"{title} tomorrow {clock}", line.count("(") <= short.count("(")))
    return out


def _arriving(line: str) -> str:
    """Under its own heading, "Arriving" needn't be said again."""
    text = line.removeprefix("📦 Arriving ")
    return line if text == line else f"📦 {text[:1].upper()}{text[1:]}"


def _plain_item(line: str, short: str = "", whole: bool = False, known: str = "") -> Item:
    """known: the part of the line that stays the same from day to day, which it is left out by."""
    return Item(line, f"line:{mentions.plain(known or line)}", short, whole)


def _brief(text: str, limit: int = 70) -> str:
    """The point of a reminder or a title: its first sentence, without what is in brackets."""
    text = re.sub(r"\s*[(\[][^()\[\]]*[)\]]", "", " ".join(text.split())) or text
    text = re.split(r"(?<=\w{3})[.!?;]\s|(?<=.{12}):\s", text, maxsplit=1)[0].rstrip(" .,;:")
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _journey(line: str) -> str:
    """"✈️ KM100 MLA to LHR, departs 11:20, lands..." as "KM100 MLA to LHR 11:20"."""
    text = re.sub(r"^\W+", "", line)
    if m := re.match(r"Tomorrow: (.+?), departs (\d\d:\d\d)", text):
        return f"{m[1]} tomorrow {m[2]}"
    if m := re.match(r"(.+?), (lands \d\d:\d\d)", text):
        return f"{m[1]} {m[2]}"
    if m := re.match(r"(.+?), departs (\d\d:\d\d)", text):
        return f"{m[1]} {m[2]}"
    return re.split(r"\. |, ", text)[0]


def _in(day: date, today: date) -> str:
    return "tomorrow" if (day - today).days == 1 else f"on {day:%A}"


def _event_key(e: dict) -> str:
    return f"event:{e['title']}|{e['start'][:10]}"


DEADLINE = (7, 2)  # days before an exam or something to hand in that the brief says it is coming


def _deadlines(events: list[dict], today: date) -> list[Coming]:
    """The exams and hand-ins among calendar events, from tomorrow on."""
    return [Coming(day, calendar_title(e), _event_key(e), DEADLINE) for e in events
            if calendar.is_deadline(e) and (day := date.fromisoformat(e["start"][:10])) > today]


def calendar_title(e: dict) -> str:
    """A deadline as said days ahead: with its hour, and what the timetable calls it when the title doesn't say."""
    title = re.sub(r"\s*\[[^\]]*\]\s*$", "", e["title"])  # a course code
    kind = calendar.KIND.search(str(e.get("description") or ""))
    if kind and calendar.WORK_DUE.search(kind[1]) and not calendar.WORK_DUE.search(title):
        title += f" ({kind[1].strip()[:40].lower()})"
    return title + ("" if e["all_day"] else f", {e['start'][11:16]}")


def _section(heading: str, items: list[str]) -> str:
    return f"**{heading}**\n" + "\n".join(f"- {item}" for item in items)


CHECKIN = "🌙 How was today? Send a few lines: what you did, who you saw, how it went."
NUDGE = "🌙 Still up for a few lines about today?"
NUDGE_GAP = timedelta(hours=1)  # a check-in that went out late isn't chased sooner than this


def is_checkin(text: str) -> bool:
    """Whether a message posted is the evening's question about the day, however it was worded."""
    return text.startswith("🌙")


def checkin(at: datetime, now: datetime, hours: str = "", question: str = CHECKIN) -> str | None:
    """None when caught up after midnight: "How was today?" makes no sense the next morning. hours: what is asked about
    the hours worked, in the same message (from hours.evening). question: the first line (from evening.question)."""
    return (f"{question}\n{hours}" if hours else question) if now.date() == at.date() else None


def nudge(store: Store, schedule: Schedule, now: datetime) -> str | None:
    """Asks again, but only when today's check-in went out and nothing has arrived since, and not when the owner has just
    been writing here about something else: they have seen the question."""
    asked = schedule.last_ran("checkin")
    where = schedule.zone_for("checkin", now)  # "today" is the owner's day
    if asked is None or travel.local(asked, where).date() != travel.local(now, where).date() or asked > now:
        return None
    sent = schedule.last_sent("checkin")
    if sent is not None and asked <= sent and now - sent < NUDGE_GAP:
        return None  # the check-in only just went out (the computer was asleep at its time): give it a chance
    since = sent if sent is not None and sent >= asked else asked  # only what came after it went out is a reply
    if arrived_since(store, since) or _wrote_since(max(since, now - NUDGE_GAP)):
        return None
    try:
        from . import hours

        if hours.answered_since(store, since):
            return None
        wanted = hours.asks(store, travel.local(now, where).date())
    except Exception:  # noqa: BLE001 - the nudge goes out without them
        wanted = False
    try:
        from . import evening

        if evening.told(store, since):  # the check-in only asked whether there was more
            return evening.HOURS_ONLY if wanted else None
    except Exception:  # noqa: BLE001 - then it asks as it always did
        pass
    return NUDGE.replace("today?", "today, and your hours?") if wanted else NUDGE


def _wrote_since(since: datetime) -> bool:
    from . import said

    return any(m["at"] >= since.isoformat() for m in said._read()["heard"])


def arrived_since(store: Store, since: datetime) -> bool:
    """Whether anything (a message, a photo, a file) was kept in the inbox since `since`, on that day."""
    folder = store.root / "inbox" / f"{since:%Y}" / f"{since:%m}" / f"{since:%d}"
    stamp = f"{since:%H%M%S}"
    return folder.is_dir() and any(p.name[:6] >= stamp for p in folder.iterdir())


def digest(store: Store, now: datetime, sent: list[Callable[[], None]] | None = None, at: datetime | None = None) -> str | None:
    """Sunday: what the week cost, and what the next two hold. sent: as for morning. at: the time it was due, when it runs
    late.

    The week is the seven whole days before the day it was due, Sunday to Saturday: what is spent later on the Sunday itself is
    in the next one, so no day falls between two digests."""
    owner = travel.owner_zone(store.root, now)
    end = travel.local(now, owner).date()  # the owner's Sunday, wherever they are
    last = travel.local(at or now, owner).date() - timedelta(days=1)
    first = last - timedelta(days=6)
    lines: list[str] = []
    spent: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    count: Counter = Counter()  # receipts per currency
    back: Counter = Counter()  # refunds per currency, apart: "EUR -12.00 spent" means nothing
    from . import owed

    parts = owed.shares(store)
    for row in store.ledger():
        if first.isoformat() <= row.get("date", "") <= last.isoformat():
            currency = row.get("currency") or "EUR"
            total = owed.own(row, parts)  # without what others owe of it
            if total < 0:
                back[currency] -= total
                continue
            spent[currency][row.get("category") or "other"] += total
            count[currency] += 1
    only = next(iter(next(iter(spent.values())))) if len(spent) == 1 and len(next(iter(spent.values()))) == 1 else ""
    only = "" if only == "other" else only
    totals = [f"{currency} {sum(cats.values()):.2f}" for currency, cats in spent.items()]
    for currency, cats in spent.items():
        if only or set(cats) == {"other"}:
            continue  # "spent on other" says nothing
        top = ", ".join(f"{c} {v:.2f}" for c, v in sorted(cats.items(), key=lambda kv: -kv[1])[:4])
        lines.append(f"- {currency if len(spent) > 1 else 'Mostly'}: {top} ({plural(count[currency], 'receipt')})")
    lines += _errands("digest_lines", store, end)
    out = mentions.read(store)["left_out"]
    until = end + timedelta(days=14)
    # away, a day either side, as in the brief
    side = timedelta(days=0 if travel.same(owner, travel.pc_zone()) else 1)
    events = _calendar(end + timedelta(days=1) - side, until + side)
    if side and events is not None:
        moved = (travel.event_time(e, owner) for e in events)
        events = [e for e in moved if calendar._overlaps(e, end + timedelta(days=1), until)]
    soon = [(c.when, c.what) for c in coming(store, end, days=14)]
    soon += _once([e for e in events or [] if e["start"][:10] > end.isoformat() and not calendar.is_class(e)
                   and not calendar.is_holiday(e)])
    soon = sorted(set(soon))
    unpaid = [i for i in _unpaid(store, end, {"said": {}, "left_out": out})]
    late = _late(store, end)
    refunds = " and ".join(f"{currency} {total:.2f}" for currency, total in back.items())
    if not totals and not refunds and not lines and not soon and not unpaid and not late:
        return None
    blocks = ["\n".join(lines)] if lines else []
    if unpaid:
        blocks.append(_section("Unpaid", [i.line for i in unpaid]))
    if late:
        blocks.append(_section("Still waiting", late))
    if soon:
        listed = [f"{when:%a} {when.day} {when:%b}: {what}" for when, what in soon]
        more = [f"and {len(listed) - AHEAD_LINES} more"] if len(listed) > AHEAD_LINES else []
        blocks.append(_section("Next two weeks", listed[:AHEAD_LINES] + more))
    if events is None:
        blocks.append("⚠️ I couldn't read your calendar, so something may be missing here.")
    if sent is not None and unpaid:  # the brief needn't say them again this week
        sent.append(lambda: mentions.note(store, {i.key: i.said for i in unpaid}, None, now))
    if totals:
        week = f"Your week: {' and '.join(totals)} spent{' on ' + only if only else ''}" + (f", {refunds} back." if refunds else ".")
    else:
        week = f"Your week: {refunds} back, and nothing spent that I know of." if refunds else \
            "Your week: nothing spent that I know of."
    return "\n\n".join([week, *blocks])


AHEAD_LINES = 10  # of the next two weeks in the Sunday digest


def _once(events: list[dict]) -> list[tuple[date, str]]:
    """Each event as (day, what), and one that comes back on its first day only: a daily stand-up would fill the list."""
    same: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        same[calendar._plain(e["title"]) or e["title"]].append(e)
    out = []
    for first, *more in same.values():
        what = _ahead(first)
        if len(more) == 1:
            what += f", and again on {_day(date.fromisoformat(more[0]['start'][:10]))}"
        elif more:
            what += f", and {len(more)} more times"
        out.append((date.fromisoformat(first["start"][:10]), what))
    return out


def _ahead(e: dict) -> str:
    if calendar.is_deadline(e):
        return calendar_title(e)
    if not e["all_day"]:
        return f"{e['title']}, {e['start'][11:16]}"
    last = date.fromisoformat(e["end"][:10]) - timedelta(days=1)
    return e["title"] + (f" (until {_day(last)})" if last.isoformat() > e["start"][:10] else "")


def _drive_changes(store: Store, start: date, end: date) -> list[str]:
    """Names of the drive documents changed between two days, newest first, from the drive's catalogue."""
    import sqlite3
    from pathlib import PurePosixPath

    path = store.root / ".drive.db"
    if not path.exists():
        return []
    low = datetime.combine(start, datetime.min.time()).timestamp()
    high = datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp()
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        rows = db.execute("SELECT path FROM files WHERE mtime >= ? AND mtime < ? AND state != 'skip' "
                          "ORDER BY mtime DESC", (low, high)).fetchall()
        db.close()
    except sqlite3.Error:
        return []
    return [PurePosixPath(p).stem for (p,) in rows]


def _calendar(day: date, end: date | None = None) -> list[dict] | None:
    """The events, or None when the calendar couldn't be read."""
    from .config import load_config

    try:
        cfg = load_config()  # a mistake in config.toml counts as unreadable too
        if not cfg.calendar_ics and not cfg.calendar_connector:
            return []
        return calendar.events(cfg, day, end or day, strict=True)
    except Exception:  # noqa: BLE001 - the brief goes out without the calendar rather than not at all, and says so
        return None


SUB = "renewal:"  # left out by its subscription, and a parcel by its own id (mentions.py)
RETURNS = 100  # days after buying: no warranty is this short, so a date this close is the last day to take it back


def return_day(row: dict) -> date | None:
    """The last day to take a purchase back. Receipts from before they had a return_by keep it as their warranty."""
    if back := _date(row.get("return_by")):
        return back
    until, bought = _date(row.get("warranty_until")), _date(row.get("date"))
    if until is None or bought is None or (until - bought).days > RETURNS:
        return None
    note = str(row.get("note") or "")
    return None if WARRANTY.search(note) and not RETURN.search(note) else until


WARRANTY = re.compile(r"(?i)\b(?:warranty|guarantee|garantie)\b")
RETURN = re.compile(r"(?i)\b(?:returns?|returned|exchanged?|refunds?|retour\w*|ruil\w*)\b")


def coming(store: Store, today: date, days: int = SOON) -> list[Coming]:
    """Bills due, documents expiring, last days to take things back, warranties ending and renewals within `days`,
    soonest first, without what the owner said to leave out."""
    until = today + timedelta(days=days)
    out = mentions.read(store)["left_out"]
    found: list[Coming] = []
    for path in (store.root / "docs").rglob("*.md"):
        fields, _ = read_front_matter(path.read_text(encoding="utf-8", errors="replace"))
        title = str(fields.get("title") or path.stem)
        if "gift receipt" in title.lower():  # a gift's exchange date is the recipient's, not the owner's
            continue
        for key, stages in (("due", (SOON, 3)), ("expires", (SOON, 7))):
            if when := _date(fields.get(key)):
                found.append(Coming(when, f"{title} {key}", f"doc:{store.rel(path)}:{key}:{when}", stages))
    for row in store.ledger():
        if row.get("category") == "gifts":  # gifts are for other people: nothing about them
            continue
        back, warranty = return_day(row), _date(row.get("warranty_until"))
        if back:
            money = f"{row.get('currency')} {float(row.get('total') or 0):.2f}"
            found.append(Coming(back, f"last day to take things back to {row.get('merchant')} ({money})",
                                f"return:{row.get('file')}:{back}", (2,)))
        if warranty and warranty != back:
            found.append(Coming(warranty, f"warranty from {row.get('merchant')} ({row.get('date')}) ends",
                                f"warranty:{row.get('file')}:{warranty}", (SOON, 7)))
    # yearly renewals and free trials ending; a message of its own comes a few days before
    found += [Coming(when, what, f"{SUB}{mentions.plain(what)}", (SOON,)) for when, what in
              _errands("upcoming", store, today, until)]
    return sorted((c for c in found if today <= c.when <= until and c.key not in out), key=lambda c: (c.when, c.what))


def upcoming(store: Store, today: date, days: int = SOON) -> list[tuple[date, str]]:
    """What is coming, as (day, what)."""
    return [(c.when, c.what) for c in coming(store, today, days)]


def due(store: Store, today: date, days: int = SOON) -> list[dict[str, str]]:
    """For "what's due?": unpaid bills, those overdue first, then everything with a date."""
    from . import bills

    return bills.due(store, today) + [{"date": when.isoformat(), "what": what} for when, what in
                                      upcoming(store, today, days)]


def _errands(name: str, *args) -> list:
    """Parcels and subscriptions for the brief and the digest; nothing when their files can't be read."""
    from . import errands

    try:
        return getattr(errands, name)(*args)
    except Exception:  # noqa: BLE001 - the brief goes out without them rather than not at all
        return []


def _late(store: Store, today: date) -> list[str]:
    """What others still owe the owner: a refund, an answer."""
    from . import loose_ends

    try:
        return loose_ends.digest_lines(store, today)
    except Exception:  # noqa: BLE001 - the digest goes out without them rather than not at all
        return []


def _unpaid(store: Store, today: date, state: dict) -> list[Item]:
    from . import bills

    try:
        return [Item(i["line"], i["key"], i["short"], False, i["said"]) for i in
                bills.brief_items(store, today, state["said"], state["left_out"])]
    except Exception:  # noqa: BLE001 - the brief goes out without them rather than not at all
        return []


def _wish(store: Store, state: dict, today: date) -> tuple[str, dict]:
    """One thing the owner asked of black-box itself that is there now, told once."""
    from . import wishes

    try:
        return wishes.news(store, state, today)
    except Exception:  # noqa: BLE001 - the brief goes out without it rather than not at all
        return "", {}


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None
