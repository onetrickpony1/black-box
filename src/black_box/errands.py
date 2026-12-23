"""Parcels and subscriptions, kept from the facts the mail sorter reads out of each email and from the receipts ledger.

No Claude run happens here: the minute tick reads the last week of ``mail/YYYY/MM/DD.jsonl`` for records with
``facts`` (a list of typed dicts, mail.FACT_KINDS), merges them into ``parcels.json`` and ``subscriptions.json`` in the
data folder, and tells the chat about what changed. A record without facts is skipped.

A parcel is often written about twice, by the shop (which names the thing) and by the carrier (which has the number and
knows what happens next), minutes apart. `_join` makes them one. News waits a few minutes, so that several parcels go
in one message and a missed delivery isn't offered help the carrier has already given.

A subscription is known by its merchant, the mail account it is paid from and what it is for: two accounts with one
service are two, and so are two domains at one registrar, but a change of plan isn't. Only money that was taken counts
as a charge: never a payment that failed, or a bill still to come. The first time, the list is filled from everything
there is, quietly.

Amounts are never guessed: they come from a charge fact or a ledger row, or are left out.

Each message is queued in the file first (``tell``), sent outside the data folder's lock, and only then marked as
told, so a message that couldn't be sent is tried again at the next tick, for a day.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from .store import FilingError, Store, plural

PARCELS = "parcels.json"
SUBSCRIPTIONS = "subscriptions.json"
SCAN_DAYS = 7  # how far back the mail is read for facts
FRESH = timedelta(hours=24)  # mail first seen longer ago than this is filed quietly
TELL_FOR = timedelta(hours=24)  # a message that couldn't be sent is tried again for this long
KEEP_SEEN = timedelta(days=30)  # how long a record's id is remembered as read
STALE_DAYS = 21  # a parcel with no news for this long, or this long after the day it was due, drops off
FARTHEST = timedelta(days=300)  # an expected day later than this is a misread one
READY_FOR = 14  # days a parcel waiting to be collected is said each morning, when nobody says how long it is kept
DELIVERED_DAYS = 3  # a delivered parcel stays this long
AWAY_DAYS = 90  # and one that came while the owner was away until they are home, or this long
RENEWAL_DAYS = 3  # warning before a yearly renewal
TRIAL_DAYS = 1  # warning before a free trial turns paid
WARN_HOURS = (9, 22)  # messages only go out between these hours, where the owner is
GATHER = timedelta(minutes=10)  # news of a parcel waits this long after its email, for others to go with it
MISSED_WAIT = timedelta(minutes=30)  # a missed delivery waits longer: the carrier often settles it by itself
SAME_SCAN = timedelta(minutes=20)  # the shop's and the carrier's email about one event come this close together
HEADS_UP_FOR = timedelta(days=120)  # how long after a payment bounced its next ones are mentioned beforehand
OVERDUE = {"weekly": 7, "monthly": 14, "yearly": 45}  # days after a charge that didn't come: it has probably ended
TWICE_SEEN = 2  # charges of the same amount before a higher one counts as a price rise

STATUSES = ("ordered", "shipped", "out_for_delivery", "delivered", "delayed", "customs", "failed", "to_pickup",
            "ready")
PROBLEMS = ("delayed", "customs", "failed")
TOLD = ("out_for_delivery", "delivered", "to_pickup", "ready", *PROBLEMS)  # the changes worth a message
MISSED = ("failed", "to_pickup")
WORDS = {"ordered": "ordered", "shipped": "on its way", "out_for_delivery": "out for delivery today",
         "delivered": "delivered", "delayed": "delayed", "customs": "held at customs", "failed": "delivery failed",
         "to_pickup": "going to a pick-up point", "ready": "ready to collect"}
CARRIER = re.compile(r"(?i)^(?:dhl|ups|fedex|dpd|gls|maltapost|postnl|royal ?mail|evri|aramex|bpost|budbee|"
                     r"trunkrs|homerr|hermes|yodel|cirro|tnt|mondial ?relay|inpost)(?![a-z])")
# numbers that can only be a parcel's, as carriers put them in a subject
TRACKING = re.compile(r"\b(?:J[JV][A-Z]{1,2}\d{10,30}|3S[A-Z0-9]{9,20}|1Z[A-Z0-9]{16}|[A-Z]{2}\d{9}[A-Z]{2})\b")
PERIODS = ("weekly", "monthly", "yearly")
PER_MONTH = {"weekly": 52 / 12, "monthly": 1.0, "yearly": 1 / 12}
PER = {"weekly": "a week", "monthly": "a month", "yearly": "a year"}
MONTHLY_GAP = (26, 35)  # days between charges for receipts alone to count as a monthly subscription
MONTHLY_RUN = 3  # that many charges in a row, the same amount


# reading the mail

def _mail(root: Path, now: datetime, days: int = SCAN_DAYS) -> list[dict]:
    """Mail records from the last `days` days, oldest first."""
    out = []
    for back in range(days, -1, -1):
        day = now.date() - timedelta(days=back)
        path = root / "mail" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}.jsonl"
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                out.append(row)
    return sorted(out, key=lambda r: str(r.get("time")))


def _facts(record: dict, kind: str) -> list[dict]:
    facts = record.get("facts")
    if not isinstance(facts, list):
        return []
    return [f for f in facts if isinstance(f, dict) and f.get("kind") == kind]


def _fresh(record: dict, now: datetime) -> bool:
    """Whether a record is news: seen in the last day and not from a backfill."""
    if record.get("backfill"):
        return False
    try:
        return now - datetime.fromisoformat(str(record.get("seen"))) <= FRESH
    except (TypeError, ValueError):
        return False


# small helpers

def _text(value: object, limit: int) -> str:
    from .mail import clean_line

    return clean_line(value, limit) if isinstance(value, str) else ""


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _amount(value: object) -> float | None:
    """A number from a fact or the ledger, or None. Never a guess."""
    from .mail import plain_number

    if isinstance(value, bool):
        return None
    try:
        number = float(plain_number(value) if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return None
    return round(number, 2) if math.isfinite(number) and number >= 0 else None


LEGAL = frozenset("ltd limited inc llc gmbh bv nv sarl sa plc eu ireland europe international com nl de mt "
                  "couk".split())


def _key(text: str) -> str:
    """What two spellings of a name have in common: "Netflix.com" and "NETFLIX" are one merchant, and so are
    "Anthropic Ireland, Limited" and "Anthropic", "AMAZON EU SARL" and "Amazon.nl"."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"\b(\w)\.(?=\w\b)", r"\1", text.lower()))
    while len(words) > 1 and words[-1] in LEGAL:
        words.pop()
    return "".join(words)


def _money(amount: float | None, currency: str) -> str:
    if amount is None:
        return ""
    return f"{currency} {amount:.2f}".strip()


def _when(day: date, today: date) -> str:
    gap = (day - today).days
    return "today" if gap == 0 else "tomorrow" if gap == 1 else f"on {day:%a} {day.day} {day:%b}"


def _step(day: date, period: str, anchor: int) -> date:
    from .schedule import next_repeat

    if period == "weekly":
        return day + timedelta(weeks=1)
    return next_repeat(datetime.combine(day, datetime.min.time()), period, anchor).date()


def _anchor(sub: dict, day: date) -> int:
    """The day of the month a subscription keeps to, seen from a day it is taken on: after 31 January, 28 February still
    means the 31st."""
    kept = sub.get("day") or 0
    return kept if kept > day.day and (day + timedelta(days=1)).month != day.month else day.day


def _keep_day(sub: dict, before: str, day: str) -> None:
    """Notes the day of the month, now that it was taken again. before: the last time, "" when there was none."""
    if last := _day(before):
        sub.setdefault("day", last.day)  # one from before the day was kept
    else:
        sub.pop("day", None)
    sub["day"] = _anchor(sub, date.fromisoformat(day))


# the files

def _load(path: Path, default: dict) -> dict:
    """The file's state, or `default` when there is none. A broken file (a hand edit gone wrong) raises, so it is
    never quietly replaced."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise FilingError(f"{path.name} can't be read ({exc}). Fix or move it; black-box won't overwrite it.") \
            from None
    if not isinstance(data, dict):
        raise FilingError(f"{path.name} should hold an object. Fix or move it; black-box won't overwrite it.")
    return data


def _save(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _parcels_state(root: Path) -> dict:
    state = _load(root / PARCELS, {})
    state.setdefault("parcels", [])
    state.setdefault("seen", {})
    return state


def _subs_state(root: Path) -> dict:
    state = _load(root / SUBSCRIPTIONS, {})
    state.setdefault("subscriptions", [])
    state.setdefault("forgotten", {})
    state.setdefault("seen", {})
    return state


def _queue(item: dict, key: str, text: str, now: datetime, offer: str = "") -> bool:
    """Queues a message about `item` once: False when it was told or queued already. offer is the errand to offer
    with it: "redelivery", "away" to move a delivery, or "trial" or "renewal" to cancel."""
    if key in item.setdefault("told", []) or key in item.setdefault("tell", {}):
        return False
    item["tell"][key] = {"text": text, "at": now.isoformat(timespec="minutes"), **({"offer": offer} if offer else {})}
    return True


def _offer(store: Store, item: dict, key: str, now: datetime) -> dict | None:
    """The errand offered with a queued message, or None."""
    from . import offers

    kind = item["tell"][key].get("offer")
    if kind == "redelivery":
        return offers.redelivery(item, key, now) if item.get("status") == "failed" else None
    if kind == "away" and (eta := _day(item.get("eta"))):
        from . import trips

        span = trips.on(store.root, eta, now)
        return offers.move_delivery(item, eta, span) if span and item.get("status") != "delivered" else None
    if kind in ("trial", "renewal") and (ends := _day(key.partition(":")[2])):
        twins = [s for s in _subs_state(store.root)["subscriptions"] if label(s) == label(item)]
        name = label(item) + (f" (the account {item['account']})" if len(twins) > 1 else "")
        return offers.cancellation({**item, "merchant": name}, key, ends, kind == "trial", store, now)
    return None


def _forget_seen(seen: dict, now: datetime) -> None:
    oldest = (now - KEEP_SEEN).date().isoformat()
    for rid in [rid for rid, day in seen.items() if str(day) < oldest]:
        del seen[rid]


# parcels

def _carrier(name: str) -> str:
    """"DHL_CONNECT" and "DHL eCommerce" as one name, "dhl"; another company's as `_key` has it."""
    m = CARRIER.match(name.strip())
    return re.sub(r"\W", "", m.group().lower()) if m else _key(name)


def _sender_merchant(record: dict, carrier: str) -> str:
    """Who sent the email, as the shop, unless it was the carrier writing."""
    sender = _text(record.get("from_name"), 60)
    if re.match(r"(?i)\s*(?:re|fwd?|aw|antw|doorst)\s*:", str(record.get("subject", ""))):
        return ""  # a person passing it on
    if not sender or CARRIER.match(sender) or (_carrier(carrier) and _carrier(carrier) in _key(sender)):
        return ""
    return sender


ITEM_NOISE = frozenset("a an and the of for with order x1 x2 x3 x4 x5 x6 1 2 3 4 5 6 more items item".split())


def _words(item: str) -> set[str]:
    joined = re.sub(r"(\d) (?=(?:mm|cm|m|l|kg|g|ml|w|gb|tb)\b)", r"\1", item.lower())
    return set(re.findall(r"[^\W_]+", re.sub(r"\d{3}-\d{7}-\d{7}", "", joined))) - ITEM_NOISE


def _same_item(a: str, b: str) -> bool:
    """Whether two emails name one thing: "USB-C hub 4K HDMI" and "USB-C hub", but not a 2 m and a 3 m cable."""
    if _key(a) == _key(b):
        return bool(_key(a))
    x, y = _words(a), _words(b)
    if not x or not y or len(x & y) < 2 or len(x & y) / min(len(x), len(y)) < 0.75:
        return False
    sizes = [{w for w in s if any(c.isdigit() for c in w)} for s in (x - y, y - x)]
    return not (sizes[0] and sizes[1])


def _same_shop(a: str, b: str) -> bool:
    x, y = _key(a), _key(b)
    return not x or not y or x == y or min(len(x), len(y)) >= 4 and (x in y or y in x)


SEVERAL = re.compile(r"(?i)\bmore items?\b|\bitems\)|\band\b|,")


def _maybe_came(parcels: list[dict], p: dict) -> bool:
    """Whether a parcel the shop sent has probably come already, in a delivery the email described as "a notebook and 4
    more items": nothing says so, but nothing should be promised either."""
    return not p.get("tracking") and p.get("status") in ("ordered", "shipped") and any(
        o is not p and o.get("status") == "delivered" and o.get("updated", "") > p.get("updated", "")
        and _key(o.get("merchant", "")) == _key(p.get("merchant", "")) and SEVERAL.search(o.get("item", ""))
        for o in parcels)


def _find_parcel(parcels: list[dict], tracking: str, merchant: str, item: str, again: str = "") -> dict | None:
    """The parcel an email is about. again: the day before a delivery email, whose parcel the carrier may have reported
    delivered already."""
    if tracking:
        for p in parcels:
            if p.get("tracking") == tracking:
                return p
    if item:
        # the order email had no tracking number and the carrier's did: one parcel, if the item is the same
        for p in reversed(parcels):
            done = p.get("status") == "delivered" and not (again and p.get("updated", "") >= again)
            if (tracking and p.get("tracking")) or done:
                continue  # a delivered parcel is done with: the same thing ordered again is a new one
            if _same_item(p.get("item", ""), item) and (tracking or _same_shop(p.get("merchant", ""), merchant)):
                return p
    return None


def _event(status: str) -> str:
    return "missed" if status in MISSED else status


def _join(parcels: list[dict], parcel: dict, status: str, at: str) -> dict:
    """The shop writes about "USB-C hub" and the carrier about number JJD0001, minutes apart, on one event: they are
    one parcel. Only when just one fits."""
    if bool(parcel.get("tracking")) == bool(parcel.get("item")):
        return parcel
    when = datetime.fromisoformat(at)

    def fits(p: dict) -> bool:
        if p is parcel or bool(p.get("tracking")) == bool(p.get("item")) \
                or bool(p.get("tracking")) == bool(parcel.get("tracking")):
            return False
        near = (p.get("news") or {}).get(_event(status))
        a, b = _carrier(p.get("carrier", "")), _carrier(parcel.get("carrier", ""))
        return bool(near) and abs(when - datetime.fromisoformat(near)) <= SAME_SCAN \
            and bool(p.get("merchant") and parcel.get("merchant")) and (not a or not b or a == b) \
            and _same_shop(p["merchant"], parcel["merchant"])

    found = [p for p in parcels if fits(p)]
    if len(found) != 1:
        return parcel
    [other] = found
    carriers, shops = (parcel, other) if parcel.get("tracking") else (other, parcel)
    # the carrier knows what happens next; what the shop adds is the name of the thing
    one = {**shops, **{k: v for k, v in carriers.items() if v not in ("", None)}, "item": shops["item"],
           "merchant": shops["merchant"], "first": min(shops["first"], carriers["first"]),
           "updated": max(shops["updated"], carriers["updated"]),
           "news": {**(shops.get("news") or {}), **(carriers.get("news") or {})},
           "told": list(dict.fromkeys([*shops.get("told", []), *carriers.get("told", [])])),
           "tell": {**{k: v for k, v in shops.get("tell", {}).items() if k == "away" or not carriers.get("tell")},
                    **carriers.get("tell", {})}}
    parcels.remove(other)
    parcel.clear()
    parcel.update(one)
    for key in [k for k in parcel["tell"] if k in parcel["told"] or k.partition(":")[0] != parcel["status"]
                and k != "away"]:
        del parcel["tell"][key]
    return parcel


def _merge_parcel(parcels: list[dict], fact: dict, record: dict, now: datetime) -> None:
    from . import mail

    carrier = _text(fact.get("carrier"), 40)
    sender = _text(record.get("from_name"), 60)
    if not carrier and (known := CARRIER.match(sender)):
        carrier = known.group()
    tracking = re.sub(r"\s+", "", _text(fact.get("tracking"), 60)).upper()
    in_subject = TRACKING.findall(str(record.get("subject", "")).upper())
    if not tracking and len(in_subject) == 1 and len(_facts(record, "parcel")) == 1:
        [tracking] = in_subject
    item = _text(fact.get("item"), 80)
    merchant = _text(fact.get("shop"), 60) or _text(fact.get("merchant"), 60) or _sender_merchant(record, carrier)
    status = fact.get("status") if fact.get("status") in STATUSES else ""
    eta = _day(fact.get("eta"))
    at = str(record.get("time") or now.isoformat())[:19]
    if not (tracking or item):
        return  # nothing to know it by
    if eta and not timedelta(0) <= eta - date.fromisoformat(at[:10]) <= FARTHEST:
        eta = None  # a day gone by, or the wrong year: no day is better than a wrong one
    if status == "out_for_delivery" and eta and eta.isoformat() > at[:10]:
        status = "shipped"  # it comes on a later day
    again = (datetime.fromisoformat(at) - timedelta(days=1)).isoformat() if status == "delivered" else ""
    parcel = _find_parcel(parcels, tracking, merchant, item, again)
    if parcel is None:
        ident = hashlib.sha256(f"{tracking}\0{merchant}\0{item}\0{at}".encode()).hexdigest()[:8]
        parcel = {"id": ident, "item": item, "merchant": merchant, "carrier": carrier, "tracking": tracking,
                  "status": "", "eta": "", "first": at, "updated": "", "told": [], "tell": {}}
        parcels.append(parcel)
    for field, value in (("item", item), ("merchant", merchant), ("carrier", carrier), ("tracking", tracking),
                         ("to", _text(fact.get("to"), 80))):
        if value and not parcel.get(field):
            parcel[field] = value
    if at < parcel.get("updated", ""):
        return  # an older email read late: it can't undo newer news
    parcel["updated"] = at
    if _fresh(record, now):
        parcel["live"] = True  # news, not found in old mail
    was = parcel.get("status")
    # a second try, whether or not an email said that the first one failed
    another_day = status == was == "out_for_delivery" and (parcel.get("news") or {}).get(status, at)[:10] != at[:10]
    if status:
        parcel.setdefault("news", {})[_event(status)] = at
    if not tracking and (was in ("to_pickup", "ready") and status not in ("", "delivered")
                         or status == "failed" == was):
        _join(parcels, parcel, status, at)
        return  # the shop, repeating less than the carrier has said already
    if eta or status in MISSED:
        parcel["eta"] = eta.isoformat() if eta else ""
    if status in ("out_for_delivery", "failed", "ready"):
        parcel["window"] = _text(fact.get("window"), 20)
        parcel["pickup"] = _text(fact.get("pickup"), 120)
        parcel["collect_by"] = str(_day(fact.get("collect_by")) or "")
    if status and status != was or status == "failed" or another_day:
        parcel["status"] = status
        if status == "delivered":
            parcel["delivered"] = at[:10]
        action = _text(fact.get("action"), 200) or _text(record.get("summary"), 240)
        parcel["action"] = action if status in PROBLEMS else ""
        # only the newest word on it is worth a message, and nobody needs to hear that they collected it themselves
        parcel["tell"] = {k: v for k, v in parcel.get("tell", {}).items() if k == "away"}
        if status in TOLD and _fresh(record, now) and not (status == "delivered" and was == "ready") \
                and not (status in ("delayed", "customs") and mail.told_as_mail(record)) \
                and (status != "out_for_delivery" or at[:10] == now.date().isoformat()):
            day = at[:10] if status == "out_for_delivery" else parcel["eta"] or at[:10] if status in PROBLEMS else ""
            key = status + (f":{day}" if day else "")
            if _queue(parcel, key, parcel_message(parcel), now, "redelivery" if status == "failed" else ""):
                parcel["tell"][key]["news"] = at
    if status:
        _join(parcels, parcel, status, at)


def _while_away(root: Path, parcels: list[dict], now: datetime, here: datetime) -> bool:
    """Queues a message, once, for a parcel due on a day the owner is away. One going to where they are, or to
    somewhere that is neither (a present), is left alone; when the email doesn't say where to, so does the message."""
    from . import there_and_back, travel, trips

    if not WARN_HOURS[0] <= here.hour < WARN_HOURS[1]:
        return False
    found = False
    for p in parcels:
        eta = _day(p.get("eta"))
        if not p.get("live") or p.get("status") in ("delivered", "failed", "to_pickup", "ready") \
                or eta is None or eta < here.date() \
                or "away" in p.get("told", []) or "away" in p.get("tell", {}):
            continue
        span = trips.on(root, eta, now)
        to = travel._fact_zone("", p.get("to", "")) if span else ""
        if span is None or to and to != travel.zone_name(travel.pc_zone()):
            continue
        if there_and_back.has_it(root, span, now):
            continue  # the message before they leave says it, with the same offer
        what = _what(p)
        text = f"📦 {what[:1].upper()}{what[1:]} arrives {_when(eta, here.date())}"
        text += f" in {trips.home_name()}, but {trips.away_text(span, now)}." if to else \
            f". If it's going to {trips.home_name()}: {trips.away_text(span, now)}."
        found |= _queue(p, "away", text, now, "away" if to and eta > here.date() else "")
    return found


def _came_meanwhile(root: Path, parcels: list[dict], now: datetime) -> bool:
    """Marks what was delivered at home while the owner is away: there_and_back.py says it when they are back."""
    from . import trips

    new = [p for p in parcels if p.get("status") == "delivered" and "while_away" not in p and _day(p.get("delivered"))]
    for p in new:
        p["while_away"] = trips.at(root, datetime.combine(_day(p["delivered"]), datetime.min.time().replace(hour=12)), now) is not None
    return bool(new)


def _what(p: dict) -> str:
    who = CARRIER.match(p.get("carrier", ""))
    what = (p.get("item") or (f"a {who.group()} parcel" if who else "a parcel")) \
        + (f" from {_shop(p['merchant'])}" if p.get("merchant") else "")
    return what[:1].upper() + what[1:] if p.get("item") else what


def _by(p: dict) -> str:
    """" (DHL)", unless the message names them already."""
    carrier = p.get("carrier", "").replace("_", " ")
    known = CARRIER.match(carrier)
    if not carrier or known and not p.get("item") or _key(carrier) == _key(p.get("merchant", "")):
        return ""
    return f" ({known.group() if known else carrier})"


LETTERS = frozenset("ING ABN AMRO UPS UVA KPN IKEA HEMA ANWB NS KLM KM GO BOV HSBC AWS IBM ASOS".split())


def _shop(name: str) -> str:
    """"AMAZON EU SARL" as "Amazon": legal words off, and not shouted. Names of letters stay: "DHL Express"."""
    words = name.split()
    while len(words) > 1 and re.sub(r"\W", "", words[-1].lower()) in LEGAL:
        words.pop()
    name = " ".join(words).rstrip(",")
    if not name.isupper() or len(name) <= 4:
        return name
    return " ".join(w if w in LETTERS or not re.search("[AEIOUY]", w) else w.title() for w in name.split())


def _window(p: dict) -> str:
    return ", " + p["window"].replace("-", " to ") if p.get("window") else ""


AGAIN_LATE = re.compile(r"(?i)\b(?:delay\w*|late[rn]?|expected|arriv\w+|new date|"
                        r"will (?:now )?(?:come|be delivered))\b")


def parcel_message(p: dict, today: date | None = None) -> str:
    today = today or _day(p.get("updated")) or date.today()
    what, status, eta = _what(p), p.get("status"), _day(p.get("eta"))
    who = _by(p)
    if status == "out_for_delivery":
        return f"📦 Out for delivery today{_window(p)}: {what}."
    if status == "delivered":
        day = _day(p.get("delivered")) or today
        when = "" if day >= today else " yesterday" if (today - day).days == 1 else f" on {day:%a} {day.day} {day:%b}"
        return f"📦 Delivered{when}: {what}."
    if status == "to_pickup":
        return f"📦 Going to a pick-up point: {what}{who}. Nothing to do yet: they write when it's there."
    if status == "ready":
        by = _day(p.get("collect_by"))
        return f"📦 Ready to collect: {what}{who}" + (f", at {p['pickup']}" if p.get("pickup") else "") \
            + (f", until {by:%a} {by.day} {by:%b}" if by else "") + "."
    if status == "failed" and eta and eta.isoformat() >= p.get("updated", "")[:10]:
        return f"📦 Missed delivery: {what}{who}. They come again {_when(eta, today)}{_window(p)}."
    head = {"delayed": "Delayed", "customs": "Held at customs", "failed": "Missed delivery"}.get(status, "Update")
    text = f"📦 {head}: {what}{who}"
    late = eta and status == "delayed"
    text += f", now expected {_when(eta, today).removeprefix('on ')}." if late else "."
    action = str(p.get("action") or "")
    if late and AGAIN_LATE.search(action):
        action = ""  # the email's own sentence, saying the same once more
    return text + (f" {action.rstrip('.')}." if action else "")


def _together(found: list[dict], today: date) -> str:
    """One message for the news of several parcels."""
    if len(found) == 1:
        return parcel_message(found[0], today)
    lines = []
    for status in ("ready", "out_for_delivery", "delivered"):
        same = [p for p in found if p.get("status") == status]
        if len(same) > 1 and status != "ready" and len({p.get("delivered") for p in same}) == 1:
            head = "out for delivery today" if status == "out_for_delivery" else \
                parcel_message(same[0], today).partition(":")[0].removeprefix("📦 ").lower()
            lines.append(f"📦 {len(same)} parcels {head}:\n" + "\n".join(f"- {_what(p)}{_window(p)}" for p in same))
        else:
            lines += [parcel_message(p, today) for p in same]
    lines += [parcel_message(p, today) for p in found
              if p.get("status") not in ("ready", "out_for_delivery", "delivered")]
    return "\n".join(lines)


def _came(p: dict) -> bool:
    """Whether it has probably come, and nothing newer says otherwise."""
    return bool(p.get("maybe_came")) and p["maybe_came"] == p.get("updated")


def _current(parcels: list[dict], today: date) -> list[dict]:
    """The parcels still worth knowing about: not delivered three days ago, and with news in the last 21 days."""
    out = []
    for p in parcels:
        updated = _day(p.get("updated")) or today
        delivered = _day(p.get("delivered")) if p.get("status") == "delivered" else None
        if delivered and (today - delivered).days >= DELIVERED_DAYS:
            if p.get("while_away") and (today - delivered).days < AWAY_DAYS:
                out.append(p)  # it is waiting at home
            continue
        eta = _day(p.get("eta"))
        if (today - max(updated, eta or updated)).days >= STALE_DAYS:
            continue
        if p.get("status") == "ready" and (by := _day(p.get("collect_by"))) and (today - by).days > DELIVERED_DAYS:
            continue  # collected, or sent back
        if eta and (today - eta).days > 1 and p.get("status") in ("ordered", "shipped") and _came(p):
            continue
        out.append(p)
    return out


def _update_parcels(state: dict, records: list[dict], now: datetime) -> bool:
    parcels, seen = state["parcels"], state["seen"]
    before = json.dumps(state, sort_keys=True)
    for r in records:
        facts = _facts(r, "parcel")
        if not facts or r["id"] in seen:
            continue
        seen[r["id"]] = str(r.get("time") or now.isoformat())[:10]
        for fact in facts:
            _merge_parcel(parcels, fact, r, now)
    for p in parcels:
        if _maybe_came(parcels, p):
            p["maybe_came"] = p["updated"]
    state["parcels"] = _current(parcels, now.date())
    _forget_seen(seen, now)
    return json.dumps(state, sort_keys=True) != before


def parcels(store: Store, now: datetime | None = None) -> list[dict]:
    """The parcels on their way or just delivered, newest news first, for the parcels() tool."""
    now = now or datetime.now()
    found = _current(_parcels_state(store.root)["parcels"], now.date())
    out = []
    for p in sorted(found, key=lambda p: p.get("updated", ""), reverse=True):
        out.append({k: v for k, v in {
            "item": p.get("item"), "from": p.get("merchant"), "carrier": p.get("carrier"),
            "tracking": p.get("tracking"), "going_to": p.get("to"),
            "status": WORDS.get(p.get("status", ""), "known of"),
            "expected": p.get("eta") if p.get("status") not in ("delivered", "ready", "to_pickup") else "",
            "between": p.get("window") if p.get("status") in ("out_for_delivery", "failed") else "",
            "collect_at": p.get("pickup") if p.get("status") == "ready" else "",
            "collect_by": p.get("collect_by") if p.get("status") == "ready" else "",
            "delivered": p.get("delivered") if p.get("status") == "delivered" else "",
            "expected_day_has_passed": p.get("status") in ("ordered", "shipped", "delayed", "out_for_delivery")
            and "" < p.get("eta", "") < now.date().isoformat(),
            "last_news": p.get("updated", "")[:16].replace("T", " "), "what_to_do": p.get("action"),
            "may_have_come_already": _came(p)}.items() if v})
    return out


def parcel_status(store: Store, ident: str) -> str:
    """The status of the parcel with this id, or "" when it is no longer kept."""
    return next((str(p.get("status") or "") for p in _parcels_state(store.root)["parcels"] if p.get("id") == ident),
                "")


def subscribed(store: Store, key: str) -> bool:
    return bool(_named(_subs_state(store.root)["subscriptions"], key))


def arriving(store: Store, today: date) -> list[str]:
    """Lines for the morning brief: parcels arriving today or tomorrow, and those waiting to be collected."""
    from .mentions import is_out

    out = []
    for p in _current(_parcels_state(store.root)["parcels"], today):
        status = p.get("status")
        if is_out(store, f"parcel:{p['id']}"):
            continue
        if status == "ready":
            if (by := _day(p.get("collect_by"))) and by < today \
                    or not by and (today - (_day(p.get("updated")) or today)).days >= READY_FOR:
                continue
            out.append(parcel_message(p).rstrip("."))
            continue
        if status in ("delivered", "to_pickup") or status == "failed" and not _day(p.get("eta")) or _came(p):
            continue
        eta = _day(p.get("eta"))
        if status == "out_for_delivery" and p.get("updated", "")[:10] == today.isoformat():
            when = "today"
        elif eta and (eta - today).days in (0, 1):
            when = _when(eta, today)
        else:
            continue
        out.append(f"📦 Arriving {when}{_window(p) if when == 'today' else ''}: {_what(p)}{_by(p)}")
    return sorted(out, key=lambda line: "tomorrow" in line)


# subscriptions

def _find_sub(subs: list[dict], key: str) -> dict | None:
    return next((s for s in subs if s.get("key") == key), None)


def _named(subs: list[dict], words: str) -> list[dict]:
    """The subscriptions a key or a few words mean: "netflix", "Claude Pro", "Claude on info"."""
    exact = _find_sub(subs, words)
    if exact:
        return [exact]
    want = _key(words)
    if not want:
        return []
    found = [s for s in subs if want in (_key(s.get("merchant", "")), _key(s.get("item", "")))]
    found = found or [s for s in subs if want in _key(s.get("merchant", "")) or want in _key(s.get("item", ""))]
    if not found:  # every word is in its name or its account
        parts = [w for w in re.findall(r"[a-z0-9]+", words.lower()) if w not in ("on", "the", "account", "my")]
        found = [s for s in subs if parts and all(
            w in f"{label(s)} {s.get('merchant', '')} {s.get('account', '')} {_account(s)}".lower() for w in parts)]
    return found


# words that say what sort of thing is paid for, not which: "Claude Pro" and "Claude Max" are one service
PLAN = frozenset("subscription plan membership annual yearly monthly month year months years one two premium pro max plus "
                 "basic standard team family student individual registration renewal domain abonnement lidmaatschap auto "
                 "renew credit service the of for with and van de het een".split())
LINES_OF = {"mobiel": "mobile", "mobil": "mobile", "sim": "mobile", "phone": "mobile", "thuis": "internet",
            "home": "internet", "broadband": "internet", "wifi": "internet", "fibre": "internet"}
DOMAIN = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b")


def _service(item: str) -> set[str]:
    return {LINES_OF.get(w, w) for w in re.findall(r"[^\W_]+", item.lower())} - PLAN


def _fits(sub: dict, ev: dict) -> bool:
    """Whether a charge belongs to this subscription: the same merchant, account and service."""
    if sub.get("account") and ev["account"] and sub["account"] != ev["account"]:
        return False
    x, y = _key(sub.get("merchant", "")), _key(ev["merchant"])
    exact = x == y
    if not exact and not (min(len(x), len(y)) >= 4 and (x in y or y in x)):
        return False
    one, two = sub.get("item", ""), ev["item"]
    sites = set(DOMAIN.findall(one.lower())), set(DOMAIN.findall(two.lower()))
    if sites[0] and sites[1]:
        return bool(sites[0] & sites[1])
    if exact:  # "KPN Thuis" and "KPN Mobiel" have only KPN in common
        a, b = (_service(item) - _service(ev["merchant"]) for item in (one, two))
    else:
        a, b = _service(one) or _service(sub["merchant"]), _service(two) or _service(ev["merchant"])
    if not a or not b:
        return exact
    return bool(a & b) or (exact and ev["amount"] is not None and ev["amount"] == sub.get("amount"))


def _find_charged(subs: list[dict], ev: dict) -> dict | None:
    """The one subscription a charge belongs to; when several fit, the one with that amount, else none."""
    found = [s for s in subs if _fits(s, ev)]
    if len(found) > 1:
        found = [s for s in found if s.get("amount") == ev["amount"]] or found
    return found[0] if len(found) == 1 else None


def _new_sub(state: dict, ev: dict) -> dict:
    key = "|".join(p for p in (_key(ev["merchant"]), ev["account"], _key(ev["item"])) if p)
    sub = {"merchant": ev["merchant"], "key": key, "item": ev["item"], "account": ev["account"], "amount": None,
           "currency": "", "period": "", "last_charged": "", "renews": "", "trial_ends": "", "price_change": "",
           "since": ev["at"][:10], "source": ev["source"], "told": [], "tell": {}}
    state["subscriptions"].append(sub)
    return sub


def label(sub: dict) -> str:
    """What a subscription is called: "Claude Pro", "example.com (Spaceship)", "Netflix"."""
    merchant, item = _shop(sub.get("merchant", "")), sub.get("item", "")
    if not item or _key(item) in _key(merchant):
        return merchant
    if _key(merchant) in _key(item) or len(_service(item)) and item[:1].isupper() and not DOMAIN.search(item.lower()):
        return item
    return f"{merchant} {item}" if not DOMAIN.search(item.lower()) else f"{item} ({merchant})"


def _account(sub: dict) -> str:
    """The short name of the mail account it is paid from."""
    from . import mail

    address = sub.get("account", "")
    return next((a.short for a in mail.load_accounts_safe() if a.address == address), address.split("@")[0])


def _describe(sub: dict) -> str:
    money = _money(sub.get("amount"), sub.get("currency", ""))
    per = PER.get(sub.get("period", ""), "")
    return f"{money} {per}".strip() if money else per


# what was charged: from the mail, and from the receipts

CANCELLED = re.compile(r"(?i)\b(?:subscription|plan|membership|trial)s? (?:has been |have been |was |is )?cancell?ed\b|"
                       r"\b(?:abonnement|lidmaatschap|proefperiode)\b.*\b(?:opgezegd|stopgezet|beëindigd|geannuleerd)\b|"
                       r"\bopzegging (?:van )?(?:je|uw|jouw)?\s*(?:abonnement|lidmaatschap)\b.*\bbevestig")
MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
SPAN = re.compile(r"(?i)\b(\d{1,2}) ([a-z]{3})[a-z]*(?: (\d{4}))? (?:to|until) (\d{1,2}) ([a-z]{3})[a-z]* (\d{4})\b")
PARTLY = re.compile(r"(?i)\bcredit|\bless unused\b|\bpro[- ]?rata|\bprorat|\bupgrad|\bswitch|\bdiscount")
PRICE = re.compile(r"[€$£]\s?\d|\d[.,]\d\d\b|\bEUR\s?\d|\d\s?(?:€|EUR\b)|\d\s?%")
AGAIN = re.compile(r"(?i)\bsubscription|\bmembership|\bregistration|\brenewal|\babonnement|\blidmaatschap")


def _plan(what: str) -> str:
    """"Film Basic" from a receipt's "Film Basic plan, 3 Mar to 3 Apr 2026"."""
    first = re.split(r",|;| - |\. ", what)[0]
    site = DOMAIN.search(first.lower())
    if site:
        return site.group()
    first = re.sub(r"(?i)\b(?:subscriptions?|annual|yearly|monthly|memberships?|registration|renewal|abonnement|"
                   r"lidmaatschap|(?:one|1) (?:year|month))\b", " ", first)
    return " ".join(first.split())


def _span(what: str) -> tuple[date, date] | None:
    m = SPAN.search(what)
    if not m or m[2].lower() not in MONTH_NAMES or m[5].lower() not in MONTH_NAMES:
        return None
    try:
        end = date(int(m[6]), MONTH_NAMES.index(m[5].lower()) + 1, int(m[4]))
        start = date(int(m[3] or m[6]), MONTH_NAMES.index(m[2].lower()) + 1, int(m[1]))
        if start > end:
            start = start.replace(year=start.year - 1)
    except ValueError:
        return None
    return start, end


def _period(what: str) -> tuple[str, str]:
    """How often a receipt says it comes back, and until when it is paid."""
    if span := _span(what):
        days = (span[1] - span[0]).days
        period = "monthly" if 26 <= days <= 32 else "yearly" if 360 <= days <= 370 else "weekly" if days == 7 else ""
        if period:
            return period, span[1].isoformat()
    if AGAIN.search(what):
        if re.search(r"(?i)\b(?:1|one) year\b|\bannual|\byearly", what):
            return "yearly", ""
        if re.search(r"(?i)\b(?:1|one) month\b|\bmonthly", what):
            return "monthly", ""
    return "", ""


def _event_of(fact: dict, record: dict, receipt: dict | None, now: datetime) -> dict | None:
    """A charge fact as `_merge_charge` takes it."""
    from . import bills

    merchant = _text(fact.get("merchant"), 60)
    if not _key(merchant):
        return None
    subject = str(record.get("subject", ""))
    state, amount = str(fact.get("state") or ""), _amount(fact.get("amount"))
    if not state:  # from before the sorter said so
        failed = bills.UNPAID.search(f"{subject} {record.get('from', '')}") or \
            "failed-payment" in str(record.get("from", ""))
        state = "failed" if failed else "cancelled" if CANCELLED.search(subject) else "paid"
    ev = {"at": str(record.get("time") or now.isoformat())[:19], "account": str(record.get("account") or ""),
          "merchant": merchant, "item": _plan(_text(fact.get("item"), 60)), "state": state, "amount": amount,
          "currency": _text(fact.get("currency"), 8).upper(), "period": fact.get("recurring") if
          fact.get("recurring") in PERIODS else "", "date": str(_day(fact.get("date")) or ""),
          "renews": str(_day(fact.get("renews")) or ""), "trial_ends": str(_day(fact.get("trial_ends")) or ""),
          "change": _text(fact.get("price_change"), 160), "partly": False, "source": "mail",
          "fresh": _fresh(record, now)}
    if PARTLY.search(ev["change"]):  # their own change of plan, not the company's of its price
        ev.update(change="", partly=True)
    if receipt and state != "failed":
        what = str(receipt.get("what") or "")
        period, until = _period(what)
        ev.update(state="paid", merchant=receipt.get("merchant") or merchant, item=_plan(what) or ev["item"],
                  amount=_amount(receipt.get("total")), currency=str(receipt.get("currency") or "").upper(),
                  period=ev["period"] or period, renews=ev["renews"] or until,
                  partly=ev["partly"] or bool(PARTLY.search(what)))
    return ev


def _cancelled_in(record: dict) -> dict | None:
    """An email whose subject says a subscription has ended, as a fact, for those sorted before there was one."""
    subject = str(record.get("subject", ""))
    if not CANCELLED.search(subject) or any(f.get("state") == "cancelled" for f in _facts(record, "charge")):
        return None
    m = re.search(r"(?i)\byour (.{2,40}?) (?:subscription|plan|membership|trial)\b", subject)
    return {"kind": "charge", "merchant": record.get("from_name", ""), "item": m[1] if m else "", "state": "cancelled"}


def _was_forgotten(state: dict, ev: dict) -> bool:
    """Whether this is from before the subscription was cancelled."""
    for key, at in state["forgotten"].items():
        merchant, _, rest = key.partition("|")
        account, _, item = rest.partition("|")
        if "@" not in account:
            account, item = "", rest
        until = str(at) if "T" in str(at) else f"{at}T23:59"
        if ev["at"] > until:
            continue
        if merchant == _key(ev["merchant"]) and (not account or not ev["account"] or account == ev["account"]) \
                and (not item or not ev["item"] or _same_plan(item, ev["item"])):
            return True
    return False


def _same_plan(squeezed: str, item: str) -> bool:
    """squeezed is an item without its spaces, as in a key."""
    if DOMAIN.search(item.lower()):
        return squeezed == _key(item)
    return squeezed == _key(item) or any(w in squeezed for w in _service(item) if len(w) >= 3)


def _charged(sub: dict, ev: dict, now: datetime) -> None:
    """Money that was taken: the amount, and a word when it is more than it has been each time before."""
    day, amount = ev["date"] if ev["date"] and ev["date"] <= ev["at"][:10] else ev["at"][:10], ev["amount"]
    if sub.get("last_charged") and day <= sub["last_charged"]:
        if not sub.get("item") and ev["item"]:
            sub["item"] = ev["item"]
        return  # an older charge read late, or a second email about the same one
    last = sub.get("last_amount")
    same = not ev["currency"] or not sub.get("currency") or ev["currency"] == sub["currency"]
    changed = bool(sub.get("item") and ev["item"]) and _key(sub["item"]) != _key(ev["item"]) \
        and bool(re.search(r"(?i)\b(?:pro|max|plus|premium|basic|standard|team|family|student)\b",
                           f"{sub['item']} {ev['item']}"))
    if last is not None and same and not changed and amount > last + 0.005 and not ev["partly"] and ev["fresh"] \
            and sub.get("times", 0) >= TWICE_SEEN and not any(k.startswith("change:") for k in sub["told"][-2:]):
        per = PER.get(sub.get("period", ""), "")
        _queue(sub, f"rise:{day}", f"📈 {label(sub)} went up from {_money(last, ev['currency'])} to "
               f"{_money(amount, ev['currency'])}" + (f" {per}" if per else "") + ".", now)
    whole = not ev["partly"]
    sub["times"] = 0 if not whole else sub.get("times", 0) + 1 if last is not None and abs(amount - last) < 0.005 \
        and not changed else 1
    sub["amount"] = sub["last_amount"] = amount
    if ev["currency"]:
        sub["currency"] = ev["currency"]
    if ev["item"]:
        sub["item"] = ev["item"]
    _keep_day(sub, sub.get("last_charged", ""), day)
    sub["last_charged"] = day
    if sub.get("renews") and sub["renews"] <= day:
        sub["renews"] = ""
    sub.pop("seems_over", None)
    if sub.get("trial_ends") and day >= sub["trial_ends"]:
        sub["trial_ends"] = ""


def _ended(state: dict, sub: dict, at: str) -> None:
    """Off the list. What it was is kept, for loose_ends.py to notice a charge that comes all the same."""
    state["forgotten"][sub["key"]] = at
    state.setdefault("cancelled", {})[sub["key"]] = {
        "at": at, **{k: sub.get(k) for k in ("merchant", "item", "account", "amount", "currency")}}


def _merge_charge(state: dict, ev: dict, now: datetime) -> None:
    subs, day = state["subscriptions"], ev["at"][:10]
    if _was_forgotten(state, ev):
        return
    if ev["state"] == "cancelled":
        for sub in [s for s in subs if _fits(s, ev) and s.get("last_charged", "") <= day]:
            subs.remove(sub)
            _ended(state, sub, ev["at"])
        return
    sub = _find_charged(subs, ev)
    if ev["state"] == "failed":
        if sub is not None:
            sub["bounced"] = day
        return
    amount = ev["amount"]
    in_trial = bool(ev["trial_ends"]) and ev["trial_ends"] >= day
    new = sub is None
    if sub is None:
        if not (ev["period"] or in_trial) or any(_fits(s, ev) for s in subs):
            return  # a one-off purchase, or one that could be either of two
        sub = _new_sub(state, ev)
    if len(ev["merchant"]) < len(sub["merchant"]) and ev["source"] == "receipts":
        sub["merchant"] = ev["merchant"]
    if not sub.get("account"):
        sub["account"] = ev["account"]
    if ev["period"]:
        sub["period"] = ev["period"]
    if in_trial:
        sub["trial_ends"] = ev["trial_ends"]
    # a price announced for later: what it costs now is what was last charged
    notice = bool(ev["change"]) and ev["state"] == "upcoming" and bool(sub.get("last_charged"))
    if in_trial or ev["state"] == "upcoming":
        if amount and not notice:  # what it will cost: not a charge yet
            sub["amount"], sub["currency"] = amount, ev["currency"] or sub["currency"]
        if not sub["item"]:
            sub["item"] = ev["item"]
    elif amount:
        _charged(sub, ev, now)
    if ev["state"] == "upcoming" and not notice:
        if not sub.get("last_charged"):
            _keep_day(sub, sub.get("billed", ""), day)
        sub["billed"] = day
    renews = max(ev["renews"], ev["date"] if ev["state"] == "upcoming" else "")
    if renews > max(day, sub.get("last_charged", "")):
        sub["renews"] = renews
    elif ev["state"] == "upcoming" and ev["date"] == day:
        sub["renews"] = day
    if new and ev["fresh"] and in_trial:
        cost = f" ({_describe(sub)})" if sub.get("amount") else ""
        ends = date.fromisoformat(ev["trial_ends"])
        _queue(sub, "new", f"🆕 Free trial started: {label(sub)}, paid from {ends:%a} {ends.day} {ends:%b}{cost}.", now)
    if ev["change"] and ev["change"] != sub.get("price_change"):
        sub["price_change"] = ev["change"]
        if ev["fresh"] and PRICE.search(ev["change"]):  # "it went up a little" is no news without the price
            _queue(sub, "change:" + hashlib.sha256(ev["change"].encode()).hexdigest()[:8],
                   f"📈 {label(sub)}: {ev['change'].rstrip('.')}.", now)


def _receipts(store: Store) -> tuple[dict[str, dict], dict[str, dict]]:
    """The receipts filed from the mail, by their email, and by their file."""
    from . import mailreceipts

    filed = [r for r in mailreceipts.entries(store.root) if r.get("state") == "filed"]
    return {r["key"]: r for r in filed}, {str(r.get("file", "")): r for r in filed}


def _row_event(row: dict[str, str], receipt: dict | None, now: datetime, quiet: bool) -> dict | None:
    """A row of the ledger as a charge."""
    day, amount = _day(row.get("date")), _amount(row.get("total"))
    merchant = (row.get("merchant") or "").strip()
    if not day or not amount or not _key(merchant):
        return None
    what = str((receipt or {}).get("what") or row.get("note") or "")
    period, until = _period(what)
    at = str(receipt["received"])[:19] if receipt else f"{day.isoformat()}T00:00"
    known = receipt is not None or period
    return {"at": at, "account": str((receipt or {}).get("account") or ""), "merchant": merchant,
            "item": _plan(what) if known else "", "state": "paid", "amount": amount,
            "currency": (row.get("currency") or "").upper(), "period": period, "date": day.isoformat(),
            "renews": until, "trial_ends": "", "change": "", "partly": bool(PARTLY.search(what)), "source": "receipts",
            "fresh": not quiet and not (receipt or {}).get("quiet") and (now.date() - day).days <= 3,
            "category": row.get("category") or ""}


def _ledger_charges(state: dict, rows: list[dict], now: datetime) -> None:
    """Receipts count as charges of a subscription they fit. One that says it comes back, or three in a row a month
    apart for the same amount, are a subscription of their own."""
    subs = state["subscriptions"]
    others: dict[tuple[str, str], list[dict]] = {}
    for ev in rows:
        if _was_forgotten(state, ev):
            continue
        sub = _find_charged(subs, ev)
        near = sub and sub.get("amount") and abs(ev["amount"] - sub["amount"]) <= 0.3 * sub["amount"]
        if sub is not None and (ev["item"] and _service(ev["item"]) or ev["category"] == "subscriptions" or near):
            _charged(sub, ev, now)
            if ev["renews"] > sub.get("last_charged", "") and ev["renews"] > sub.get("renews", ""):
                sub["renews"] = ev["renews"]
        elif sub is None and ev["category"] == "subscriptions" and ev["period"]:
            _merge_charge(state, ev, now)
        elif sub is None:
            others.setdefault((_key(ev["merchant"]), ev["account"]), []).append(ev)
    for charges in others.values():
        run = charges[-MONTHLY_RUN:]
        if len(run) < MONTHLY_RUN or len({(e["amount"], e["currency"]) for e in run}) != 1:
            continue
        gaps = [(_day(b["date"]) - _day(a["date"])).days for a, b in pairwise(run)]
        if not all(MONTHLY_GAP[0] <= g <= MONTHLY_GAP[1] for g in gaps):
            continue
        sub = _new_sub(state, {**run[0], "item": ""})
        sub["period"] = "monthly"
        for ev in run:
            _charged(sub, {**ev, "item": "", "fresh": False}, now)
        if run[-1]["fresh"]:
            _queue(sub, "new", f"🆕 Looks like a subscription: {label(sub)}, {_describe(sub)} (from your receipts).",
                   now)


def is_live(sub: dict, today: date) -> bool:
    """Whether it is still being paid, as far as the mail shows: not one whose next charge never came."""
    last, period = _day(max(sub.get("last_charged") or "", sub.get("billed") or "")), sub.get("period", "")
    if last is None or period not in PERIODS or _day(sub.get("trial_ends")):
        return True
    due = max(_step(last, period, _anchor(sub, last)), _day(sub.get("renews")) or last)
    return (today - due).days <= OVERDUE[period]


def _twice(state: dict, now: datetime, today: date) -> None:
    """Says once that one service is paid for on two accounts."""
    paid = [s for s in state["subscriptions"] if s.get("last_charged") and s.get("account") and is_live(s, today)
            and s.get("period") in PERIODS]
    told = state.setdefault("twice", {})
    for sub in paid:
        same = [s for s in paid if _key(s["merchant"]) == _key(sub["merchant"]) and (
            s is sub or s["account"] != sub["account"] and _fits({**s, "account": ""}, {**sub, "amount": None}))]
        accounts = sorted({s["account"] for s in same})
        key = _key(sub["merchant"])
        if len(accounts) < 2 or set(accounts) <= set(told.get(key, [])):
            continue
        told[key] = sorted({*told.get(key, []), *accounts})
        shared = set.intersection(*({w for w in s["item"].split() if w.lower() in _service(s["item"])} for s in same))
        name = " ".join(w for w in same[0]["item"].split() if w in shared) or same[0]["merchant"]
        times = "twice" if len(same) == 2 else f"{len(same)} times"
        same.sort(key=lambda s: s.get("amount") or 0)
        lines = "; ".join(f"{label(s)} on {_account(s)}, {_describe(s)}" for s in same)
        _queue(sub, "twice:" + "+".join(accounts), f"💳 You pay for {name} {times}: {lines}. Say so if one can go.", now)


def next_renewal(sub: dict, today: date) -> date | None:
    """When the subscription is next charged: the date an email gave, or the last charge stepped on by its period."""
    found = next_charge(sub, today)
    return found[0] if found else None


def next_charge(sub: dict, today: date) -> tuple[date, int] | None:
    """`next_renewal`, and the day of the month to step on from there with."""
    trial = _day(sub.get("trial_ends"))
    if trial and trial >= today:
        return trial, _anchor(sub, trial)
    period = sub.get("period", "")
    last, renews = _day(sub.get("last_charged")), _day(sub.get("renews"))
    if renews and renews >= today and (last is None or renews > last):
        return renews, _anchor(sub, renews)  # as their email said
    dates = [d for d in (renews, last, trial) if d]
    if not dates or period not in PERIODS:
        return None
    base = max(dates)
    anchor = _anchor(sub, base)
    while base < today or base == last:  # the day it was charged isn't the day it renews
        base = _step(base, period, anchor)
    return base, anchor


def _warnings(state: dict, now: datetime, here: datetime | None = None) -> None:
    """3 days before a yearly renewal and a day before a free trial turns paid. `here` is now on the owner's clock,
    whose day and waking hours count (now, the computer's, when they are home)."""
    here = here or now
    if not WARN_HOURS[0] <= here.hour < WARN_HOURS[1]:
        return
    today = here.date()
    for sub in state["subscriptions"]:
        name, trial = label(sub), _day(sub.get("trial_ends"))
        if trial and 0 <= (trial - today).days <= TRIAL_DAYS:
            cost = f": then it costs {_describe(sub)}" if sub.get("amount") else ""
            _queue(sub, f"trial:{trial.isoformat()}",
                   f"⏳ The free trial of {name} turns paid {_when(trial, today)}{cost}.", now, "trial")
            continue
        if sub.get("period") != "yearly" or not is_live(sub, today):
            continue
        renews = next_renewal(sub, today)
        if renews and 0 <= (renews - today).days <= RENEWAL_DAYS:
            cost = f": {_money(sub.get('amount'), sub.get('currency', ''))}" if sub.get("amount") else ""
            _queue(sub, f"renew:{renews.isoformat()}",
                   f"🔁 {name} renews for a year {_when(renews, today)}{cost}.", now, "renewal")


def _update_subs(state: dict, records: list[dict], store: Store, now: datetime, quiet: bool,
                 here: datetime | None = None) -> bool:
    before = json.dumps(state, sort_keys=True)
    here = here or now
    seen = state["seen"]
    by_mail, by_file = _receipts(store)
    for r in records:
        if r["id"] in seen:
            continue
        facts = _facts(r, "charge")
        cancelled = _cancelled_in(r)
        if not facts and not cancelled:
            continue
        seen[r["id"]] = (_day(r.get("time")) or now.date()).isoformat()
        receipt = by_mail.get(str(r.get("msgid")))
        for fact in [*facts, *([cancelled] if cancelled else [])]:
            ev = _event_of(fact, r, receipt if len(facts) == 1 and fact is not cancelled else None, now)
            if ev:
                _merge_charge(state, {**ev, "fresh": ev["fresh"] and not quiet}, now)
    from .mailreceipts import _sidecar

    rows = [ev for row in store.ledger() if (ev := _row_event(row, by_file.get(_sidecar(row.get("file", ""))), now,
                                                              quiet))]
    _ledger_charges(state, sorted(rows, key=lambda ev: ev["at"]), now)
    if not quiet:
        _twice(state, now, here.date())
    _warnings(state, now, here)
    _forget_seen(seen, now)
    return json.dumps(state, sort_keys=True) != before


FILLED = 2  # how the list was made: an older one is made again, from everything there is


def _fill(store: Store, old: dict, now: datetime) -> dict:
    """The list made from all the mail and receipts there are, in the order they came, telling nobody. What the owner
    took off it stays off, and what was told stays told."""
    from . import mail, mailreceipts

    state = {"subscriptions": [], "forgotten": dict(old.get("forgotten") or {}), "seen": {}, "filled": FILLED,
             "twice": dict(old.get("twice") or {}), "cancelled": dict(old.get("cancelled") or {})}
    by_mail, by_file = _receipts(store)
    events = []
    paid = set()
    for r in _mail(store.root, now, mail.KEPT_DAYS):
        facts = _facts(r, "charge")
        cancelled = _cancelled_in(r)
        receipt = by_mail.get(str(r.get("msgid")))
        for fact in [*facts, *([cancelled] if cancelled else [])]:
            ev = _event_of(fact, r, receipt if len(facts) == 1 and fact is not cancelled else None, now)
            if ev:
                events.append({**ev, "fresh": False})
                state["seen"][r["id"]] = r["time"][:10]
                if receipt and fact is not cancelled:
                    paid.add(receipt.get("file"))
    rows = []
    for row in store.ledger():
        file = mailreceipts._sidecar(row.get("file", ""))
        ev = _row_event(row, by_file.get(file), now, True)
        if ev:
            rows.append(ev)
            if ev["category"] == "subscriptions" and ev["period"] and file not in paid:
                events.append(ev)
    for ev in sorted(events, key=lambda ev: ev["at"]):
        _merge_charge(state, ev, now)
    _ledger_charges(state, sorted(rows, key=lambda ev: ev["at"]), now)
    for sub in state["subscriptions"]:
        for was in old.get("subscriptions") or []:
            if _key(was.get("merchant", "")) == _key(sub["merchant"]):
                sub["told"] = list(dict.fromkeys([*sub["told"], *was.get("told", [])]))
    _forget_seen(state["seen"], now)
    return state


def refill(store: Store, now: datetime | None = None) -> int:
    """Makes the list again from everything there is, quietly. Returns how many subscriptions are on it."""
    now = now or datetime.now()
    with store.locked():
        state = _fill(store, _subs_state(store.root), now)
        _save(store.root / SUBSCRIPTIONS, state)
        store.commit("Went over the mail and receipts for subscriptions")
    return len(state["subscriptions"])


def _counted(s: dict, today: date) -> bool:
    """Whether a subscription counts towards the monthly total: its amount and period are known, and it isn't in a
    free trial."""
    trial = _day(s.get("trial_ends"))
    return s.get("amount") is not None and s.get("period") in PER_MONTH and not (trial and trial >= today) \
        and is_live(s, today)


def monthly(subs: list[dict], today: date) -> dict[str, float]:
    """What the subscriptions cost a month, by currency. One with no known amount isn't counted."""
    out: dict[str, float] = {}
    for s in subs:
        if not _counted(s, today):
            continue
        cur = s.get("currency") or "?"
        out[cur] = round(out.get(cur, 0.0) + s["amount"] * PER_MONTH[s["period"]], 2)
    return out


def subscriptions(store: Store, now: datetime | None = None) -> dict[str, object]:
    """The subscriptions() tool: each one, and what they come to a month."""
    today = (now or datetime.now()).date()
    subs = _subs_state(store.root)["subscriptions"]
    out = []
    for s in sorted(subs, key=lambda s: (s.get("merchant", "").lower(), s.get("item", "").lower())):
        live = is_live(s, today)
        nxt = next_renewal(s, today) if live else None
        out.append({k: v for k, v in {
            "name": label(s), "merchant": s.get("merchant"), "account": _account(s), "amount": s.get("amount"),
            "currency": s.get("currency"), "period": s.get("period"), "last_charged": s.get("last_charged"),
            "next_renewal": nxt.isoformat() if nxt else "",
            "free_trial_ends": s["trial_ends"] if s.get("trial_ends", "") >= today.isoformat() else "",
            "price_change": s.get("price_change"),
            "free_trial_ended": s["trial_ends"] if "" < s.get("trial_ends", "") < today.isoformat() else "",
            "payment_bounced": s["bounced"] if s.get("bounced", "") > max(
                s.get("last_charged") or "", s.get("billed") or "") else "",
            "seems_to_have_ended": not live, "no_charge_seen_yet": not s.get("last_charged") and not s.get("billed"),
            "last_bill": s.get("billed"),
            "found_in": s.get("source")}.items() if v not in (None, "", False)})
    return {"subscriptions": out, "per_month": monthly(subs, today)}


def forget_subscription(store: Store, merchant: str, now: datetime | None = None) -> str:
    """Takes a subscription off the list (you cancelled it). A charge after now brings it back."""
    now = now or datetime.now()
    if not _key(merchant):
        raise FilingError("say which subscription")
    with store.locked():
        state = _subs_state(store.root)
        subs = state["subscriptions"]
        match = _named(subs, merchant)
        if not match:
            raise FilingError(f"no subscription matches {merchant!r}. They are: "
                              + (", ".join(label(s) for s in subs) or "none"))
        if len(match) > 1:
            names = [label(s) for s in match]
            raise FilingError(f"{merchant!r} matches " + ", ".join(
                f"{n} on {_account(s)}" if names.count(n) > 1 else n for n, s in zip(names, match)) + ": say which")
        sub = match[0]
        subs.remove(sub)
        _ended(state, sub, now.isoformat(timespec="seconds"))
        _save(store.root / SUBSCRIPTIONS, state)
        store.commit(f"Forgot the subscription to {label(sub)}")
    return label(sub)


def heads_up(store: Store, today: date) -> list[str]:
    """Lines for the morning brief: what a company takes tomorrow, or in the days after the bill that came yesterday,
    when a payment to it bounced not long ago."""
    from . import bills, mailreceipts, money
    from .mentions import is_out

    said = money.says_today(store, today)  # the days that the month's message covers, if it goes out today
    owed = _load(store.root / bills.FILE, {}).get("bills") or []
    subs = _subs_state(store.root)["subscriptions"]
    out = []
    for s in subs:
        nxt, billed = next_renewal(s, today), _day(s.get("billed"))
        if is_out(store, f"sub:{s['key']}"):
            continue
        if not is_live(s, today) or _day(s.get("trial_ends")) and s["trial_ends"] >= today.isoformat():
            continue
        if nxt == today + timedelta(days=1):
            if said and said[0] <= nxt <= said[1]:
                continue
            when = "tomorrow"
        elif nxt is None and billed and (today - billed).days == 1:
            when = "in the coming days"
        else:
            continue
        days = [d for b in owed if b.get("failed") and b.get("state") not in ("not_mine", "ignored")
                and mailreceipts._alike(str(b.get("company", "")), s["merchant"]) and (d := _day(b.get("last")))]
        days += [d for x in subs if _key(x["merchant"]) == _key(s["merchant"]) and (d := _day(x.get("bounced")))]
        days = [d for d in days if timedelta(0) <= today - d <= HEADS_UP_FOR]
        if not days:
            continue
        # after a first month with a credit, or a changed plan, the next amount isn't known
        money = _money(s.get("amount"), s.get("currency", "")) if s.get("times") != 0 else ""
        out.append(f"💳 {label(s)} takes {money or 'its payment'} {when}. A payment to {s['merchant']} bounced on "
                   f"{max(days).day} {max(days):%b}, so check there's enough on the account.")
    return out


def digest_lines(store: Store, today: date) -> list[str]:
    """The Sunday digest's line: what the subscriptions come to a month."""
    subs = _subs_state(store.root)["subscriptions"]
    totals = monthly(subs, today)
    if not totals:
        return []
    money = ", ".join(f"{cur} {v:.2f}" for cur, v in sorted(totals.items()))
    counted = sum(1 for s in subs if _counted(s, today))
    return [f"- Subscriptions: {money} a month ({plural(counted, 'subscription')})"]


def upcoming(store: Store, today: date, until: date) -> list[tuple[date, str]]:
    """Yearly renewals and free trials ending, for "Coming up" in the brief and the digest."""
    from .mentions import is_out

    found = []
    for s in _subs_state(store.root)["subscriptions"]:
        if is_out(store, f"sub:{s['key']}"):
            continue
        trial = _day(s.get("trial_ends"))
        if trial and today <= trial <= until:
            found.append((trial, f"free trial of {label(s)} turns paid"))
        elif s.get("period") == "yearly" and is_live(s, today) and (nxt := next_renewal(s, today)) and nxt <= until:
            cost = _money(s.get("amount"), s.get("currency", ""))
            found.append((nxt, f"{label(s)} renews" + (f" ({cost})" if cost else "")))
    return found


# the tick

def _ready(item: dict, key: str, tell: dict, now: datetime) -> bool:
    """Whether a queued message has waited long enough for others to go with it, or to be settled."""
    news = tell.get("news")
    if not news:
        return True
    wait = MISSED_WAIT if key.startswith("failed") and not _day(item.get("eta")) else GATHER
    return now - datetime.fromisoformat(news) >= wait


def _said_in_brief(store: Store, tell: dict, now: datetime) -> bool:
    """Whether the morning brief went out after this was queued: it listed the parcel as arriving today."""
    from .schedule import Schedule

    sent = Schedule(store).last_sent("brief")
    return bool(sent) and sent.date() == now.date() and datetime.fromisoformat(tell["at"]) <= sent <= now


def _outbox(store: Store, now: datetime, here: datetime) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """The messages to send now, each with the (file, item, key) it covers, and those already said by the brief."""
    if not WARN_HOURS[0] <= here.hour < WARN_HOURS[1]:
        return [], []
    from .mentions import is_out

    out, said, news = [], [], []
    for p in _parcels_state(store.root)["parcels"]:
        if is_out(store, f"parcel:{p['id']}"):
            continue
        for key, tell in p.get("tell", {}).items():
            covers = (PARCELS, p["id"], key)
            if now - datetime.fromisoformat(tell["at"]) > TELL_FOR:
                continue
            out_today = key.partition(":")[0] == "out_for_delivery"  # with no day in it when queued by an older version
            if out_today and p.get("updated", "")[:10] < now.date().isoformat():
                continue  # it was for yesterday: "today" would be wrong by now
            today = out_today or key.startswith("failed") and p.get("eta") == here.date().isoformat()
            if today and _said_in_brief(store, tell, now):
                said.append(covers)
            elif key == "away":
                out.append({"text": tell["text"], "offer": _offer(store, p, key, now), "covers": [covers]})
            else:
                news.append((p, key, tell, covers))
    # one that has waited takes the others with it, but a missed delivery gets its whole wait
    if any(_ready(p, key, tell, now) for p, key, tell, _ in news):
        plain = []
        for p, key, tell, covers in news:
            missed = key.startswith("failed")
            if missed and not _ready(p, key, tell, now):
                continue
            settled = bool(_day(p.get("eta")))  # they come again by themselves: nothing to arrange
            offer = _offer(store, p, key, now) if missed and not settled else None
            if offer:
                out.append({"text": parcel_message({**p, "action": ""}), "offer": offer, "covers": [covers]})
            else:
                plain.append((p, covers))
        if plain:
            out.insert(0, {"text": _together([p for p, _ in plain], here.date()), "offer": None,
                           "covers": [c for _, c in plain]})
    for s in _subs_state(store.root)["subscriptions"]:
        if is_out(store, f"sub:{s['key']}"):
            continue
        for key, tell in s.get("tell", {}).items():
            if now - datetime.fromisoformat(tell["at"]) <= TELL_FOR:
                out.append({"text": tell["text"], "offer": _offer(store, s, key, now),
                            "covers": [(SUBSCRIPTIONS, s["key"], key)]})
    return out, said


def check(store: Store, now: datetime, send: Callable[[str], bool]) -> list[str]:
    """From the minute tick: reads new facts, keeps both files and sends what is worth saying. Cheap: a week of
    mail files and the ledger, no Claude run. Returns what was sent, for the log."""
    from . import offers, travel

    records = _mail(store.root, now)
    here = travel.local(now, travel.owner_zone(store.root, now))
    with store.locked():
        changed = []
        parcel_state = _parcels_state(store.root)
        news = _update_parcels(parcel_state, records, now)
        news |= _came_meanwhile(store.root, parcel_state["parcels"], now)
        if _while_away(store.root, parcel_state["parcels"], now, here) or news:
            _save(store.root / PARCELS, parcel_state)
            changed.append("parcels")
        sub_state = _subs_state(store.root)
        first = sub_state.get("filled") != FILLED  # what was there already is found quietly
        if first:
            sub_state = _fill(store, sub_state, now)
        if _update_subs(sub_state, records, store, now, first, here) or first:
            _save(store.root / SUBSCRIPTIONS, sub_state)
            changed.append("subscriptions")
        if changed:
            store.commit(f"Kept up to date: {' and '.join(changed)}")
        outbox, done = _outbox(store, now, here)
    sent = []
    for message in outbox:
        if not offers.tell(store, message["text"], message["offer"], send, now):
            break  # wrong-number is down: the rest at the next tick
        sent.append(message["text"])
        done += message["covers"]
    _mark_told(store, set(done), now, bool(sent))
    return sent


def _mark_told(store: Store, done: set[tuple[str, str, str]], now: datetime, sent: bool) -> None:
    """Takes what was told off the queue, and what is too late to be news."""
    with store.locked():
        any_changed = False
        for name, load, key_of in ((PARCELS, _parcels_state, "id"), (SUBSCRIPTIONS, _subs_state, "key")):
            if not (store.root / name).exists():
                continue
            changed = False
            state = load(store.root)
            for item in state["parcels" if name == PARCELS else "subscriptions"]:
                tells = item.get("tell", {})
                for key in list(tells):
                    if (name, item[key_of], key) in done or now - datetime.fromisoformat(tells[key]["at"]) > TELL_FOR:
                        item.setdefault("told", []).append(key)
                        del tells[key]
                        changed = True
            if changed:
                _save(store.root / name, state)
                any_changed = True
        if any_changed:
            store.commit("Told you about parcels and subscriptions" if sent else "Dropped old messages")
