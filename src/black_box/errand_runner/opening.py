"""When somebody can be phoned or visited, for a reminder of something that can only be done then: the days and hours as the errand
gives them from the page ("Mon-Fri 08:30-17:00; Sat 10:00-14:00"), or office hours when it gave none."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, time, timedelta

LIKE = "Mon-Fri 08:30-17:00; Sat 10:00-14:00"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
OFFICE = {day: [(9 * 60, 17 * 60)] for day in range(5)}
NOT_BEFORE = 9 * 60  # a reminder comes no earlier than this when they are open long enough after it
LEFT = timedelta(minutes=30)  # open for less than this, a day doesn't count any more
Hours = dict[int, list[tuple[int, int]]]  # by weekday, in minutes of the day

_DAY = r"(mon|tue|wed|thu|fri|sat|sun)(?:day|sday|nesday|rsday|urday|s|rs)?"
_TIME = r"(\d{1,2})[:.](\d\d)"
_TOKEN = re.compile(rf"(?P<days>{_DAY}(?: ?- ?{_DAY})?\b)|(?P<all>daily|every day\b)|(?P<hours>{_TIME} ?- ?{_TIME}(?!\d))|(?P<closed>closed\b)|"
                    r"(?P<between>[\s,;:&]+|and\b)")
# what is done by phone or at a counter, where the errand gave no hours
_WITH_THEM = re.compile(r"\b(?:phone|call|ring|telephone|visit|bel|bellen|go (?:to|by)|stop by|drop (?:by|in|off)|hand in|in person|"
                        r"counter|desk|office|town hall|branch|langsgaan|balie)\b", re.IGNORECASE)


def parse(text: str) -> Hours | None:
    """The hours by weekday, or None when it isn't written like LIKE."""
    text = re.sub(r"\s*[–—]\s*", "-", str(text or "").strip().casefold())
    hours: Hours = {}
    days: list[int] = []
    at, used = 0, True  # used: the days before have had their hours, so the next day starts anew
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            return None
        at = m.end()
        if m["days"] or m["all"]:
            if used:
                days, used = [], False
            if m["all"]:
                days += range(7)
                continue
            first, last = (DAYS.index(d[:3]) for d in (m[2], m[3] or m[2]))
            days += [(first + n) % 7 for n in range((last - first) % 7 + 1)]
        elif m["closed"]:
            if not days:
                return None
            used = True
        elif m["hours"]:
            h, mi, h2, mi2 = (int(n) for n in re.findall(r"\d+", m["hours"]))
            start, end = h * 60 + mi, h2 * 60 + mi2
            if not days or mi > 59 or mi2 > 59 or not start < end <= 24 * 60:
                return None
            for day in dict.fromkeys(days):
                hours.setdefault(day, []).append((start, end))
            used = True
    return {day: sorted(spans) for day, spans in hours.items()} if hours and used else None


def needed(what: str) -> Hours | None:
    """Office hours for something to phone or go somewhere for, or None for what can be done at any time."""
    return OFFICE if _WITH_THEM.search(what) else None


def moments(hours: Hours, start: datetime, due: datetime, now: bool = True) -> Iterator[datetime]:
    """On each day they are open between two moments, when to do it: soon after opening, with half an hour left at least. now: start is
    the present, so a reminder for today comes a little later."""
    from ..money import bank_holiday

    for n in range((due.date() - start.date()).days + 1):
        day = datetime.combine(start.date() + timedelta(days=n), time())
        if bank_holiday(day.date()):
            continue
        for opens, closes in hours.get(day.weekday(), []):
            begin, end = day + timedelta(minutes=opens), min(day + timedelta(minutes=closes), due)
            if end - max(begin, start) < LEFT:
                continue
            nine = day + timedelta(minutes=NOT_BEFORE)
            if begin < nine and end - nine >= LEFT:
                begin = nine
            if begin <= start:
                begin = start + (min(LEFT, (end - start) / 3) if now else timedelta())
            yield begin.replace(second=0, microsecond=0)
            break


def best(hours: Hours, here: datetime, due: datetime, wanted: datetime) -> datetime | None:
    """The last open day up to the wanted one, else the first one after it."""
    found = list(moments(hours, here, due))
    before = [m for m in found if m.date() <= wanted.date()]
    return before[-1] if before else found[0] if found else None
