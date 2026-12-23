"""What the brief has mentioned already, so it says a coming date when it is new and again when it is close instead of
every day, and what the owner told black-box to leave out ("stop telling me about that warranty").

Kept in ``mentions.json`` in the data folder: what was said and how close it was then, the lines of the last brief (what
"leave that out" is about), and what is left out. Everything has a key ("receipt:receipts/2026/12/x.jpg", "parcel:1a2b").
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from .store import FilingError, Store

FILE = "mentions.json"
KEEP = timedelta(days=400)
AHEAD = 400  # days of coming dates that can be left out before they are ever mentioned


def _state(store: Store) -> dict:
    from .errands import _load

    state = _load(store.root / FILE, {})
    for key, empty in (("said", {}), ("last", []), ("left_out", {})):
        if not isinstance(state.get(key), type(empty)):
            state[key] = empty
    return state


def _save(store: Store, state: dict, message: str) -> None:
    from .errands import _save as write

    write(store.root / FILE, state)
    store.commit(message)


def read(store: Store) -> dict:
    """The state for the brief. A broken file reads as nothing said yet: a date said twice is better than no brief."""
    try:
        return _state(store)
    except FilingError:
        return {"said": {}, "last": [], "left_out": {}}


def plain(text: str) -> str:
    """A line's words without its numbers: the same line on another day has the same ones."""
    return " ".join(re.findall(r"[^\W\d_]+", text.casefold()))


def is_out(store: Store, key: str) -> bool:
    return key in read(store)["left_out"]


# said already

def stage(gap: int, stages: tuple[int, ...]) -> int | None:
    """How close a day `gap` days off is, of the stages it is mentioned at (30, 7, 0), or None when it is further."""
    return min((s for s in stages if s >= gap >= 0), default=None)


def worth(state: dict, key: str, gap: int, stages: tuple[int, ...]) -> bool:
    now = stage(gap, stages)
    if now is None or key in state["left_out"]:
        return False
    before = (state["said"].get(key) or {}).get("stage")
    return not isinstance(before, int) or now < before


def note(store: Store, said: dict[str, dict], lines: list[dict] | None, now: datetime) -> None:
    """The brief went out: what it said, and its lines."""
    with store.locked():
        state = _state(store)
        day = now.date().isoformat()
        for key, how in said.items():
            state["said"][key] = {**how, "on": day}
        oldest = (now - KEEP).date().isoformat()
        state["said"] = {k: v for k, v in state["said"].items() if str(v.get("on", "")) >= oldest}
        if lines is not None:
            state["last"] = lines
        _save(store, state, "Noted what the brief said")


# leaving out

def _things(store: Store, state: dict, today: date) -> dict[str, str]:
    """All that can be left out now: key -> how it was said."""
    from . import brief, errands, money

    out = {r["key"]: r["text"] for r in state["last"] if isinstance(r, dict) and r.get("key") and r.get("text")}
    out |= {c.key: c.what for c in brief.coming(store, today, AHEAD)}
    out = {k: v for k, v in out.items() if not k.startswith(brief.SUB)}  # known by its subscription, below
    try:
        for p in errands._parcels_state(store.root)["parcels"]:
            out[f"parcel:{p['id']}"] = " ".join(str(p.get(k) or "") for k in ("item", "merchant", "carrier")).strip()
        for s in errands._subs_state(store.root)["subscriptions"]:
            out[f"sub:{s['key']}"] = str(s.get("merchant"))
        for f in money._state(store)["fixed"]:
            out[f"fixed:{f['id']}"] = f"{f['name']} (fixed payment)"
    except (FilingError, KeyError):
        pass
    from . import bills, checks, evening, hours

    out |= checks.things(store) | hours.things(store) | evening.things(store)
    for group in bills.groups(store):
        out[f"bill:{plain(group[0]['company'])}"] = f"{group[0]['company']} (unpaid)"
    from . import loose_ends, owed, papers

    out = {**owed.things(store, out), papers.KEY: "tickets, boarding passes and booking files when you need them"}
    try:
        out |= {f"loose:{r['id']}": f"{r['from']} {r.get('what', '')} (waiting for it)" for r in loose_ends.listed(store)}
    except (FilingError, KeyError):
        pass
    return out


def _find(things: dict[str, str], what: str) -> list[str]:
    from .said import telling, words

    if what.strip() in things:
        return [what.strip()]
    want = telling(what) - {"brief", "warranty", "parcel", "date", "leave", "stop", "telling"} or words(what)
    have = {k: words(f"{k.split(':', 1)[-1]} {text}") for k, text in things.items()}
    whole = [k for k, w in have.items() if want <= w]
    if whole:
        return whole
    most = max((len(want & w) for w in have.values()), default=0)
    return [k for k, w in have.items() if most and len(want & w) == most]


def leave_out(store: Store, what: str, every: bool = False, undo: bool = False, now: datetime | None = None) -> list[str]:
    """Leaves something out of what black-box says by itself, by a few words of it, from now on; undo brings it back.
    Returns what. A bill is dropped and a calendar event skipped the way their own tools do it."""
    from . import bills, calendar, checks

    now = now or datetime.now()
    if not what.strip():
        raise FilingError("say what to leave out, in a few of its words")
    with store.locked():
        state = _state(store)
        if undo:
            things = {k: v.get("what", k) for k, v in state["left_out"].items()}
            things |= {f"event:{r['title']}|{r['day']}": f"{r['title']}, {r['day']}" for r in calendar._skips()}
            things |= {f"bill:{plain(b['company'])}": f"{b['company']} (unpaid)" for b in bills._state(store)["bills"]
                       if b.get("state") == "ignored" and b.get("by") == bills.YOU}
        else:
            things = {k: v for k, v in _things(store, state, now.date()).items() if k not in state["left_out"]}
        found = _find(things, what)
        if not found:
            raise FilingError(f"nothing {'left out' if undo else 'I mention'} fits {what!r}. There is: "
                              + ("; ".join(list(things.values())[:20]) or "nothing")
                              + ("" if undo else ". For emails about something, use add_mail_rule instead"))
        if len(found) > 1 and not every:
            raise FilingError("more than one fits. If they mean all of them, call this again with every=true; if you "
                              "can't tell, ask in one line which: " + "; ".join(things[k] for k in found[:8]))
        for key in found:
            kind, _, rest = key.partition(":")
            if kind == "reminder":
                raise FilingError(f"that is a reminder: cancel_reminder with id {rest}")
            if kind == "event":
                title, _, day = rest.rpartition("|")
                calendar.skip(title, date.fromisoformat(day), undo, now=now)
            elif kind == "check":
                checks.stop(store, rest, now)
            elif kind == "bill" and key not in state["left_out"]:
                bills.mark(store, things[key].removesuffix(" (unpaid)"), "open" if undo else "ignored", now)
            elif undo:
                state["left_out"].pop(key)
            else:
                state["left_out"][key] = {"what": things[key], "at": now.isoformat(timespec="minutes")}
        _save(store, state, f"{'Back in' if undo else 'Left out'}: {', '.join(things[k] for k in found)[:80]}")
    return [things[k] for k in found]
