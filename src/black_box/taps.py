"""A tap is an answer: buttons (reactions) under a message that asks or reminds, and marks that show how it ended.

`wrong-number notify --react` puts the buttons there and gives back which message it was; it is kept in ``taps.json`` in the
config folder with what the message is about. The owner's tap makes wrong-number run `black-box tapped` (its config.toml,
`on_reaction`), and taking the tap away runs it too. `tidy`, from the minute tick and after a tap, makes what stands under
each message match how things are now: the buttons while it is open, one mark once it is settled, by a tap, by typing,
by itself or by running out. So nothing that settles a thing has to know about its message.

What gets buttons: an offer whose yes can be taken back or asks again before anything final (TAPPABLE), and a reminder of
something to do. Never an errand's own question before its last step, or a message to a person: those want a typed yes. An email is the
exception, as the owner asked for it: the message with the buttons has the whole of it, and a tap sends that one only.

A message with several reminders has no single answer: ✅ would say all are done, or one without saying which. It gets a
button for each number, which is that reminder done and nothing else. "Later" and "stop asking" stay typed there. When
something that only passes by (an appointment) came in the same message as one thing to do, there are no numbers in it, so
no buttons either.

The buttons go only where wrong-number says they are. An older one, one without `on_reaction`, or a server that refuses
them: the message keeps the words it always had ("(yes / no)"), and nothing is kept here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path

from .config import config_dir, write_whole
from .store import FilingError, Store, _commit_lock

log = logging.getLogger(__name__)

FILE = "taps.json"
HANDED = "handed.json"  # what the chat is to do for a tap, until its hook has given it (posted.py)
KEEP = timedelta(days=60)
HANDED_FOR = timedelta(hours=6)
YES, NO, DONE, LATER, STOP, OVER = "👍", "👎", "✅", "💤", "🔕", "⌛"
NUMBERS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣"]
# an offer of one of these can be answered with a tap. Not "errand" (its question before the last step) or a Signal
# message, and a new kind only once it is put here
TAPPABLE = {"add_reminder", "add_calendar_event", "start_errand", "errand_next", "chase", "loose_end", "just_do_it",
            "send_email"}
ENDING = re.compile(r"\s*\(yes / no\)$")
ASKS = re.compile(r"\nDone(?: \(which number\?\))?, later, or stop asking\?$")
TEACH = 3  # messages that say what their buttons mean, for each set of them
WAIT = 15  # seconds a tap waits for its message to be noted: it can be quicker than the sending was
TRIES = 20  # minutes of trying to put one mark, then it is let be
SOON = timedelta(hours=3)  # "later" is at least this far away
PROGRAM = "[notification]"  # how wrong-number begins what a program, not the owner, says to the chat
AGAIN = "Take the tap away and tap again, or say it in words."


# the file. Its lock may be taken while the data folder's is held, never the other way round

def _read() -> dict:
    try:
        data = json.loads((config_dir() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    posts = data.get("posts")
    good = {k: v for k, v in posts.items() if isinstance(v, dict)
            and all(isinstance(v.get(n), str) for n in ("at", "kind"))
            and all(isinstance(v.get(n), list) for n in ("ids", "keys", "shown", "on"))
            and all(isinstance(v.get(n), dict) for n in ("texts", "next", "did"))} if isinstance(posts, dict) else {}
    return {"posts": good, "taught": data["taught"] if isinstance(data.get("taught"), dict) else {}}


@contextmanager
def _changing() -> Iterator[dict]:
    config_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    with _commit_lock(config_dir() / "taps.lock", None):
        data = _read()
        before = json.dumps(data, ensure_ascii=False)
        yield data
        text = json.dumps(data, ensure_ascii=False)
        if text != before:
            write_whole(config_dir() / FILE, text + "\n")


def _update(post: str, **new) -> None:
    with _changing() as data:
        if post in data["posts"]:
            data["posts"][post].update(new)


def _mark_of(text: str) -> str:
    """Tells whether a reminder still says what the message said, without keeping its words."""
    return hashlib.sha256(text.encode()).hexdigest()[:8]


# sending

_asking: ContextVar[dict | None] = ContextVar("asking", default=None)


@contextmanager
def _about(row: dict, words: Callable[[str], str | None]) -> Iterator[None]:
    """What is sent inside this is about `row`. words: the message as it reads with buttons, None when it isn't the one."""
    token = _asking.set({"row": row, "words": words})
    try:
        yield
    finally:
        _asking.reset(token)


@contextmanager
def offering(item: dict) -> Iterator[None]:
    """Around sending a suggestion."""
    if item.get("action") not in TAPPABLE:
        yield
        return

    def words(text: str) -> str | None:
        return ENDING.sub("", text) if ENDING.search(text) else None

    with _about({"kind": "suggestion", "ids": [item["id"]], "keys": [YES, NO], "texts": {}}, words):
        yield


@contextmanager
def reminding(together: list[dict]) -> Iterator[None]:
    """Around sending the reminders that are due together."""
    todo = [r for r in together if r.get("until_done")]
    if not todo or len(todo) > len(NUMBERS) or len(todo) == 1 and len(together) > 1:
        yield
        return
    asked = any(r.get("asked") for r in together)
    keys = NUMBERS[:len(todo)] if len(todo) > 1 else [DONE, LATER, STOP] if asked else [DONE, LATER]

    def words(text: str) -> str | None:
        if not text.startswith("⏰"):
            return None
        text = ASKS.sub("", text)
        if len(todo) > 1:
            return text + "\nTap the number of what's done" + (", or say later or stop asking." if asked else ".")
        if int(_read()["taught"].get(str(len(keys))) or 0) >= TEACH:
            return text
        return text + f"\n{DONE} done · {LATER} tomorrow" + (f" · {STOP} stop asking" if asked else "")

    with _about({"kind": "reminder", "ids": [r["id"] for r in todo], "keys": keys,
                 "texts": {r["id"]: _mark_of(r["text"]) for r in todo}}, words):
        yield


def post(exe: str, text: str, picture: Path | None = None) -> bool | None:
    """Sends the message with its buttons, when it is one that has them. None: it isn't, or this wrong-number can't, so it is
    still to be sent the usual way."""
    asking = _asking.get()
    words = asking["words"](text) if asking else None
    if asking is None or words is None:
        return None
    from .schedule import CHAT

    row = asking["row"]
    buttons = [part for key in row["keys"] for part in ("--react", key)]
    args = [exe, *(["send", str(picture), "--caption", words] if picture else ["notify"]), "--chat", CHAT, "--json",
            *buttons, "--fallback", text, *([] if picture else [words])]
    try:
        ran = subprocess.run(args, capture_output=True, text=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if ran.returncode == 2 and "--react" in ran.stderr:
        return None  # an older one, or one that was updated and not restarted yet
    if ran.returncode:
        return False
    try:
        made = json.loads(ran.stdout)
        if made["reactions"] and isinstance(made["post"], str):
            _keep(made["post"], row)
    except (ValueError, KeyError, TypeError, OSError) as exc:  # it went out all the same
        log.warning("which message it was couldn't be noted: %s", exc)
    return True


def _keep(ident: str, row: dict) -> None:
    now = datetime.now()
    with _changing() as data:
        oldest = (now - KEEP).isoformat()
        data["posts"] = {k: v for k, v in data["posts"].items() if v["at"] >= oldest}
        data["posts"][ident] = {**row, "at": now.isoformat(), "shown": row["keys"], "on": [], "next": {}, "did": {}}
        if row["kind"] == "reminder" and len(row["ids"]) == 1:
            kind = str(len(row["keys"]))
            data["taught"][kind] = int(data["taught"].get(kind) or 0) + 1


# what stands under each message

class _Things:
    """How the suggestions and reminders are now. Raises FilingError when a file can't be read: then nothing is marked."""

    def __init__(self, store: Store, posts: dict[str, dict], now: datetime):
        from . import suggestions
        from .schedule import Schedule

        self.now = now
        self.suggestions = {i["id"]: i for i in suggestions._load(store, strict=True)}
        self.reminders = {r["id"]: r for r in Schedule(store).reminders(include_done=True, strict=True)}
        self.newest: dict[str, str] = {}  # reminder -> the last message about it
        for ident, row in sorted(posts.items(), key=lambda p: p[1]["at"]):
            if row["kind"] == "reminder":
                self.newest.update(dict.fromkeys(row["ids"], ident))

    def says_so(self, row: dict, rid: str) -> dict | None:
        """The reminder, when it is still open and still says what the message says."""
        item = self.reminders.get(rid)
        return item if item and not item.get("done") and _mark_of(item["text"]) == row["texts"].get(rid) else None

    def wanted(self, ident: str, row: dict) -> list[str]:
        from . import suggestions

        if row["kind"] == "suggestion":
            item = self.suggestions.get(row["ids"][0]) or {}
            if suggestions.is_open(item, self.now):
                return row["keys"]
            return [{"accepted": DONE, "declined": NO}.get(str(item.get("state")), OVER)]
        if not {DONE, STOP, *NUMBERS} & set(row["did"]) and ident not in map(self.newest.get, row["ids"]):
            return [LATER] if row["shown"] == [LATER] else [OVER]  # asked again further down
        still = [rid for rid in row["ids"] if self.newest.get(rid) == ident and self.says_so(row, rid)]
        if len(row["ids"]) > 1 and still:
            return [NUMBERS[row["ids"].index(rid)] for rid in still]
        if still:
            moved = row["next"].get(still[0], self.reminders[still[0]]["when"]) != self.reminders[still[0]]["when"]
            return [LATER] if moved or LATER in row["did"] else row["keys"]
        ended = [self.reminders.get(rid) or {} for rid in row["ids"]]
        if not all(r.get("done") for r in ended):
            return [OVER]  # it says something else by now
        return [STOP] if all(r.get("cancelled") for r in ended) else [DONE]


def _exe() -> str:
    return shutil.which("wrong-number") or str(Path.home() / ".local" / "bin" / "wrong-number")


def tidy(store: Store, now: datetime | None = None) -> int:
    """Makes the marks right where they aren't. Quiet: a reaction buzzes nobody. Returns how many were changed."""
    now = now or datetime.now()
    posts = _read()["posts"]
    if not posts:
        return 0
    things = _Things(store, posts, now)
    changed = failed = 0
    for ident, row in sorted(posts.items(), key=lambda p: int(p[1].get("tries") or 0)):
        _note_next(things, ident, row)
        want = things.wanted(ident, row)
        if want == row["shown"] or int(row.get("tries") or 0) >= TRIES:
            continue
        try:
            code = subprocess.run([_exe(), "react", ident, *want], capture_output=True, text=True, check=False,
                                  timeout=60).returncode
        except (OSError, subprocess.TimeoutExpired):
            code = 1
        if code == 0:
            _update(ident, shown=want, tries=0)
            changed += 1
        elif code == 2:  # it doesn't know that message any more
            with _changing() as data:
                data["posts"].pop(ident, None)
        else:
            _update(ident, tries=int(row.get("tries") or 0) + 1)
            failed += 1
            if failed > 1:
                break  # it is down: at the next tick
    return changed


def _note_next(things: _Things, ident: str, row: dict) -> None:
    """When each reminder is asked again if nobody says anything: another time than that means "later" was said."""
    from . import travel
    from .schedule import moment_of

    sent = travel.aware(datetime.fromisoformat(row["at"]), travel.pc_zone())
    new = {rid: item["when"] for rid in row["ids"] if rid not in row["next"] and (item := things.reminders.get(rid))
           and not item.get("done") and moment_of(item) > sent}
    if new:
        row["next"] |= new
        _update(ident, next=row["next"])


# a tap

def tapped(store: Store, change: str, key: str, ident: str, now: datetime | None = None, wait: float = WAIT) -> str:
    """The owner tapped a button ("added") or took the tap away ("removed"). Returns what to tell them: nothing when the
    mark says it all."""
    now = now or datetime.now()
    end = time.monotonic() + wait
    while ident not in _read()["posts"] and time.monotonic() < end:
        time.sleep(0.2)  # the message is up before the sender has heard so
    if ident not in _read()["posts"]:
        return "I've lost track of what that was about. Say it in words." if change == "added" else ""
    say, hand = "", None
    try:
        with store.locked():  # taps and typed answers one at a time
            row = _read()["posts"][ident]
            things = _Things(store, _read()["posts"], now)
            _note_next(things, ident, row)
            on = [k for k in row["on"] if k != key]
            if change == "added":
                row["on"] = [*on, key]
                if key in row["did"]:  # handed over a second time: only what the chat may have missed is done again
                    hand = row["did"][key].get("hand")
                else:
                    say, hand = _do(store, things, ident, row, key)
            else:
                row["on"] = on
                did = row["did"].pop(key, None)
                if did:
                    say, hand = _undo(store, things, row, did)
                    if on:  # they changed their mind: the other one they tapped counts now, if it is open again
                        things = _Things(store, _read()["posts"], now)
                        more, then = _do(store, things, ident, row, on[-1])
                        say, hand = " ".join(t for t in (say, more) if t), then or hand
            _update(ident, on=row["on"], did=row["did"], next=row["next"])
        if hand and not _hand(hand):
            say = _handed_back(store, ident, key, hand)
        elif hand and key in row["did"]:
            row["did"][key].pop("hand", None)
            _update(ident, did=row["did"])
    except Exception as exc:  # noqa: BLE001 - said, whatever it was
        say = _sorry(exc)
    try:
        tidy(store, now)
    except Exception as exc:  # noqa: BLE001 - at the next tick
        log.warning("the marks couldn't be put: %s", exc)
    return say


def _sorry(exc: Exception) -> str:
    from .outbox import UNSURE, NotSent

    text = str(exc)
    if isinstance(exc, NotSent):
        return text if text == UNSURE else f"{text} {AGAIN}"
    if "too late" in text:
        return "It's too late for that now."
    if "errands are running already" in text:
        return f"{text.split()[0]} errands are running already, so I didn't start it. Once one has ended: {_lower(AGAIN)}"
    log.warning("a tap couldn't be carried out: %s: %s", type(exc).__name__, exc)
    return f"That didn't work, so nothing was done. {AGAIN}"


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]


def _do(store: Store, things: _Things, ident: str, row: dict, key: str) -> tuple[str, dict | None]:
    """Carries out a tap. Nothing happens for what is settled or overtaken already. Returns what to say, and what the chat
    is to do."""
    if row["kind"] == "suggestion":
        return _answer(store, things, row, key)
    from .schedule import Schedule

    schedule, now = Schedule(store), things.now
    rid = row["ids"][NUMBERS.index(key) if key in NUMBERS else 0]
    item = things.says_so(row, rid)
    if item is None:
        return "", None
    if key == LATER:
        if things.newest.get(rid) != ident:
            return "", None  # it was asked again since
        row["did"][key] = {"id": rid, "was": item["when"], "to": _later(schedule, item, now)}
    elif key == STOP:
        row["did"][key] = {"id": rid, "at": schedule.cancel(rid, now=now)["finished"]}
    else:
        row["did"][key] = {"id": rid, "at": schedule.finish(rid, now=now)["finished"]}
    return "", None


def _later(schedule, item: dict, now: datetime) -> str:
    """Tomorrow at its hour. It stays where it is when that is before then, unless that is in a moment."""
    from . import travel

    here = travel.local(now, schedule.owner_zone(now))
    when = schedule.local_when(item, now)
    tomorrow = datetime.combine(here.date() + timedelta(days=1), datetime.fromisoformat(item["when"]).time())
    if here + SOON < when <= tomorrow:
        return item["when"]
    return schedule.change(item["id"], tomorrow.isoformat(timespec="minutes"), now=now)["when"]


def _answer(store: Store, things: _Things, row: dict, key: str) -> tuple[str, dict | None]:
    from . import consent, loose_ends, offers, outbox, suggestions  # noqa: F401 - what a yes does is registered there
    from .errand_runner import next_step  # noqa: F401
    from .schedule import Schedule

    sid, now, schedule = row["ids"][0], things.now, Schedule(store)
    if not suggestions.is_open(things.suggestions.get(sid) or {}, now):
        return "", None
    mine = consent.tapped.set(True)
    try:
        result = suggestions.answer(store, sid, key == YES, now)
    finally:
        consent.tapped.reset(mine)
    item = next(i for i in suggestions._load(store) if i["id"] == sid)
    did = {"id": sid, "state": item["state"], "at": item["answered"]}
    also = str(result.get("also_say") or "")
    said, hand = str(result.get("done") or ""), None
    if said.startswith("Nothing"):  # it was overtaken: "Nothing was started: that parcel is delivered. Tell the owner..."
        suggestions._save(store, [{**i, "state": "closed"} if i["id"] == sid else i for i in suggestions._load(store)],
                          f"Suggestion overtaken: {item['text'][:60]}")
        return said.split(" Tell the owner")[0], None
    if event := result.get("create_event"):
        did["event"] = event
        hand = {"text": f"📅 {_event_words(event)}: putting it in your calendar.", "for":
                "The owner tapped yes on black-box's offer to add this event. " + result["instruction"] + "\n"
                + json.dumps({k: result[k] for k in ("create_event", "reminder_if_no_calendar")}, ensure_ascii=False)}
    elif result.get("write"):
        did["write"] = True
        outbox.wanted(now)
        hand = {"text": "✍️ I'll write that email and show it to you first.",
                "for": f"The owner tapped yes on this question of black-box's: {item['text']}\n{result['write']}"}
    elif result.get("errand"):
        did["errand"] = result["errand"]
    elif result.get("checking_for") and not result.get("note"):
        did["check"] = result["name"]
    elif item["action"] == loose_ends.MATCH:
        did["wait"] = item["data"]["id"]
    elif new := [r["id"] for r in schedule.reminders() if r["id"] not in things.reminders]:
        did["reminder"] = new[0]
    elif item["action"] == outbox.ACTION and item["state"] == "accepted":
        also = said  # a mark isn't enough for what has left: to whom it went
    elif item["action"] == "just_do_it":  # what a yes to that changes from now on has to be read
        also = f"{result.get('say') or ''} {also}".strip()
    row["did"][key] = {**did, **({"hand": hand} if hand else {})}
    return also, hand


def _event_words(event: dict) -> str:
    from .suggestions import when_text

    return f"{event.get('summary')}, {when_text(str(event.get('start')), None)}"


def _undo(store: Store, things: _Things, row: dict, did: dict) -> tuple[str, dict | None]:
    """The owner took a tap away that had done something. What was said or done about it since then stands."""
    now = things.now
    if row["kind"] == "suggestion":
        return _undo_answer(store, things, did)
    from .schedule import Schedule

    schedule, item = Schedule(store), things.reminders.get(did["id"])
    if item is None:
        return "", None
    if "to" in did:
        if not item.get("done") and item["when"] == did["to"] != did["was"]:
            try:
                item = schedule.change(item["id"], did["was"], now=now)
            except FilingError:
                return "", None  # that time has passed: tomorrow it is
            row["next"][item["id"]] = item["when"]
    elif item.get("done") and item.get("finished") == did["at"]:
        row["next"][item["id"]] = schedule.reopen(item["id"], now)["when"]
    return "", None


def _undo_answer(store: Store, things: _Things, did: dict) -> tuple[str, dict | None]:
    from . import checks, loose_ends, suggestions
    from .errand_runner import RESULT, chat, committed
    from .schedule import Schedule

    now, hand, state = things.now, None, "open"
    item = things.suggestions.get(did["id"]) or {}
    if item.get("state") != did["state"] or item.get("answered") != did["at"]:
        return "", None
    say = ""
    if did.get("reminder"):
        if not (things.reminders.get(did["reminder"]) or {"done": True}).get("done"):
            Schedule(store).cancel(did["reminder"], now=now)
    elif did.get("errand"):
        folder = next((f for f in reversed(chat.folders(store.root)) if chat.name_of(f) == did["errand"]), None)
        if folder is None or not chat.is_running(folder) or (folder / RESULT).exists():
            return f"{did['errand']}: that has finished already, so there is nothing left to stop.", None
        chat.stop(store, folder.name)
        state = "withdrawn"  # it can't be offered as if it had never begun, and it wasn't a no to such offers either
        if committed(folder):
            say = f"{did['errand']}: stopped, but the last button had been pressed, so it may have gone through."
    elif did.get("check"):
        checks.stop(store, did["check"], now)
    elif did.get("wait"):
        loose_ends.mark(store, did["wait"], "open", now)
    elif did.get("write"):
        state = "withdrawn"
    elif event := did.get("event"):
        hand = {"text": f"📅 {_event_words(event)}: taking it out of your calendar again.", "for":
                "The owner took back their yes to this event of black-box's. Find it in their primary calendar with the "
                "Google Calendar tool list_events on that day, and delete it with delete_event, only if its title and "
                "start are exactly these and it is a single event. No notices to anyone. If it isn't there, change "
                "nothing. Then say in one line what is so.\n" + json.dumps(event, ensure_ascii=False)}
    elif did["state"] == "accepted":
        return "That is done already, and taking the tap away doesn't undo it. Say what you want changed.", None
    items = suggestions._load(store, strict=True)
    for i in items:
        if i["id"] == did["id"]:
            i["state"] = state
            if state == "open":
                i.pop("answered", None)
    suggestions._save(store, items, f"Took back the answer: {str(item.get('text'))[:60]}")
    if did["state"] == "declined":
        say = _no_hint(store, item, now)
    return say, hand


def _no_hint(store: Store, item: dict, now: datetime) -> str:
    """A no that is taken back isn't a hint any more. Nor is what was learned from it (hints.py), if it was already."""
    from . import hints

    return "OK, I'll keep offering those." if hints.answered(store, item, True, now) else ""


# what only the chat can do

def _hand(hand: dict) -> bool:
    """Wakes the chat. The owner sees one line; what exactly to do goes with it through the chat's hook."""
    from .schedule import CHAT

    now = datetime.now()
    with _changing():
        rows = [r for r in _handed() if r["at"] >= (now - HANDED_FOR).isoformat() and r["text"] != hand["text"]]
        write_whole(config_dir() / HANDED, json.dumps([*rows, {**hand, "at": now.isoformat()}], ensure_ascii=False))
    try:
        return subprocess.run([_exe(), "notify", "--chat", CHAT, "--wake", hand["text"]], capture_output=True, text=True,
                              check=False, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _handed() -> list[dict]:
    try:
        rows = json.loads((config_dir() / HANDED).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("text", "for", "at"))
            ] if isinstance(rows, list) else []


def handed(prompt: str) -> str:
    """For the hook: what the chat is to do, when this message is black-box waking it for a tap. Given once."""
    with _changing():
        rows = _handed()
        mine = next((r for r in rows if r["text"] in prompt), None)
        if mine is None:
            return ""
        write_whole(config_dir() / HANDED, json.dumps([r for r in rows if r is not mine], ensure_ascii=False))
    return f"<do-this-now>\n{mine['for']}\n</do-this-now>"


def _handed_back(store: Store, ident: str, key: str, hand: dict) -> str:
    """The chat couldn't be woken: the yes isn't lost, it is open again."""
    from . import suggestions

    with store.locked():
        row = _read()["posts"].get(ident) or {"did": {}, "ids": [""]}
        did = row["did"].pop(key, None)
        _update(ident, did=row["did"])
        if did is None:  # it was being taken back: that stands, but the calendar doesn't know
            return "I couldn't reach the chat to take it out of your calendar. Ask me to, in words."
        items = suggestions._load(store, strict=True)
        for i in items:
            if i["id"] == did["id"] and i.get("state") == did["state"]:
                i["state"] = "open"
                i.pop("answered", None)
        suggestions._save(store, items, "Open again: the chat couldn't be reached")
    return f"I couldn't pass that on just now, so nothing was done. {AGAIN}"


def forget() -> None:
    """Part of `!forget`: what was handed to the chat has words in it. taps.json has none."""
    (config_dir() / HANDED).unlink(missing_ok=True)


# whether it is set up

def ready(root: Path) -> bool | None:
    """Whether wrong-number runs `black-box tapped` for taps in this folder's chat. None when its settings can't be read."""
    import os
    import tomllib

    base = Path(os.environ.get("APPDATA") or "") if sys.platform == "win32" else \
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        entries = tomllib.loads((base / "wrong-number" / "config.toml").read_text(encoding="utf-8")).get("resident") or []
    except (OSError, ValueError):
        return None
    return any(isinstance(e, dict) and Path(str(e.get("folder", ""))).expanduser().resolve() == root.resolve()
               and "tapped" in str(e.get("on_reaction") or "") for e in entries)
