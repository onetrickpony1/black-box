"""What is about to leave the owner's bank account, so there is enough on it: one message a month, a few days before the
first payment, and "what leaves my account this month?".

It is put together from the subscriptions and monthly bills in the mail (errands.py), the unpaid bills a company will try
to collect again (bills.py), and the fixed payments no email tells of, such as rent, which the owner names in the chat.
Those are kept in ``money.json`` in the data folder, with how far ahead the owner has been told. black-box never sees the
account itself.

An amount is only ever what was last taken, what an email announced or what the owner said; otherwise the message says
that it isn't known. Currencies are never added up together.

The message covers a round: a month from the day after the longest gap between the monthly payments, so rent on the 30th
and the internet on the 2nd are one round, whatever the calendar says.
"""

from __future__ import annotations

import json
import re
import uuid
from calendar import monthrange
from datetime import date, datetime, timedelta

from . import bills, mailreceipts
from .errands import (
    DOMAIN, LINES_OF, OVERDUE, PERIODS, _anchor, _day, _event_of, _facts, _find_charged, _fits, _key, _load, _mail, _money,
    _receipts, _row_event, _save, _service, _step, _subs_state, _when, is_live, label, next_charge)
from .store import FilingError, Store

FILE = "money.json"
JOB = "money"
LEAD = timedelta(days=3)  # the message goes this long before the last day to move money
SHORT_ROUND = timedelta(days=10)  # with less than this left of a round, the next one goes in the same message
BOUNCED_FOR = timedelta(days=40)  # a payment that bounced this recently is named: the last round's
EVERY = (*PERIODS, "quarterly")
OFTEN = {"weekly": "a week", "monthly": "a month", "quarterly": "every three months", "yearly": "a year"}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
NAMES_SHOWN = 8
WRITTEN_LATE = 7  # days between a charge and the email about it
ONE_CHARGE = 3  # the same amount in two emails this many days apart is one charge
AROUND = 10  # days a charge may be off the day it was expected, and 3 for a weekly one
COUNT = {2: "two", 3: "three", 4: "four", 5: "five"}


# the file

def _state(store: Store) -> dict:
    state = _load(store.root / FILE, {})
    fixed = state.get("fixed")
    state["fixed"] = [f for f in fixed if isinstance(f, dict) and _day(f.get("from")) and f.get("name") and f.get("id")
                      and f.get("every") in EVERY] if isinstance(fixed, list) else []
    return state


def without(now: bytes, was: bytes | None) -> tuple[bytes, int]:
    """The file for `!forget`: fixed payments added since are gone, changed ones as they were. How far the owner was told
    stays, or they would be told again. Also gives how many went."""
    try:
        state, old = json.loads(now), json.loads(was or b"{}")
        before = {f["id"]: f for f in old.get("fixed") or []}
        fixed = list(state.get("fixed") or [])
    except (ValueError, KeyError, TypeError, AttributeError):  # broken: as it was, or empty
        return was or b"{}\n", 0
    state["fixed"] = [before[f.get("id")] for f in fixed if f.get("id") in before]
    return (json.dumps(state, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), len(fixed) - len(state["fixed"])


# fixed payments, in the owner's words

def _words(text: str) -> set[str]:
    found = {LINES_OF.get(w, w) for w in re.findall(r"[^\W_]+", text.casefold())}
    return found - {"the", "my", "a", "an", "for", "on", "bill", "payment", "subscription"}


def _fixed_named(fixed: list[dict], name: str, whole: bool) -> list[dict]:
    """The fixed payments a name means. With whole (a new one by the look of it), only one called just that."""
    want = _words(name)
    return [f for f in fixed if _key(f["name"]) == _key(name)] or [
        f for f in fixed if want and not whole and want <= _words(f["name"])]


def _same_as(fixed: dict, subs: list[dict]) -> list[dict]:
    """The subscriptions from the mail that a fixed payment may be: the owner says "health insurance"."""
    want = _words(fixed["name"])
    return [s for s in subs if want and want <= _words(f"{name_of(s)} {s.get('merchant', '')} {s.get('item', '')}")]


def _replaced(fixed: list[dict], subs: list[dict]) -> set[str]:
    """The keys of the subscriptions that the owner's own word counts instead of."""
    return {same[0]["key"] for f in fixed if len(same := _same_as(f, subs)) == 1}


def set_fixed(store: Store, name: str, amount: float | None = None, day: str = "", every: str = "", currency: str = "",
              drop: bool = False, new_name: str = "", now: datetime | None = None) -> str:
    """Adds, changes or drops a fixed payment. What isn't given stays, or is guessed and said. Returns what to say."""
    from .mail import CURRENCIES, clean_line
    from .redact import redact

    now = now or datetime.now()
    today = _today(store, now)
    name, new_name = (clean_line(redact(n), 40) for n in (name, new_name))
    if not name:
        raise FilingError("say what the payment is for")
    if amount is not None and not 0 < amount < 1e7:
        raise FilingError("the amount must be more than nothing")
    every = every.strip().casefold()
    if every and every not in EVERY:
        raise FilingError(f"every must be one of {', '.join(EVERY)}")
    currency = CURRENCIES.get(currency.strip(), currency.strip()).upper()
    if currency and not re.fullmatch(r"[A-Z]{3}", currency):
        raise FilingError("currency is three letters, such as EUR")
    with store.locked():
        state = _state(store)
        found = _fixed_named(state["fixed"], name, amount is not None and bool(day.strip()))
        if len(found) > 1:
            raise FilingError("more than one fits: " + ", ".join(f["name"] for f in found))
        if drop:
            if not found:
                raise FilingError(f"no fixed payment fits {name!r}. There is: "
                                  + (", ".join(f["name"] for f in state["fixed"]) or "none")
                                  + ". One read from the mail goes with forget_subscription")
            state["fixed"].remove(found[0])
            _keep(store, state, f"Dropped a fixed payment: {found[0]['name']}")
            return f"Dropped: {found[0]['name']}"
        item = found[0] if found else {"id": uuid.uuid4().hex[:6], "name": name, "amount": None, "currency": "EUR",
                                       "every": "monthly", "from": "", "day": 0}
        guessed = not found and not day.strip()
        if not found:
            state["fixed"].append(item)
        item["name"] = new_name or item["name"]
        item["amount"] = round(float(amount), 2) if amount is not None else item["amount"]
        item["currency"] = currency or item["currency"]
        moved = every and every != item["every"]
        item["every"] = every or item["every"]
        if day.strip() or moved or not item["from"]:
            first, anchor = _first(day.strip() or (item["from"] if item["from"] else "1"), item["every"], today)
            item.update({"from": first.isoformat(), "day": anchor})
        _keep(store, state, f"Fixed payment: {item['name']}")
        subs = _same_as(item, _subs(store))
    nxt = next(iter(_dates(item, today, today + timedelta(days=800))), today)
    said = f"{'Changed' if found else 'Added'}: {item['name']}, " \
           f"{_money(item['amount'], item['currency']) or 'amount not known'} {OFTEN[item['every']]}, " \
           f"next on {nxt:%a} {nxt.day} {nxt:%b}"
    if others := [f["name"] for f in state["fixed"] if f is not item]:
        said += f" (beside {', '.join(others)})"
    if guessed:
        said += ". No day was given, so this is a guess: say which day you took"
    if len(subs) == 1:
        said += f". It counts instead of what the mail says about {name_of(subs[0])}"
    elif subs:
        said += (f". The mail has {' and '.join(name_of(s) for s in subs)} as well, and those still count: if this is one "
                 "of them, change its name to that one's")
    return said


def _first(day: str, every: str, today: date) -> tuple[date, int]:
    """The first time from today on, and the day of the month it keeps to. day: "1", "last", "fri" or YYYY-MM-DD."""
    text = day.casefold()
    if exact := (_day(text) if re.fullmatch(r"\d{4}-\d\d-\d\d", text) else None):
        return exact, exact.day
    if every == "weekly" and text[:3] in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(text[:3]) - today.weekday()) % 7), 0
    number = 31 if text == "last" else int(m[1]) if (m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", text)) else 0
    if not 1 <= number <= 31:
        raise FilingError("day is a day of the month (1 to 31, or last), a weekday for a weekly one, or YYYY-MM-DD; "
                          f"not {day!r}")
    first = today.replace(day=min(number, monthrange(today.year, today.month)[1]))
    return (first if first >= today else _next(first, "monthly", number)), number


def _next(day: date, every: str, anchor: int) -> date:
    if every == "quarterly":
        for _ in range(3):
            day = _step(day, "monthly", anchor)
        return day
    return _step(day, every, anchor)


def _walk(first: date, every: str, anchor: int, start: date, end: date) -> list[date]:
    out, day = [], first
    while day <= end:
        if day >= start:
            out.append(day)
        if every not in EVERY:
            break
        day = _next(day, every, anchor)
    return out


def _dates(item: dict, start: date, end: date) -> list[date]:
    first = _day(item["from"])
    return _walk(first, item["every"], int(item.get("day") or 0) or first.day, start, end)


def _keep(store: Store, state: dict, message: str) -> None:
    _save(store.root / FILE, state)
    store.commit(message)


def _today(store: Store, now: datetime) -> date:
    from . import travel

    return travel.local(now, travel.owner_zone(store.root, now)).date()


# what is taken when

def _subs(store: Store) -> list[dict]:
    return [{"key": _key(s["merchant"]), **s} for s in _subs_state(store.root)["subscriptions"] if s.get("merchant")]


def name_of(sub: dict) -> str:
    """What the subscription is called, in English where the company names its line in Dutch: "Telco mobile"."""
    return re.sub(r"(?i)\b(mobiel|thuis)\b", lambda m: LINES_OF[m[1].lower()], label(sub))


def _counts(sub: dict, today: date) -> bool:
    """Whether it is still being paid. A free trial that ended without a charge ever being seen isn't."""
    ended = _day(sub.get("trial_ends"))
    if ended and ended < today and not max(sub.get("last_charged") or "", sub.get("billed") or "") >= ended.isoformat():
        return (today - ended).days <= OVERDUE.get(sub.get("period", ""), 0)
    return is_live(sub, today)


def _first_of(sub: dict, start: date) -> tuple[date | None, int, bool]:
    """When it is next taken, the day of the month it keeps to, and whether that is a guess: a bill that never says when it
    is collected is expected a month after the last one, or after the day the last one bounced."""
    if known := next_charge(sub, start):
        return *known, False
    billed, bounced = _day(sub.get("billed")), _day(sub.get("bounced"))
    day = max((d for d in (billed, bounced) if d), default=None) if billed else None
    if day is None or sub.get("period") not in PERIODS:
        return None, 0, True
    anchor = _anchor(sub, day) if day == billed else day.day
    while day < start:
        day = _step(day, sub["period"], anchor)
    return day, anchor, True


def _bounced(sub: dict, subs: list[dict], owed: list[dict], today: date) -> date | None:
    """When a payment for it last bounced, by its own emails or else by a bill of that company's for the same thing."""
    days = [_day(sub.get("bounced"))]
    if not any(s.get("bounced") for s in subs if _key(s["merchant"]) == _key(sub["merchant"])):
        days += [_day(b.get("last")) for b in owed if b.get("failed") and b.get("state") not in ("not_mine", "ignored")
                 and mailreceipts._alike(str(b.get("company", "")), sub["merchant"])
                 and bills._overlap(str(b.get("what") or ""), name_of(sub))]
    return max((d for d in days if d and timedelta(0) <= today - d <= BOUNCED_FOR), default=None)


def payments(store: Store, start: date, end: date, today: date, all_of_it: bool = False) -> list[dict]:
    """What leaves the account from start to end (both included), soonest first. With all_of_it, what the owner told
    black-box to leave out is there as well."""
    from .mentions import read

    out = [] if all_of_it else read(store)["left_out"]
    subs, fixed = _subs(store), _state(store)["fixed"]
    owed = bills._state(store)["bills"]
    replaced = _replaced(fixed, subs)
    found = []
    for f in fixed:
        if f"fixed:{f['id']}" not in out:
            found += [{"when": d, "key": f"fixed:{f['id']}", "name": f["name"], "amount": f.get("amount"),
                       "currency": f.get("currency") or "", "every": f["every"]} for d in _dates(f, start, end)]
    for s in subs:
        if s["key"] in replaced or f"sub:{s['key']}" in out or not _counts(s, today):
            continue
        first, anchor, guess = _first_of(s, start)
        if first is None:
            continue
        # after a first month with a credit, or a changed plan, the next amount isn't known
        amount = s.get("amount") if s.get("times") != 0 else None
        found += [{"when": d, "key": f"sub:{s['key']}", "name": name_of(s), "amount": amount or None,
                   "currency": s.get("currency") or "", "every": s.get("period", ""), "merchant": s["merchant"],
                   "service": sorted(_service(s.get("item", ""))), "guess": guess,
                   "bounced": _bounced(s, subs, owed, today),
                   # these have a message of their own just before
                   "own": s.get("period") == "yearly" or d == _day(s.get("trial_ends"))}
                  for d in _walk(first, s.get("period", ""), anchor, start, end)]
    for b in owed:
        retry = _day(b.get("retry"))
        day = retry or _day(b.get("due"))
        if b["state"] == "open" and day and start <= day <= end:
            name = bills._name(b)
            if retry:
                name = f"{name[:-1]}, second try)" if name.endswith(")") else f"{name} (second try)"
            found.append({"when": day, "key": f"bill:{b['id']}", "name": name,
                          "amount": b["amount"], "currency": b["currency"], "every": "", "by_hand": not retry})
    return sorted(found, key=lambda p: (p["when"], p["name"].casefold()))


def total(found: list[dict]) -> dict[str, float]:
    """By currency, of what is known."""
    out: dict[str, float] = {}
    for p in found:
        if p["amount"] is not None:
            out[p["currency"] or "?"] = round(out.get(p["currency"] or "?", 0.0) + p["amount"], 2)
    return out


# the month's message

def bank_holiday(day: date) -> bool:
    """A weekday on which banks don't move money between them in the euro area."""
    if (day.month, day.day) in ((1, 1), (5, 1), (12, 25), (12, 26)):
        return True
    a, b, c = day.year % 19, day.year // 100, day.year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    n = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * n) // 451
    easter = date(day.year, (h + n - 7 * m + 114) // 31, (h + n - 7 * m + 114) % 31 + 1)
    return (day - easter).days in (-2, 1)


def last_day_to_pay_in(first: date) -> date:
    """The last banking day before a payment: money moved then is there in time."""
    day = first - timedelta(days=1)
    while day.weekday() >= 5 or bank_holiday(day):
        day -= timedelta(days=1)
    return day


def _round_day(found: list[dict]) -> int:
    """The day of the month a round starts on: the one after the longest gap between monthly payments. 0 with none."""
    days = sorted({p["when"].day for p in found if p["every"] == "monthly"})
    if not days:
        return 0
    gaps = [((day - days[n - 1]) % 31 or 31, -day) for n, day in enumerate(days)]
    return -max(gaps)[1]


def _round(store: Store, today: date) -> tuple[list[dict], date, date] | None:
    """The payments of the round to tell of next, and the first and last day it covers. None with nothing to tell."""
    told = _day(_state(store).get("told_until"))
    start = max(today, told or today) + timedelta(days=1)
    found = payments(store, start, start + timedelta(days=75), today)
    taken = [p for p in found if not p.get("by_hand")]
    if not taken:
        return None
    first = taken[0]["when"]
    anchor = _round_day(found) or first.day
    end = first
    while end - first < SHORT_ROUND or end.day != min(anchor, monthrange(end.year, end.month)[1]):
        end += timedelta(days=1)
    end -= timedelta(days=1)
    found = [p for p in found if p["when"] <= end]
    if all(p.get("own") or p.get("by_hand") for p in found):
        return None  # a yearly renewal by itself: errands.py says that one
    return found, start, end


def due(store: Store, today: date) -> tuple[list[dict], date, date] | None:
    """The round to tell of today, if this is the day."""
    found = _round(store, today)
    if found is None:
        return None
    first = next(p["when"] for p in found[0] if not p.get("by_hand"))
    return found if today >= last_day_to_pay_in(first) - LEAD else None


def ahead(store: Store, now: datetime) -> tuple[str | None, tuple[date, date] | None]:
    """The month's message, when it is time for it, and the days it covers, for `told` once it has gone out."""
    today = _today(store, now)
    found = due(store, today)
    return (message(found[0], today), found[1:]) if found else (None, None)


def told(store: Store, days: tuple[date, date], now: datetime) -> None:
    with store.locked():
        state = _state(store)
        state.update(told_from=days[0].isoformat(), told_until=days[1].isoformat(), told_on=_today(store, now).isoformat())
        _keep(store, state, "Told you what leaves your account")


def says_today(store: Store, today: date) -> tuple[date, date] | None:
    """The days covered by the month's message, when it went out today or is still to come today: the brief needn't say
    one of its payments too."""
    from .schedule import Schedule, runs_on

    try:
        state = _state(store)
        if state.get("told_on") == today.isoformat():
            return date.fromisoformat(state["told_from"]), date.fromisoformat(state["told_until"])
        job = Schedule(store).jobs()[JOB]
        if job.get("off") or not runs_on(job["days"], today) or today.isoformat() in (job.get("skip") or []):
            return None
        found = due(store, today)
        return found[1:] if found else None
    except Exception:  # noqa: BLE001 - said twice is better than not at all
        return None


def _join(parts: list[str]) -> str:
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]


def _names(found: list[dict]) -> list[str]:
    """Each payment once, and plans of one service together: "two film plans"."""
    out: list[str] = []
    seen: set[str] = set()
    for p in found:
        if p["key"] in seen:
            continue
        same = {q["key"]: q for q in found if p.get("service") and q.get("service") == p["service"]
                and _key(q["merchant"]) == _key(p["merchant"])}
        word = next((w for w in p["name"].split() if w.casefold() in (p.get("service") or [])), "")
        if len(same) > 1 and word and not DOMAIN.search(p["name"].lower()):
            seen |= set(same)
            out.append(f"{COUNT.get(len(same), str(len(same)))} {word} plans")
        else:
            seen.add(p["key"])
            out.append(p["name"])
    return out


def _span(first: date, last: date) -> str:
    if first == last:
        return f"on {first:%a} {first.day} {first:%b}"
    return f"{first.day}" + ("" if first.month == last.month else f" {first:%b}") + f" to {last.day} {last:%b}"


def message(found: list[dict], today: date) -> str:
    """"💳 EUR 812.00 leaves your account 4 to 14 Jan: internet, rent and two film plans. Have it there by Thu 31
    Dec.\""""
    taken = [p for p in found if not p.get("by_hand")]
    names = _names(taken)
    if len(names) > NAMES_SHOWN:
        names = [*names[:NAMES_SHOWN - 1], f"{len(names) - NAMES_SHOWN + 1} more"]
    unknown = [p["name"] for p in {p["key"]: p for p in taken if p["amount"] is None}.values()]
    sums = " and ".join(_money(v, cur if cur != "?" else "") for cur, v in sorted(total(taken).items()))
    span = _span(taken[0]["when"], taken[-1]["when"])
    if sums:  # how much comes first: a locked phone shows little more
        verb = "leave" if len(total(taken)) > 1 else "leaves"
        text = f"💳 {'At least ' if unknown else ''}{sums} {verb} your account " \
               f"{span}: {_join(names)}."
        text += f" I don't know how much {_join(unknown)} will be." if unknown else ""
    else:
        text = f"💳 Leaving your account {span}: {_join(names)}. I don't know how much."
    by = _when(last_day_to_pay_in(taken[0]["when"]), today) if last_day_to_pay_in(taken[0]["when"]) > today else "today"
    by = by.removeprefix("on ")
    bounced = sorted({p["key"]: (p["bounced"], p["name"]) for p in taken if p.get("bounced")}.values())
    if bounced:
        said = _join([f"{name}{' bounced' if not n else ''} on {day.day} {day:%b}" for n, (day, name) in
                      enumerate(bounced)]) if len(bounced) < 3 else f"{_join([n for _, n in bounced])} bounced last time"
        text += f" {said}, so top up by {by}."
    else:
        text += f" Have it there by {by}."
    for p in found:
        if p.get("by_hand"):
            text += f" Yours to pay: {p['name']}" + (f", {_money(p['amount'], p['currency'])}" if p["amount"] else "") \
                + f", by {_when(p['when'], today).removeprefix('on ')}."
    return text


# for the chat

def spent(store: Store, start: date, end: date, by: str = "category") -> dict[str, object]:
    """For "how much did I spend?": the receipts between two days, by category, merchant or month, with the total of
    each currency worked out here, and how much of it came back as refunds."""
    if by not in ("category", "merchant", "month"):
        raise ValueError("by must be category, merchant or month")
    groups: dict[str, dict[str, float]] = {}
    paid: dict[str, float] = {}
    back: dict[str, float] = {}
    count = 0
    from . import owed

    parts, others = owed.shares(store), {}  # what other people owe the owner of a receipt isn't the owner's spending
    names: dict[str, str] = {}  # one shop under two spellings is one line
    for row in store.ledger():
        if not start.isoformat() <= row.get("date", "") <= end.isoformat():
            continue
        try:
            amount = float(row.get("total") or 0)
        except ValueError:
            continue
        currency = row.get("currency") or "EUR"
        if theirs := round(amount - owed.own(row, parts), 2):
            others[currency] = others.get(currency, 0.0) + theirs
            amount = owed.own(row, parts)
        name = row["date"][:7] if by == "month" else (row.get(by) or "(none)")
        if by == "merchant":
            name = names.setdefault(_key(name) or name, name)
        group = groups.setdefault(currency, {})
        group[name] = group.get(name, 0.0) + amount
        side = paid if amount >= 0 else back
        side[currency] = side.get(currency, 0.0) + abs(amount)
        count += 1
    out: dict[str, object] = {
        "from": start.isoformat(), "to": end.isoformat(), "receipts": count,
        "in_all": {cur: round(sum(g.values()), 2) for cur, g in groups.items()},
        "totals": {cur: {k: round(v, 2) for k, v in sorted(g.items(), key=lambda kv: -kv[1])}
                   for cur, g in groups.items()}}
    if others:
        out["others_part_left_out"] = {cur: round(v, 2) for cur, v in others.items()}
    if back:
        out["refunds_taken_off"] = {cur: round(v, 2) for cur, v in back.items()}
        out["paid_before_refunds"] = {cur: round(v, 2) for cur, v in paid.items()}
    return out


def _apart(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _taken(store: Store, subs: list[dict], first: date, end: date, now: datetime) -> list[dict]:
    """What the receipts and the emails show was taken for these subscriptions from first to end, and the bills of those
    that no charge is ever seen of. `of` has the keys of the subscriptions it can be: more than one when nothing tells
    them apart."""
    by_mail, by_file = _receipts(store)
    files, events = set(), []
    for row in store.ledger():
        file = mailreceipts._sidecar(row.get("file", ""))
        files.add(file)
        if ev := _row_event(row, by_file.get(file), now, True):
            events.append((ev, ""))
    until = datetime.combine(end + timedelta(days=WRITTEN_LATE), datetime.max.time())
    for r in _mail(store.root, until, (end - first).days + WRITTEN_LATE):
        receipt = by_mail.get(str(r.get("msgid"))) or {}
        if mailreceipts._sidecar(str(receipt.get("file") or "")) not in files:  # else it is in the ledger
            events += [(ev, r["id"]) for fact in _facts(r, "charge") if (ev := _event_of(fact, r, None, now))]
    out: list[dict] = []
    for ev, email in events:
        got, bill, amount = ev["at"][:10], ev["state"] == "upcoming", ev["amount"]
        day = ev["date"] if ev["date"] and ev["date"] <= got and not bill else got
        if not first.isoformat() <= day <= end.isoformat() or ev["trial_ends"] >= day \
                or ev["state"] not in ("paid", "upcoming"):
            continue
        sub = _find_charged(subs, ev)
        fits = [sub] if sub else [s for s in subs if _fits(s, ev)]
        near = sub and amount and sub.get("amount") and abs(amount - sub["amount"]) <= 0.3 * sub["amount"]
        if not fits or not (_service(ev["item"]) or ev["period"] or ev.get("category") == "subscriptions" or near):
            continue  # something else from that company
        if bill and (sub is None or sub.get("last_charged") != ""):
            continue  # its charges are what counts
        of = {s["key"] for s in fits}
        if email and any(c["of"] & of and c["email"] != email and _apart(c["date"], day) <= (AROUND if bill else ONE_CHARGE)
                         and (bill or None in (c["amount"], amount) or abs(c["amount"] - amount) < 0.005) for c in out):
            continue  # a second email about one charge
        out.append({"date": day, "name": name_of(sub or ev), "amount": amount, "currency": ev["currency"], "of": of,
                    "email": email, "bill": bill})
    return out


def _expected(sub: dict, first: date, end: date, today: date) -> list[date]:
    """The days from first to end, before today, on which a subscription was due by its last charge: back to when it was
    first heard of, and on from there while it still counts."""
    last, period = _day(sub.get("last_charged")), sub.get("period", "")
    if last is None or period not in PERIODS:
        return []
    anchor, since = _anchor(sub, last), _day(sub.get("since")) or last
    days, day = [], _back(last, period, anchor)
    while day > since and day >= first:
        days.append(day)
        day = _back(day, period, anchor)
    if _counts(sub, today):
        renews = _day(sub.get("renews")) or last  # a longer time was paid for
        days += [d for d in _walk(last, period, anchor, renews, today - timedelta(days=1)) if d > last]
    return [d for d in days if first <= d <= end]


def _back(day: date, period: str, anchor: int) -> date:
    if period == "weekly":
        return day - timedelta(weeks=1)
    before = day.replace(day=1, year=day.year - 1) if period == "yearly" else day.replace(day=1) - timedelta(days=1)
    return before.replace(day=min(anchor, monthrange(before.year, before.month)[1]))


def _gone(store: Store, first: date, end: date, today: date, now: datetime) -> tuple[list[dict], list[dict]]:
    """What left the account from first to end, and the charges that were due then but that no email or receipt shows."""
    fixed, subs = _state(store)["fixed"], _subs(store)
    ended = [{"key": key, **was} for key, was in (_subs_state(store.root).get("cancelled") or {}).items()
             if was.get("merchant") and key not in {s["key"] for s in subs}]
    replaced = _replaced(fixed, subs) | {s["key"] for f in fixed for s in _same_as(f, ended)}
    wide = timedelta(days=AROUND)
    seen = [c for c in _taken(store, subs + ended, first - wide, end + wide, now) if not c["of"] <= replaced]
    unseen = []
    for s in subs:
        if s["key"] in replaced:
            continue
        mine = [c for c in seen if s["key"] in c["of"]]
        bill = not s.get("last_charged")
        day, amount = (s.get("billed"), s.get("amount")) if bill else (s["last_charged"], s.get("last_amount"))
        if day and not any(c["date"] == day or _apart(c["date"], day) <= ONE_CHARGE and c["amount"] in (None, amount)
                           for c in mine):
            mine.append({"date": day, "name": name_of(s), "amount": amount, "currency": s.get("currency"), "bill": bill,
                         "of": {s["key"]}})
            seen.append(mine[-1])
        unseen += [{"date": d.isoformat(), "name": name_of(s), "currency": s.get("currency"),
                    "amount": s.get("last_amount") if s.get("times") != 0 else None} for d in _expected(s, first, end, today)
                   if all(_apart(c["date"], d.isoformat()) > (3 if s["period"] == "weekly" else AROUND) for c in mine)]
    gone = [{"date": c["date"], "name": c["name"], "amount": c["amount"], "currency": c["currency"],
             **({"only_the_bill_was_seen": True} if c["bill"] else {})}
            for c in seen if first.isoformat() <= c["date"] <= end.isoformat()]
    gone += [{"date": d.isoformat(), "name": f["name"], "amount": f.get("amount"), "currency": f.get("currency"),
              "as_the_owner_said": True} for f in fixed for d in _dates(f, first, min(end, today - timedelta(days=1)))]
    return sorted(gone, key=lambda g: g["date"]), sorted(unseen, key=lambda g: g["date"])


def month(store: Store, which: str = "", now: datetime | None = None) -> dict[str, object]:
    """For "what leaves my account this month?": what is still to come and what went already. which: YYYY-MM, or "" for
    this month."""
    now = now or datetime.now()
    today = _today(store, now)
    try:
        first = date.fromisoformat(f"{which.strip()[:7]}-01") if which.strip() else today.replace(day=1)
    except ValueError:
        raise FilingError(f"month is YYYY-MM, not {which!r}") from None
    end = _next(first, "monthly", 1) - timedelta(days=1)

    def row(p: dict) -> dict:
        return {k: v for k, v in {
            "date": p["when"].isoformat(), "name": p["name"], "amount": p["amount"], "currency": p["currency"],
            "amount_not_known": p["amount"] is None, "date_is_a_guess": bool(p.get("guess")),
            "bounced_last_time": str(p.get("bounced") or "")}.items() if v not in (None, "", False)}

    out: dict[str, object] = {"month": first.isoformat()[:7]}
    coming = payments(store, max(first, today), end, today, True) if end >= today else []
    taken, by_hand = ([p for p in coming if bool(p.get("by_hand")) is hand] for hand in (False, True))
    out["still_to_leave"], out["still_to_leave_in_all"] = [row(p) for p in taken], total(taken)
    if by_hand:
        out["to_pay_themselves"] = [row(p) for p in by_hand]
    if first <= today:
        out["gone_already"], unseen = _gone(store, first, end, today, now)
        if unseen:
            out["due_but_not_seen"] = unseen
    out["fixed_payments"] = [{k: f.get(k) for k in ("name", "amount", "currency", "every", "day") if f.get(k)}
                             for f in _state(store)["fixed"]]
    return out
