"""The answer to "what are you keeping an eye on?": all that is watched, from what each part keeps, in one line that can be read
out, what comes first in time first."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import travel
from .store import Store, plural

log = logging.getLogger(__name__)
SAID = 7  # things in the line; the rest is counted
NEAR, FAR = 30, 120  # days ahead: a renewal or a last day, and a passport


@dataclass
class Watched:
    what: str
    when: date | None  # the day something happens or is due; none sorts last
    first: int = 1  # among those of one day


def watching(store: Store, now: datetime | None = None) -> dict[str, object]:
    now = now or datetime.now()
    today = travel.local(now, travel.owner_zone(store.root, now)).date()
    found: list[Watched] = []
    failed = []
    for name, part in (("the errands", _errands), ("the repeat checks", _checks), ("the bills", _bills), ("what others owe you", _waits),
                       ("the parcels", _parcels), ("what is coming up", _dates)):
        try:
            found += part(store, now, today)
        except Exception:  # noqa: BLE001 - the rest is still worth saying, with this left out by name
            log.exception("%s couldn't be read", name)
            failed.append(name)
    found.sort(key=lambda w: (w.when or date.max, w.first))
    lines = [w.what for w in found]
    said, more = lines[:SAID], lines[SAID:]
    if len(more) == 1:
        said, more = lines, []
    say = "; ".join(said) + (f"; and {len(more)} more, further off" if more else "")
    say = f"{say[:1].upper()}{say[1:]}." if say else f"Nothing special right now{_as_always()}."
    if broken := _broken():
        say += f" Not working right now: {'; '.join(broken)}."
    if failed:
        say += f" I couldn't look at {' and '.join(failed)}."
    return {"say": say, **({"more": more} if more else {})}


def _as_always() -> str:
    from . import mail

    return ", only your mail and your calendar, as always" if mail.load_accounts_safe() else ""


def _broken() -> list[str]:
    from . import caretaker

    return [str(p.get("label") or k) for k, p in caretaker.read_state()["problems"].items() if isinstance(p, dict) and p.get("told")]


def _day(day: date, today: date) -> str:
    from .suggestions import when_text

    return when_text(day.isoformat(), datetime.combine(today, datetime.min.time()))


def _by(day: date, today: date) -> str:
    text = _day(day, today)
    return text if text in ("today", "tomorrow") else f"on {text}"


def _errands(store: Store, now: datetime, today: date) -> Iterator[Watched]:
    from .errand_runner import QUESTION, chat

    for folder in chat.running(store.root):
        asks = (folder / QUESTION).exists()
        yield Watched(f"the {chat.name_of(folder)} errand ({'waiting for your answer' if asks else 'running now'})", today, 0)


def _checks(store: Store, now: datetime, today: date) -> Iterator[Watched]:
    from . import checks, giving_way

    why = giving_way.paused(now)
    for i in checks._on(checks._load(store)):
        looks = i.get("looks") if isinstance(i.get("looks"), dict) else {}
        n = int(looks.get("n") or 0) if looks.get("day") == today.isoformat() else 0
        end = checks._here(store, checks.last_call(store, i, now), now).date()
        how = [] if i.get("open") else [f"until {_day(end, today)}"]
        if why:
            how.append(f"paused{giving_way.until_text(store, why, now)} for Claude's limit")
        else:
            how.append("looked once today" if n == 1 else f"looked {n} times today" if n else "not looked yet today")
        yield Watched(f"{i['name']} ({', '.join(how)})", None if i.get("open") else end, 0)


def _bills(store: Store, now: datetime, today: date) -> Iterator[Watched]:
    from . import bills

    found = bills.due(store, today)
    for row in found[:2]:
        yield Watched(f"an unpaid bill: {row['what']}", min(date.fromisoformat(row["date"]), today) if row["state"] == "overdue"
                      and row["date"] else date.fromisoformat(row["date"]) if row["date"] else today)
    if len(found) > 2:
        yield Watched(f"{plural(len(found) - 2, 'more unpaid bill')}", today + timedelta(days=1))


def _waits(store: Store, now: datetime, today: date) -> Iterator[Watched]:
    from . import loose_ends

    reminders = loose_ends._reminders(store)
    for w in loose_ends._oldest([w for w in loose_ends._state(store)["waits"] if w["state"] == "open"]):
        if w["kind"] == "cancellation":
            yield Watched(f"that {w['who']} " + ("charged you after cancelling" if w.get("charge") else "really stops charging"),
                          today if w.get("charge") else None)
            continue
        thing = loose_ends._thing(w)
        what = f"the refund for {thing}" if w["kind"] == "refund" and thing else f"the refund from {w['who']}" \
            if w["kind"] == "refund" else f"an answer from {w['who']}{loose_ends._about(w, 'to')}" if w["kind"] == "answer" \
            else f"{thing or 'news'} from {w['who']}"
        last, since = loose_ends.due(w, reminders), loose_ends._begins(w, reminders)
        if last is None:
            how = "" if since else "once you've handed it in"
        elif last < today:
            how = f"late, expected by {_day(last, today)}"
        elif w.get("guessed") and since and since <= today:
            how = f"day {(today - since).days + 1} of about {(last - since).days}"
        else:
            how = f"expected by {_day(last, today)}"
        # errands: a late one is something to act on today, but after what happens today
        yield Watched(what + (f" ({how})" if how else ""), max(last, today) if last else None, 2)


def _parcels(store: Store, now: datetime, today: date) -> Iterator[Watched]:
    from . import errands
    from .mentions import is_out

    rest, named = [], False
    for p in errands._current(errands._parcels_state(store.root)["parcels"], today):
        if p.get("status") == "delivered" or errands._came(p) or is_out(store, f"parcel:{p['id']}"):
            continue
        eta, by = errands._day(p.get("eta")), errands._day(p.get("collect_by"))
        name = _parcel(errands._what(p))
        if p.get("status") == "ready":
            yield Watched(f"{name} (ready to collect{f', until {_day(by, today)}' if by else ''})", max(by or today, today))
        elif p.get("status") == "out_for_delivery" and str(p.get("updated"))[:10] == today.isoformat():
            yield Watched(f"{name} (comes today)", today)
        elif p.get("status") in ("failed", "customs", "delayed"):
            yield Watched(f"{name} ({errands.WORDS[p['status']]})", today)
        elif eta and today <= eta <= today + timedelta(days=1):
            yield Watched(f"{name} (comes {_day(eta, today)})", eta)
        else:
            rest.append(p)
            continue
        named = True
    if len(rest) == 1:
        eta = errands._day(rest[0].get("eta"))
        word = errands.WORDS.get(str(rest[0].get("status")), "on its way")
        how = f"expected {_by(eta, today)}" if eta and eta > today else word
        yield Watched(f"{_parcel(errands._what(rest[0]))} ({how})", eta if eta and eta > today else today + timedelta(days=7))
    elif rest:
        days = [d for p in rest if (d := errands._day(p.get("eta"))) and d > today]
        yield Watched(f"{len(rest)} {'other ' if named else ''}parcels on their way", min(days, default=today + timedelta(days=7)))


def _parcel(what: str) -> str:
    """"Kettle from Example Shop" as it goes on in a line."""
    return what if what[:2] == "a " or what[1:2].isupper() else what[:1].lower() + what[1:]


def _dates(store: Store, now: datetime, today: date) -> Iterator[Watched]:
    """Trials, renewals and last days within a month, and documents that run out within four."""
    from . import brief

    for c in brief.coming(store, today, FAR):
        far = c.key.startswith("doc:") and c.what.endswith(" expires")
        if not far and (c.when - today).days > NEAR:
            continue
        when = _by(c.when, today)
        if far:
            what = f"{c.what.removesuffix(' expires')} (runs out {when})"
        elif c.key.startswith("doc:"):
            what = f"{c.what.removesuffix(' due')} (due {when})"
        elif m := re.fullmatch(r"free trial of (.+) turns paid", c.what):
            what = f"the {m[1]} trial (turns paid {when})"
        else:
            what = f"{c.what}, {when}"
        yield Watched(what, c.when)
