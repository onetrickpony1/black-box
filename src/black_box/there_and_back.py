"""Before a trip and after it: one message three days before the owner leaves, with what falls while they are away, and
one when they are home again, with what is waiting for them. That their brief moves to another clock just happens.

The trips are those of `trips.spans`: from the mail, the calendar and what the owner said. Several places one after the
other are one trip. A trip that becomes known later than three days before gets its message at once, and in the night only
when they would have left by the morning.

What the message before a trip says isn't said again by itself: a parcel that comes while they are away has its offer here
and not in a message of its own (errands.py), the payments count as told (money.py), and a paper that runs out as mentioned
in the brief (mentions.py). A free trial and a yearly renewal keep their own message, which offers to cancel them.

Coming home is known from a flight that lands at home or a journey back in the calendar. After an end date the owner gave,
or a stay that ends, it is a guess, so the message says so and waits until the evening of that day. When they say it
themselves the chat gets the same text to answer with.

``trip-messages.json`` in the config folder has the trips told of before, when they were last welcomed home, and a coming
home that is still to be said.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from . import errands, travel, trips
from .config import config_dir, write_whole
from .store import Store, plural

log = logging.getLogger(__name__)

STATE = "trip-messages.json"
LEAD = 3  # days before leaving
AT = time(10)  # after the brief
UNTIL = time(21)
SAME_TRIP = timedelta(days=3)  # one that moved by less than this isn't told of again
SHORT = timedelta(hours=18)  # away for less than this isn't a trip
PAPERS = timedelta(days=30)  # after coming home that a paper running out is still said before leaving
EVENING = time(18)  # when a coming home known by its day alone is said
ON_THE_ROAD = timedelta(hours=6)  # from leaving to being home, as a guess
FOR = timedelta(hours=12)  # and for how long after it: later it is old news
KEEP = timedelta(days=400)
MOST = 3  # of one kind, by name
NOT_THE_TRIP = {"gifts", "subscriptions", "subscription", "utilities", "rent", "insurance", "software"}
ON_THE_WAY = {"travel", "transport", "eating-out", "food", "fuel"}  # what an emailed receipt of a trip is for


# the state

def _read() -> dict:
    try:
        state = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    before = state.get("before")
    state["before"] = [b for b in before if isinstance(b, dict) and _when(b.get("leaves"))] if isinstance(before, list) else []
    if not isinstance(state.get("home"), dict) or not _when(state["home"].get("at")):
        state.pop("home", None)
    return state


def _write(state: dict) -> None:
    config_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    write_whole(config_dir() / STATE, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def _when(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="minutes")


# the trips

def journeys(root, now: datetime) -> list[dict]:
    """Each trip from leaving to being home: {"places", "tz", "leaves", "from", "back" (None when it isn't known), "why"},
    on the computer's clock."""
    out: list[dict] = []
    for s in trips.spans(root, now):
        last = out[-1] if out else None
        if last and last["back"] and abs(s["from"] - last["back"]) <= timedelta(hours=1) \
                and not last["spans"][-1].get("home"):  # straight on to the next place
            last["places"] += [s["place"]] if s["place"] not in last["places"] else []
            last["spans"].append(s)
            last.update(back=s["back"] and max(s["back"], last["back"]), why=s["why"])
        else:
            out.append({"places": [s["place"]], "tz": s["tz"], "leaves": s.get("leaves") or s["from"], "from": s["from"],
                        "back": s["back"], "why": s["why"], "spans": [s]})
    return out


def _names(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _day(moment: datetime | date) -> str:
    return f"{moment:%a} {moment.day} {moment:%b}"


def _dates(trip: dict) -> str:
    """"Fri 15 to Tue 19 Jan", "Tue 29 Dec to Sun 3 Jan", or "from Fri 15 Jan"."""
    first, last = trip["leaves"], _last(trip)
    if last is None:
        return f"from {_day(first)}"
    return f"{first:%a} {first.day}{'' if (first.year, first.month) == (last.year, last.month) else f' {first:%b}'} to {_day(last)}"


def _last(trip: dict) -> date | None:
    """The day they come home."""
    if trip["back"] is None:
        return None
    # an all-day stay in the calendar ends at the midnight after its last day
    whole = trip["why"].startswith("calendar") and trip["back"].time() == time(0) and trip["back"].date() > trip["from"].date()
    return (trip["back"] - timedelta(minutes=1) if whole else trip["back"]).date()


# before leaving

def tick(store: Store, now: datetime, send: Callable[[str], bool]) -> list[str]:
    """From the minute tick: what is to be said of a trip that begins soon, or of coming home."""
    now = now.replace(second=0, microsecond=0)
    done = []
    known = journeys(store.root, now)
    for trip in known:
        if _to_tell(store, trip, now) and _before(store, trip, now, send):
            done.append(f"before the trip to {trip['places'][0]}")
    _came_home(store, known, now)
    if _welcome(store, now, send):
        done.append("welcome home")
    return done


def _told(trip: dict, state: dict) -> bool:
    return any(b.get("tz") == trip["tz"] and abs(_when(b["leaves"]) - trip["leaves"]) <= SAME_TRIP for b in state["before"])


def _sets_off(trip: dict) -> datetime:
    """When they leave. A stay known by its day alone begins at midnight on paper: they leave some time that day."""
    return trip["leaves"] if trip["leaves"].time() != time(0) else trip["leaves"].replace(hour=12)


def _coming_up(trip: dict, now: datetime) -> bool:
    long = trip["back"] is None or trip["back"] - trip["leaves"] >= SHORT
    return long and _sets_off(trip) > now and not _told(trip, _read())


def _to_tell(store: Store, trip: dict, now: datetime) -> bool:
    """Whether now is the moment: from three days before, by day, or whenever it is when the next day would be too late."""
    if not _coming_up(trip, now):
        return False
    owner = travel.owner_zone(store.root, now)
    here = travel.local(now, owner)
    if (travel.local(trip["leaves"], owner).date() - here.date()).days > LEAD:
        return False
    if AT <= here.time() < UNTIL:
        return True
    nxt = datetime.combine(here.date() + timedelta(days=here.time() >= UNTIL), AT)
    return travel.pc_time(travel.aware(nxt, owner)) + timedelta(hours=3) > _sets_off(trip)


def has_it(root, span: dict, now: datetime) -> bool:
    """For a parcel that comes during a stretch away: whether the message before that trip is still to come and says it."""
    return any(_coming_up(t, now) and any(s["from"] == span["from"] for s in t["spans"]) for t in journeys(root, now))


def _before(store: Store, trip: dict, now: datetime, send: Callable[[str], bool]) -> bool:
    from . import offers

    end = _last(trip) or (trip["leaves"] + trips.OPEN_END).date()
    today = travel.local(now, travel.owner_zone(store.root, now)).date()
    parts, notes, offer, missed = [], [], None, False
    for look in (_papers, _payments, _parcels):
        try:
            found = look(store, trip, today, end, now)
        except Exception as exc:  # noqa: BLE001 - the rest is worth knowing all the same
            log.warning("a part of what falls during a trip couldn't be read: %s", exc)
            missed = True
            continue
        parts += found[0]
        notes += found[1]
        offer = offer or found[2]
    if not parts and missed:
        return False  # "nothing" would be a guess: tried again next minute, until they leave
    text = f"🧳 {_names(trip['places'])}, {_dates(trip)}."
    if parts:
        text += " While you're away" if _last(trip) else " In the first three weeks"
        text += f": {'; '.join(parts)}." if len(parts) < 3 else ":\n" + "\n".join(f"- {p[:1].upper()}{p[1:]}" for p in parts)
    else:
        text += " Nothing falls due while you're away." if _last(trip) else " Nothing falls due in the first three weeks."
    if offer and len(parts) > 2:
        offer = {**offer, "question": f"\n{offer['question']}"}
    if not offers.tell(store, text, offer, send, now):
        return False
    state = _read()
    old = [b for b in state["before"] if _when(b["leaves"]) > now - KEEP]
    state["before"] = [*old, {"tz": trip["tz"], "leaves": _iso(trip["leaves"]), "told": _iso(now)}]
    _write(state)
    for note in notes:
        try:
            note()
        except Exception as exc:  # noqa: BLE001 - said once more by itself is better than this message twice
            log.warning("what the message before a trip said couldn't be noted: %s", exc)
    return True


def _papers(store: Store, trip: dict, today: date, end: date, now: datetime) -> tuple[list[str], list, None]:
    """What runs out or is due by a day while they are away, and a paper that runs out soon after."""
    from . import brief, mentions

    out, said = [], {}
    back = _last(trip)
    for c in brief.coming(store, today, (end - today).days + PAPERS.days):
        expires = c.key.startswith("doc:") and c.what.endswith(" expires")
        if c.when <= today or not expires and (c.when > end or not c.key.startswith(("doc:", "return:"))):
            continue
        what = f"{c.what} {_day(c.when)}" if expires or c.what.endswith(" due") else f"{_day(c.when)} is the {c.what}"
        if back and c.when > back:
            what += f", {_after((c.when - back).days)} you're back"
        out.append(what)
        said[c.key] = {"stage": mentions.stage((c.when - today).days, c.stages) or c.stages[0]}
    return out, [lambda: mentions.note(store, said, None, now)] if said else [], None


def _after(days: int) -> str:
    return "the day after" if days == 1 else f"{days} days after" if days < 12 else \
        f"{('two', 'three', 'four')[min(2, round(days / 7) - 2)]} weeks after"


def _payments(store: Store, trip: dict, today: date, end: date, now: datetime) -> tuple[list[str], list, None]:
    """What leaves the account and wasn't told by the month's message yet, and bills they have to pay themselves."""
    from . import bills, mentions, money

    first = today + timedelta(days=1)
    known = errands._day(money._state(store).get("told_until"))
    found = [p for p in money.payments(store, first, end, today) if not p.get("own")]
    taken = [p for p in found if not p.get("by_hand") and not (known and p["when"] <= known)]
    if any(p.get("bounced") for p in taken):
        taken = []  # the month's message says by when to top up
    out, notes = [], []
    if taken:
        names = list(dict.fromkeys(money._names(taken)))
        sums = " and ".join(errands._money(v, "" if cur == "?" else cur) for cur, v in sorted(money.total(taken).items()))
        unknown = any(p["amount"] is None for p in taken)
        if len(taken) == 1:
            out.append(f"{names[0]}{f' ({sums})' if sums else ''} leaves your account {_day(taken[0]['when'])}")
        else:
            more = [*names[:MOST], f"{len(names) - MOST} more"] if len(names) > MOST + 1 else names
            out.append(f"{'at least ' if unknown and sums else ''}{sums or plural(len(taken), 'payment')} "
                       f"leave{'s' if sums and len(money.total(taken)) == 1 else ''} your account "
                       f"{money._span(taken[0]['when'], taken[-1]['when'])} ({_names(more)})")
        by = max(money.last_day_to_pay_in(taken[0]["when"]), today)
        out[-1] += f", so have it there by {'today' if by == today else _day(by)}"
        notes.append(lambda: money.told(store, (first, end), now))
    by_hand = [p for p in found if p.get("by_hand") and p["when"] >= trip["leaves"].date()]
    for p in by_hand[:MOST]:
        amount = errands._money(p["amount"], p["currency"])
        out.append(f"{p['name']}{f', {amount},' if amount else ''} is yours to pay by {_day(p['when'])}")
    if by_hand:
        state = mentions.read(store)
        names_ = {f"bill:{mentions.plain(b['company'])}" for b in bills._state(store)["bills"]
                  if any(p["key"] == f"bill:{b['id']}" for p in by_hand)}
        said = {i["key"]: i["said"] for i in bills.brief_items(store, today, state["said"], state["left_out"]) if i["key"] in names_}
        notes.append(lambda: mentions.note(store, said, None, now))
    return out, notes, None


def _parcels(store: Store, trip: dict, today: date, end: date, now: datetime) -> tuple[list[str], list, dict | None]:
    from . import mentions, offers

    out, ids, offered = [], [], []
    left_out = mentions.read(store)["left_out"]
    for p in errands._parcels_state(store.root)["parcels"]:
        eta = errands._day(p.get("eta"))
        if not eta or not p.get("live") or "away" in p.get("told", []) or f"parcel:{p['id']}" in left_out \
                or p.get("status") in ("delivered", "failed", "to_pickup", "ready"):
            continue
        span = trips.on(store.root, eta, now)
        if span is None or all(s["from"] != span["from"] for s in trip["spans"]):
            continue
        to = travel._fact_zone("", p.get("to", ""))
        if to and to != travel.zone_name(travel.pc_zone()):
            continue  # it goes to where they will be, or it is a present
        what = f"{'the ' if p.get('item') else ''}{p['item'] if p.get('item') else errands._what(p)}"
        what += f" from {errands._shop(p['merchant'])}" if p.get("item") and p.get("merchant") else ""
        out.append(f"{re.sub(r'^the (?=(?:the|a|an|my|two|three|[0-9]+) )', '', what)}, due {_day(eta)}"
                   + ("" if to else f", if it's going to {trips.home_name()}"))
        ids.append(p["id"])
        whole = {**span, "to": trip["back"] or span["to"]}
        if to and (offer := offers.move_delivery(p, eta, whole)):
            offered.append((what, offer))
    offer = offered[0][1] if offered else None
    if len(out) > 1 and offer:
        offer = {**offer, "question": f"Want me to ask for a later day or a pick-up point for {offered[0][0]}?"}
    return out, [lambda: _parcels_told(store, ids)] if ids else [], offer


def _parcels_told(store: Store, ids: list[str]) -> None:
    with store.locked():
        state = errands._parcels_state(store.root)
        for p in state["parcels"]:
            if p["id"] in ids:
                p.setdefault("told", []).append("away")
                p.get("tell", {}).pop("away", None)
        errands._save(store.root / errands.PARCELS, state)
        store.commit("Told you what comes while you're away")


# home again

def ended(store: Store, was: dict, now: datetime) -> None:
    """The end date the owner gave (was: where they were until then) has passed: that is when they leave, so they are home
    some hours later, or that evening when only the day is known."""
    until = _when(was["until"]) or now
    at = datetime.combine(until.date(), EVENING) if until.time() == time(0) else \
        travel.pc_time(travel.aware(until, travel.zone(was["tz"]))) + ON_THE_ROAD
    if any(t["from"] <= now and t["back"] and now < t["back"] for t in journeys(store.root, now)):
        return  # a flight or the calendar knows better when they are back
    if not _welcomed(_when(was["since"]), now):
        _pend(_when(was["since"]), travel._by_day(max(at, now), travel.pc_zone()), False)


def landed(store: Store, leaves: datetime | None, now: datetime) -> None:
    """A flight has brought them home, just now."""
    if not _welcomed(leaves, now) and not (leaves and now - leaves < SHORT):
        _pend(leaves, now, True)


def left_on(store: Store, now: datetime) -> datetime | None:
    """When the trip they are on, or have just come back from, began."""
    here = travel.read(store.root)
    trip = next((t for t in reversed(journeys(store.root, now)) if t["leaves"] <= now and (
        t["back"] is None or t["back"] > now - FOR) and t["why"] != "you said so"), None)  # when they said it says less
    if trip:
        return trip["leaves"]
    if here["place"] != travel.HOME:
        return _when(here["since"])
    return _when((_read().get("home") or {}).get("left"))


def _pend(leaves: datetime | None, at: datetime, sure: bool) -> None:
    state = _read()
    state["home"] = {"left": _iso(leaves) if leaves else "", "at": _iso(at), "sure": sure}
    _write(state)


def _welcomed(leaves: datetime | None, now: datetime) -> bool:
    """Whether they were welcomed home from this trip already."""
    at = _when(_read().get("welcomed"))
    return bool(at) and at >= (leaves or now - timedelta(days=1))


def _came_home(store: Store, known: list[dict], now: datetime) -> None:
    """A trip that ended by the calendar, or by the last day of a stay."""
    here = travel.read(store.root)
    for trip in known:
        back = trip["back"]
        if back is None or back - trip["leaves"] < SHORT:
            continue
        sure = back.time() != time(0) and "stay" not in trip["why"]
        at = back if sure else datetime.combine(_last(trip), EVENING)
        if not at <= now < at + FOR or _welcomed(trip["leaves"], now) or _read().get("home"):
            continue
        said = _when(here["since"])
        if here["place"] != travel.HOME:
            if here["by"] == "you" and (here["until"] and not travel._ended(here, now) or said and said >= at):
                continue  # they said that they stay longer
            travel.set_location(store, travel.HOME, now=now, by="the end of the trip")
        elif here["by"] == "you" and said and said >= trip["leaves"]:
            continue  # they said that they're home
        _pend(trip["leaves"], at if sure else travel._by_day(now, travel.pc_zone()), sure)


def _welcome(store: Store, now: datetime, send: Callable[[str], bool]) -> bool:
    state = _read()
    home = state.get("home")
    if not home or _when(home["at"]) > now:
        return False
    leaves = _when(home.get("left"))
    fresh = now - _when(home["at"]) <= FOR and travel.read(store.root)["place"] == travel.HOME and not _welcomed(leaves, now)
    if fresh and not send(welcome(store, leaves, now, bool(home.get("sure")))):
        return False  # wrong-number is down: again next minute
    state.pop("home")
    if fresh:
        state["welcomed"] = _iso(now)
    _write(state)
    if fresh:
        _parcels_waited(store)
    return fresh


def said_home(store: Store, leaves: datetime | None, now: datetime) -> str:
    """For the chat, when the owner says that they are home: what to answer, or "" when they were welcomed already."""
    state = _read()
    state.pop("home", None)
    done = _welcomed(leaves, now) or bool(leaves) and now - leaves < SHORT
    if not done:
        state["welcomed"] = _iso(now)
    _write(state)
    if done:
        return ""
    text = welcome(store, leaves, now)
    _parcels_waited(store)
    return text


def _parcels_waited(store: Store) -> None:
    """What came while they were away has been said: those parcels are kept no longer than others."""
    try:
        with store.locked():
            state = errands._parcels_state(store.root)
            if found := [p for p in state["parcels"] if p.get("while_away")]:
                for p in found:
                    p["while_away"] = False
                errands._save(store.root / errands.PARCELS, state)
                store.commit("Told you what came while you were away")
    except Exception as exc:  # noqa: BLE001 - they were welcomed home, whatever happens here
        log.warning("what came meanwhile couldn't be noted as told: %s", exc)


def welcome(store: Store, leaves: datetime | None, now: datetime, sure: bool = True) -> str:
    """"🏠 Welcome home. Waiting for you: 2 parcels (kettle, Example Shop). ..." """
    parts, todo, missed = [], [], False
    for look, into in ((_came, parts), (_sheets, parts), (_todo, todo)):
        try:
            into += look(store, leaves, now)
        except Exception as exc:  # noqa: BLE001 - the rest is worth knowing all the same
            log.warning("a part of what waits at home couldn't be read: %s", exc)
            missed = True
    out = ["🏠 Welcome home." if sure else "🏠 Home again?"]
    if parts:
        out.append(f"Waiting for you: {_names(parts)}.")
    if todo:
        more = [*todo[:MOST], f"{len(todo) - MOST} more"] if len(todo) > MOST + 1 else todo
        out.append(f"Still to do: {'; '.join(more)}.")
    if not parts and not todo and not missed and not _still_open(store, now):
        out.append("Nothing waiting.")
    try:
        if cost := _cost(store, leaves, now):
            out.append(f"The trip came to {cost} by your receipts.")
    except Exception as exc:  # noqa: BLE001
        log.warning("what a trip cost couldn't be added up: %s", exc)
    if not sure:
        out.append("Tell me if you're still away.")
    return " ".join(out)


def _still_open(store: Store, now: datetime) -> bool:
    """Whether a bill or an email waits, which the brief says: then "nothing waiting" wouldn't be true."""
    from . import bills, mail

    try:
        return bool(bills.groups(store) or mail.awaiting_reply(store.root, now))
    except Exception:  # noqa: BLE001 - not known
        return True


def _came(store: Store, leaves: datetime | None, now: datetime) -> list[str]:
    """Parcels to collect, and those that came while they were away."""
    from . import mentions

    left_out = mentions.read(store)["left_out"]
    collect, came = [], []
    for p in errands._current(errands._parcels_state(store.root)["parcels"], now.date()):
        to = travel._fact_zone("", p.get("to", ""))
        if f"parcel:{p['id']}" in left_out or to and to != travel.zone_name(travel.pc_zone()):
            continue
        carrier = errands.CARRIER.match(p.get("carrier", ""))
        name = p.get("item") or errands._shop(p.get("merchant") or "") or (carrier.group() if carrier else "")
        if p.get("status") == "ready":
            by = errands._day(p.get("collect_by"))
            if by and by < now.date():
                continue
            collect.append((name, f" by {_day(by)}" if by else ""))
        elif p.get("status") == "delivered" and (day := errands._day(p.get("delivered"))) and leaves and day >= leaves.date():
            came.append(name)
    out = []
    if came:
        names = ", ".join(n for n in came if n)
        out.append(("a parcel" if len(came) == 1 else f"{len(came)} parcels") + (f" ({names})" if names else ""))
    out += [f"{f'a parcel ({name})' if name else 'a parcel'} to collect{by}" for name, by in collect]
    return out


def _sheets(store: Store, leaves: datetime | None, now: datetime) -> list[str]:
    """The hours sheet of a job whose period ended while they were away, when none was made yet."""
    from . import hours
    from .store import slug, slugs_before

    out = []
    for j in hours._load(store, strict=True):
        end = hours._day(j["end"])
        if not leaves or not leaves.date() <= end <= now.date() or not hours._done(j):
            continue
        names = {slug(j["name"], 30), *slugs_before(j["name"], 30)}
        if not any(list((store.root / "docs" / "work").glob(f"hours-{name}-*.pdf")) for name in names):
            out.append(f"the hours sheet of {j['name']} to sign")
    return out


def _todo(store: Store, leaves: datetime | None, now: datetime) -> list[str]:
    """What is still to do and is asked about in the coming two days: what waited until they were back is among it."""
    from . import brief
    from .schedule import Schedule

    schedule = Schedule(store)
    soon = travel.local(now, travel.owner_zone(store.root, now)) + timedelta(days=2)
    found = [r for r in schedule.reminders(strict=True) if r.get("until_done") and schedule.local_when(r, now) <= soon]
    out = []
    for r in sorted(found, key=lambda r: r["when"]):
        by = re.search(r"\((by [^()]+)\)\s*$", r["text"])
        out.append(brief._brief(r["text"]) + (f" {by[1]}" if by else ""))
    return out


def _cost(store: Store, leaves: datetime | None, now: datetime) -> str:
    """What was spent on the way, by the receipts they gave: "" with fewer than two, which would be half the story."""
    from . import mailreceipts

    if not leaves:
        return ""
    by_mail = {mailreceipts._sidecar(str(r["file"])) for r in mailreceipts.entries(store.root) if r.get("file")}
    sums: dict[str, float] = {}
    count = 0
    for row in store.ledger():
        category = str(row.get("category") or "").casefold()
        if not leaves.date().isoformat() <= str(row.get("date")) <= now.date().isoformat() or category in NOT_THE_TRIP \
                or mailreceipts._sidecar(row.get("file") or "") in by_mail and category not in ON_THE_WAY:
            continue
        total = float(row.get("total") or 0)
        sums[row.get("currency") or "EUR"] = sums.get(row.get("currency") or "EUR", 0.0) + total
        count += total > 0
    if count < 2:
        return ""
    return " and ".join(f"{cur} {v:.2f}" for cur, v in sums.items() if v > 0)
