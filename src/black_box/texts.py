"""Messages to people over Signal, as the owner's assistant.

black-box is a linked device of the owner's own Signal account (signal-cli, an unofficial program). A linked device is
given every message of that account, so what this does with them is kept small and is all in this file:

- Every message starts with who is writing ("🤖 Sam's assistant: "). `_deliver` puts it there, whatever it was asked.
- A message goes out only after the owner's yes to its exact text, which is posted in the chat by this code. The yes is
  something they wrote after it that can only mean that one (consent.py). The people in
  `signal_without_asking` (config.toml, by their Signal id: the chat can't add anyone) are written to at once.
- It reads only what someone it has just written to answers, for a day, in a conversation of two. Everything else is
  dropped as it comes in: never written down, logged or given to Claude. When the owner writes to that person themselves,
  the conversation is theirs again and is no longer read.
- The people in `signal_remember` (config.toml as well) are the exception: what they and the owner write to each other, just
  the two of them, is kept for KEEP_FOR in ``signal-kept.json`` in the config folder, so "reply to Sam" works. It is given
  to Claude only when the owner asks about that person, and is in no search, journal or backup. A message that is
  deleted, or set to disappear, goes here too.
- It never answers anyone by itself.

Its keys are in ``signal/`` in the config folder, and who it is waiting to hear from in ``signal.json`` beside it.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from .config import Config, config_dir, load_config
from .posted import SAID_ALL
from .redact import redact
from .store import FilingError, Store, plural

ACTION = "signal_message"
STATE = "signal.json"
KEPT = "signal-kept.json"
KEEP_FOR = timedelta(days=7)
LISTEN = timedelta(hours=24)  # after a message, how long the answers of that person are passed on
DRAIN = timedelta(hours=6)  # with nobody to hear from: how often what has piled up is dropped
ASK_FOR = timedelta(hours=12)  # how long the question before a message stays open
ASKED_WITHIN = timedelta(minutes=30)  # a message is for something the owner said just now
A_DAY = 20  # messages at most to one person in 24 hours
LONGEST = 700
STALE = timedelta(days=2)
IGNORE = ("--ignore-attachments", "--ignore-stories", "--ignore-avatars", "--ignore-stickers")


class SignalError(FilingError):
    pass


# signal-cli

def folder() -> Path:
    return config_dir() / "signal"


def program() -> str:
    own = Path.home() / ".local" / "bin" / "signal-cli"
    return shutil.which("signal-cli") or (str(own) if own.exists() else "")


def account() -> str:
    """The linked account's number, or ""."""
    try:
        found = json.loads((folder() / "data" / "accounts.json").read_text(encoding="utf-8"))["accounts"]
        return next((str(a["number"]) for a in found if a.get("number")), "")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


NOT_SET_UP = "messages over Signal aren't set up on the owner's computer yet, which can only be done there"


def _run(args: list[str], stdin: str = "", timeout: float = 60) -> list[dict]:
    """Runs signal-cli for the linked account and returns its lines of JSON. What it prints is never in an error."""
    exe, number = program(), account()
    if not exe or not number:
        raise SignalError(NOT_SET_UP)
    try:
        done = subprocess.run([exe, "--config", str(folder()), "-a", number, "-o", "json", *args], input=stdin,
                              capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise SignalError("Signal didn't answer in time") from None
    except OSError as exc:
        raise SignalError(f"signal-cli couldn't be run ({type(exc).__name__})") from None
    out = []
    for line in done.stdout.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        out += row if isinstance(row, list) else [row] if isinstance(row, dict) else []
    if done.returncode and not out:
        raise SignalError(_why(done.stderr))
    return out


def _why(stderr: str) -> str:
    low = stderr.casefold()
    if "authorization failed" in low or "not registered" in low or "deregistered" in low:
        return "Signal no longer knows this computer as a linked device: link it again"
    if "untrusted" in low or "identity" in low:
        return "their safety number changed, so Signal wants you to check it on your phone first"
    if "unregistered" in low:
        return "they aren't on Signal any more"
    if any(w in low for w in ("network", "timeout", "unknownhost", "connect")):
        return "Signal couldn't be reached"
    return "Signal refused it; signal-cli may need an update"


# what is remembered

def _state() -> dict:
    try:
        found = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    for key, empty in (("talks", {}), ("sent", []), ("waiting", [])):
        if not isinstance(found.get(key), type(empty)):
            found[key] = empty
    return found


@contextmanager
def _alone() -> Iterator[None]:
    """One at a time: the minute tick and the chat both write these files."""
    path = config_dir() / "signal.lock"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path, "a+") as fh:
        if os.name != "nt":
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _save(state: dict | list, name: str = STATE) -> None:
    path = config_dir() / name
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    new = path.with_suffix(".new")
    new.touch(mode=0o600)
    new.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    new.replace(path)


def forget(start: datetime, since: Callable[[object, datetime], bool]) -> None:
    """`!forget`: who was written to in that stretch, and what they answered."""
    with _alone():
        state = _state()
        state["talks"] = {k: t for k, t in state["talks"].items() if not since(t.get("sent"), start)}
        state["sent"] = [s for s in state["sent"] if not since(s.get("at"), start)]
        state["waiting"] = [w for w in state["waiting"] if not since(w.get("at"), start)]
        if (config_dir() / STATE).exists():
            _save(state)
        if (config_dir() / KEPT).exists():
            _save([m for m in _kept() if not since(m.get("at"), start)], KEPT)


# what the people in signal_remember and the owner wrote to each other

def _kept() -> list[dict]:
    try:
        found = json.loads((config_dir() / KEPT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [m for m in found if isinstance(m, dict)] if isinstance(found, list) else []


def _tidy(kept: list[dict], who: list[str], now: datetime) -> list[dict]:
    """Without what is over its time, or of someone who isn't in signal_remember any more."""
    return [m for m in kept if m.get("who") in who and now - _time(m.get("at"), now) < KEEP_FOR
            and (not m.get("until") or now < _time(m["until"], now))]


def _keep(kept: list[dict], row: dict, who: list[str], now: datetime) -> None:
    """Keeps one message when it is between the owner and one of these people, and only them."""
    e = row.get("envelope") if isinstance(row.get("envelope"), dict) else {}
    sync = e.get("syncMessage") if isinstance(e.get("syncMessage"), dict) else {}
    mine = sync.get("sentMessage") if isinstance(sync.get("sentMessage"), dict) else None
    ids = [str((mine or e).get(k)) for k in (("destinationUuid", "destinationNumber", "destination") if mine else
                                             ("sourceUuid", "sourceNumber", "source"))]
    person = next((i for i in ids if i in who), "")
    said = mine or e.get("dataMessage")
    edit = (mine or e).get("editMessage")
    if isinstance(edit, dict):
        said = edit.get("dataMessage")
    if not person or not isinstance(said, dict) or said.get("groupInfo") or said.get("groupV2"):
        return
    by = "owner" if mine else "them"
    gone = (said.get("remoteDelete") or {}).get("timestamp") if isinstance(said.get("remoteDelete"), dict) else None
    old = gone or (edit.get("targetSentTimestamp") if isinstance(edit, dict) else None)
    if old:
        kept[:] = [m for m in kept if not (m.get("who") == person and m.get("by") == by and m.get("id") == old)]
    if gone or said.get("viewOnce") or said.get("reaction"):
        return
    stamp = said.get("timestamp") or e.get("timestamp") or 0
    try:
        at = datetime.fromtimestamp(int(stamp) / 1000)
        lasts = timedelta(seconds=int(said.get("expiresInSeconds") or 0))
    except (ValueError, OverflowError, OSError, TypeError):
        return
    text = " ".join(redact(str(said.get("message") or "")).split())[:2000]
    if said.get("attachments"):
        text = f"{text} (with a photo or file)".strip()
    if said.get("sticker"):
        text = text or "(a sticker)"
    if text:
        kept.append({"who": person, "by": by, "text": text, "id": stamp, "at": at.isoformat(timespec="seconds"),
                     "until": (at + lasts).isoformat(timespec="seconds") if lasts else ""})


def lately(name: str, now: datetime | None = None) -> dict:
    """What the owner and this person wrote to each other in the last days, for the chat when the owner asks."""
    now, cfg = now or datetime.now(), load_config()
    _asked(now)
    person, _ = who_is(name, contacts())
    if person["id"] not in cfg.signal_remember:
        raise SignalError(f"messages with {person['name']} aren't kept, so ask the owner what was said. Only they can have "
                          "that changed, by whoever looks after black-box")
    note = ""
    with _alone():
        state = _state()
        _fetch(state, cfg, now)
        if state["failed"]:
            note = f"the newest may be missing: {state['failed']}"
        found = [m for m in _tidy(_kept(), cfg.signal_remember, now) if m["who"] == person["id"]]
    names = {"owner": "the owner", "them": person["name"], "assistant": "you, as the assistant"}
    return {"with": person["name"], "messages": [{"at": m["at"][:16], "from": names.get(m["by"], m["by"]), "text": m["text"]}
                         for m in sorted(found, key=lambda m: m["at"])[-60:]],
            "kept": f"the last {KEEP_FOR.days} days at most, and nothing from before this was set up" if not found else
                    f"the last {KEEP_FOR.days} days", **({"problem": note} if note else {})}


# who

def _name(c: dict) -> str:
    profile = c.get("profile") if isinstance(c.get("profile"), dict) else {}
    pair = lambda d: " ".join(str(d.get(k) or "") for k in ("givenName", "familyName")).strip()
    nick = " ".join(str(c.get(k) or "") for k in ("nickName", "nickGivenName", "nickFamilyName")).strip()
    return _visible(nick or str(c.get("name") or "") or pair(c) or pair(profile))


def _id(c: dict) -> str:
    return str(c.get("uuid") or c.get("number") or "")


def contacts() -> list[dict]:
    """[{"id", "name", "number"}] of the owner's Signal contacts."""
    out = []
    for c in _run(["listContacts"]):
        if _id(c) and _name(c) and not c.get("isBlocked") and c.get("number") != account():
            out.append({"id": _id(c), "name": _name(c), "number": str(c.get("number") or "")})
    return out


def plain(text: str) -> str:
    """In small letters without accents, whichever way they were written: "Zoe" is Zoë, "Gorg" is Ġorġ."""
    bare = unicodedata.normalize("NFKD", text).casefold().translate({ord(a): b for a, b in zip("ħłøđı", "hlodi")})
    return "".join(c for c in bare if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", plain(text))


def find(name: str, people: list[dict] | None = None) -> dict:
    """The one contact that name is, or an error that says what to ask."""
    people = contacts() if people is None else people
    want = _words(name)
    if not want:
        raise SignalError("say who it is for")
    number = re.sub(r"[^\d+]", "", name)
    found = [p for p in people if p["id"] == name.strip() or len(number) > 6 and p["number"] == number] \
        or [p for p in people if _words(p["name"]) == want] \
        or [p for p in people if set(want) <= set(_words(p["name"]))]
    if not found and len(want) > 1 and want[0] in ("my", "the"):  # "my mum" is in there as Mum
        return find(" ".join(want[1:]), people)
    if not found:
        near = [p["name"] for p in people if any(w[:3] == h[:3] for w in want for h in _words(p["name"]))]
        near = list(dict.fromkeys([p["name"] for p in _nearly(name, people)] + near))
        raise SignalError(f"nobody called {name!r} in their Signal contacts"
                          + (f". Close: {', '.join(near[:5])}. Ask in one short question whether they mean that" if near
                             else ". Ask who they mean, or what the contact is called"))
    if len(found) > 1:
        raise SignalError("more than one fits, ask which: " + "; ".join(
            f"{p['name']} (…{p['number'][-3:]})" if p["number"] else p["name"] for p in found[:8]))
    return found[0]


def _nearly(name: str, people: list[dict]) -> list[dict]:
    """The contacts a name with a typo could be: each of its words is almost one of theirs."""
    want = _words(name)
    return [p for p in people if want and all(difflib.get_close_matches(w, _words(p["name"]), 1, 0.66) for w in want)]


def who_is(name: str, people: list[dict]) -> tuple[dict, bool]:
    """The contact meant, and whether that is certain: "Luek" is Luke when nobody else comes near."""
    try:
        return find(name, people), True
    except SignalError:
        near = _nearly(name, people)
        if len(near) != 1:
            raise
        return near[0], False


# sending

def label(cfg: Config) -> str:
    return f"🤖 {cfg.signal_name.strip()}'s assistant: " if cfg.signal_name.strip() else "🤖 An assistant, writing for the " \
        "owner of this number: "


def _visible(text: str) -> str:
    """The text on one line, without what doesn't show: characters that turn its direction round, hide or join."""
    return " ".join("".join(c for c in " ".join(text.split()) if unicodedata.category(c) not in ("Cc", "Cf")).split())


def _clean(text: str, cfg: Config) -> str:
    """The message as it goes out, on one line with nothing invisible in it, so the owner is shown exactly what is sent."""
    text = _visible(str(text or ""))
    if text.startswith(label(cfg).strip()):
        text = text[len(label(cfg).strip()):].strip()
    if not text:
        raise SignalError("say what the message is")
    if len(text) > LONGEST:
        raise SignalError(f"that is too long for a message: {LONGEST} characters at most")
    if redact(text) != text:
        raise SignalError("that looks like it has a password, code or key in it, and those are never sent")
    return label(cfg) + text


def message(store: Store, to: str, text: str, send: Callable[[str], bool], now: datetime | None = None) -> str:
    """Writes to someone for the owner: at once to those in signal_without_asking, else after a yes. Returns what to
    tell the chat."""
    from . import suggestions
    from .outbox import shown

    given, now, cfg = now, now or datetime.now(), load_config()
    _asked(now)
    full = _clean(text, cfg)
    try:
        people = contacts()
    except SignalError as exc:
        raise SignalError(f"nothing was sent: {exc}. Say so in a line, and give them the text to send "
                          "themselves") from None
    who, certain = who_is(to, people)
    if certain and who["id"] in cfg.signal_without_asking:  # a guess is always asked about: the question has the name
        _deliver(who["id"], who["name"], full, now)
        return f"Sent to {who['name']}: \"{full}\". Say so in a few words. What they answer is posted here by itself."
    suggestions.close_about(store, lambda i: i.get("action") == ACTION and (i.get("data") or {}).get("id") == who["id"], now)
    # what is posted is Markdown: escaped, so they read the text that is kept and sent, with every address in it
    item = suggestions.add(store, ACTION, shown(f"💬 To {who['name']}: \"{full}\" Send it? (yes / no)"),
                           {"id": who["id"], "name": who["name"], "text": full}, f"signal|{uuid.uuid4().hex}", now=now,
                           expires=now + ASK_FOR, source="chat", whole=True)
    if item is None or not suggestions.push_new(store, send, given, only=item["id"]):
        if item:
            suggestions.withdraw(store, item["id"])
        raise SignalError("the question couldn't be posted here, so nothing was sent")
    return (f"Not sent yet: the exact text to {who['name']} was just posted here with the question. "
            f"{SAID_ALL} A yes is answer_suggestion with id {item['id']}; if they want it changed, call this again with "
            "the new text.")


def _asked(now: datetime) -> None:
    from . import said

    if not any(now - ASKED_WITHIN <= _time(m.get("at"), now) for m in said._read()["heard"]):
        raise SignalError("the owner hasn't written here just now: only they can ask for this")


def _time(value: object, now: datetime) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return datetime.min


def _yes(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    from . import consent

    consent.check(store, item)
    data = item["data"]
    try:
        _deliver(data["id"], data["name"], data["text"], now)
    except SignalError as exc:
        again = "" if "may have gone" in str(exc) else (f" The question is still open: when they say to try again, call "
                                                        f"answer_suggestion with id {item['id']} and yes=true")
        raise SignalError(f"{exc}{again}") from None
    return {"done": f"Sent to {data['name']}. What they answer is posted here by itself."}


def register() -> None:
    from . import suggestions

    suggestions.register(ACTION, _yes)


register()


def _deliver(who: str, name: str, text: str, now: datetime) -> None:
    with _alone():
        _deliver_now(who, name, text, now)


def _deliver_now(who: str, name: str, text: str, now: datetime) -> None:
    if not text.startswith(label(load_config())):
        raise SignalError("nothing was sent: it didn't say who is writing")
    state = _state()
    state["sent"] = [s for s in state["sent"] if now - _time(s.get("at"), now) < timedelta(days=1)]
    if sum(s.get("to") == who for s in state["sent"]) >= A_DAY:
        raise SignalError(f"{name} has had {A_DAY} messages from you today already, so this one wasn't sent")
    try:
        done = _run(["send", "--message-from-stdin", who], stdin=text, timeout=90)
    except SignalError as exc:
        maybe = " It may have gone all the same: look in Signal before trying again." if "in time" in str(exc) else ""
        raise SignalError(f"It didn't go out: {exc}.{maybe}") from None
    bad = [str(r.get("type")) for row in done for r in row.get("results") or [] if r.get("type") not in ("SUCCESS", None)]
    if bad:
        raise SignalError(f"It didn't go out: {_why(bad[0].replace('_', ' '))}.")
    at = now.isoformat(timespec="seconds")
    state["sent"].append({"to": who, "at": at})
    state["talks"][who] = {"name": name, "sent": at}
    _save(state)
    remember = load_config().signal_remember
    if who in remember:
        _save([*_tidy(_kept(), remember, now), {"who": who, "by": "assistant", "text": text, "id": 0, "at": at,
                                                "until": ""}], KEPT)


# hearing back

def listen(store: Store, send: Callable[[str], bool], now: datetime | None = None) -> list[str]:
    """From the minute tick: passes on what people it has just written to answer, and drops the rest."""
    now = now or datetime.now()
    if not account() or not program():
        return []
    with _alone():
        return _listen(store, send, now)


def _listen(store: Store, send: Callable[[str], bool], now: datetime) -> list[str]:
    cfg = load_config()
    state = _state()
    kept = _kept()
    if (left := _tidy(kept, cfg.signal_remember, now)) != kept:
        _save(left, KEPT)
    state["talks"] = {k: t for k, t in state["talks"].items() if now - _time(t.get("sent"), now) < LISTEN}
    looked = _time(state.get("looked"), now)
    if state["talks"] or not looked <= now < looked + DRAIN:
        _fetch(state, cfg, now)
    told = []
    while state["waiting"]:
        if not send(state["waiting"][0]["text"]):
            break
        told.append(state["waiting"].pop(0)["from"])
        _save(state)
    return told


def _fetch(state: dict, cfg: Config, now: datetime) -> None:
    """Takes in what has come: answers to pass on, what is to be kept of the people in signal_remember, and no more."""
    state["looked"] = now.isoformat(timespec="seconds")
    try:
        rows = _run(["receive", "--timeout", "2", *IGNORE], timeout=120)
        state["heard"], state["failed"] = state["looked"], ""
    except SignalError as exc:
        rows, state["failed"] = [], str(exc)
    kept = _kept()
    for row in rows:
        state["waiting"] += _answer(state["talks"], row, now)
        if cfg.signal_remember:
            _keep(kept, row, cfg.signal_remember, now)
    _save(state)
    if kept or (config_dir() / KEPT).exists():
        _save(_tidy(kept, cfg.signal_remember, now), KEPT)


def _answer(talks: dict, row: dict, now: datetime) -> list[dict]:
    """What to pass on of one thing that came in: almost always nothing."""
    e = row.get("envelope") if isinstance(row.get("envelope"), dict) else {}
    ids = {str(e.get(k)) for k in ("sourceUuid", "sourceNumber", "source") if e.get(k)}
    mine = (e.get("syncMessage") or {}).get("sentMessage") if isinstance(e.get("syncMessage"), dict) else None
    if isinstance(mine, dict):  # the owner wrote to them on their phone: the conversation is theirs again
        for key in ("destinationUuid", "destinationNumber", "destination"):
            if not mine.get("groupInfo") and not mine.get("reaction"):
                talks.pop(str(mine.get(key)), None)
        return []
    who = next((i for i in ids if i in talks), "")
    said = e.get("dataMessage")
    if isinstance(e.get("editMessage"), dict):
        said = e["editMessage"].get("dataMessage")
    if not who or not isinstance(said, dict) or said.get("groupInfo") or said.get("groupV2"):
        return []
    try:
        if datetime.fromtimestamp(int(e.get("timestamp") or 0) / 1000) < _time(talks[who]["sent"], now) - timedelta(minutes=1):
            return []  # from before black-box wrote: not an answer to it
    except (ValueError, OverflowError, OSError):
        return []
    name, text = talks[who]["name"], " ".join(redact(str(said.get("message") or "")).split())
    parts = [f"\"{text[:1000]}\""] if text else []
    if isinstance(said.get("reaction"), dict):
        if said["reaction"].get("isRemove"):
            return []
        parts = [str(said["reaction"].get("emoji") or "")]
    if said.get("attachments"):
        parts.append("(with a photo or file: it's in Signal)")
    if said.get("sticker"):
        parts.append("(a sticker)")
    return [{"text": f"💬 {name}: {' '.join(parts)}", "from": f"an answer from {name}",
             "at": now.isoformat(timespec="seconds")}] if any(parts) else []


# linking and looking after it

def link(show: Callable[[str], None], name: str = "black-box", timeout: float = 600) -> str:
    """Links this computer to the owner's Signal: show is given the address for the QR code. Returns the number. What had
    piled up for the new device is dropped, unread."""
    if account():
        raise SignalError("Signal is linked already")
    exe = program()
    if not exe:
        raise SignalError("signal-cli isn't installed")
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    run = subprocess.Popen([exe, "--config", str(folder()), "link", "-n", name], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True)
    try:
        for line in run.stdout or ():
            if line.startswith(("sgnl://", "tsdevice:")):
                show(line.strip())
        run.wait(timeout=timeout)
    finally:
        if run.poll() is None:
            run.kill()
    if not account():
        raise SignalError("it wasn't scanned in time")
    for path in (folder(), *folder().rglob("*")):
        os.chmod(path, 0o700 if path.is_dir() else 0o600)
    _run(["receive", "--timeout", "10", *IGNORE], timeout=180)
    return account()


def status(cfg: Config) -> tuple[bool, str]:
    """For doctor."""
    if not program():
        return False, "No messages over Signal: signal-cli isn't installed"
    if not account():
        return False, "No messages over Signal: run black-box signal link"
    state = _state()
    if state.get("failed"):
        return False, f"Signal is linked, but: {state['failed']}"
    free, kept = len(cfg.signal_without_asking), len(cfg.signal_remember)
    return True, ("Messages to people over Signal, after your yes" + (f" ({free} without asking)" if free else "")
                  + (f"; messages with {plural(kept, 'person', 'people')} kept for {KEEP_FOR.days} days" if kept else ""))


def problem(now: datetime) -> str:
    """For the caretaker: Signal has gone quiet for STALE, or ""."""
    state = _state()
    heard = _time(state.get("heard"), now)
    if not account() or not state.get("failed") or now - heard < STALE:
        return ""
    return f"Messages over Signal don't work: {state['failed']}."
