"""Whether what the owner said really is about a reminder, before it is ticked off, cancelled or loses a part.

"I set up 2FA tonight" was once taken to be about an account it wasn't about, and the task was gone without a word. The
chat's Claude decides which reminder is meant, but this checks it against the messages the owner really sent (the hook
that shows the chat what was posted also notes those here). One fits when it names what the reminder is about, answers
the reminder just posted (by its number, when several went out together), says yes to a question of the chat's that is
about it, or picks it out of the ones a question of the chat's named. Otherwise the tool refuses and gives the question to
ask, once: the answer to that always counts, a bare yes too.

``said.json`` in the config folder holds the owner's last few messages, secrets taken out, for this and nothing else.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from . import posted
from .config import config_dir
from .redact import redact
from .store import FilingError

FILE = "said.json"
KEPT = 20  # messages
CHARS = 2000  # of one
DAY = timedelta(hours=24)
EVERY = {"both", "all", "everything", "each"}
# words that say nothing about which reminder is meant
COMMON = set("""a about account after again all already also am an and any are around as at back be been before both but
by can did do does doing done email for from get getting go going got had has have her here him his i if im in into is it
its ive just keep later list mail make me mine my new no not now of off ok okay on one or our out over own please put
ready reminder reminders said say set sort sorted still that the their them then there these they thing things this those
to today tomorrow tonight too up us was we went were what when which will with yes yesterday you your""".split())

ANSWERS = {"yep", "yeah", "yup", "sure", "correct", "exactly", "right", "indeed", "true", "course", "thanks", "thank",
           "fine", "great", "perfect", "picked", "collected", "called", "paid", "bought", "sent", "finished", "booked"}
ORDER = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}
NUMBERED = re.compile(r"^⏰ (\d+)\. ")  # a reminder that went out with others in one message
# written with a capital, but no name that tells whose or which
NOT_NAMES = set("""monday tuesday wednesday thursday friday saturday sunday january february march april june july august
september october november december google gmail apple icloud iphone android microsoft outlook amazon facebook instagram
whatsapp email authenticator""".split())


YES = {"yes", "yep", "yeah", "yup", "sure", "ok", "okay", "correct", "exactly", "right", "indeed", "please"}
# in a question of the chat's that is about closing or changing a reminder
ABOUT_REMINDERS = {"reminder", "reminders", "cancel", "tick", "mark", "close", "drop", "remove", "update", "change", "replace",
                   "done", "asking"}
JUST_BEFORE = timedelta(minutes=30)  # what they said this shortly before a bare yes is still what they are talking about


def words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold().replace("'", "").replace("’", "")))


def telling(text: str) -> set[str]:
    """The words of a text that can tell one reminder from another."""
    return {w for w in words(text) - COMMON if len(w) > 2 or w.isdigit()}


def core(text: str) -> set[str]:
    """The telling words of what a reminder asks for: its first sentence, without what is in brackets. "Make an app
    password (after the 2FA). Store it well." isn't the one that "the 2fa one" means."""
    bare = re.sub(r"\([^)]*\)", " ", text)
    return telling(re.split(r"(?<=[.!?])\s", bare.strip(), maxsplit=1)[0]) or telling(text)


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", redact(text).casefold()))


def names(about: str, text: str) -> bool:
    """Whether a text names what a reminder is about, however it is spaced ("harbour mail")."""
    return bool(telling(about) & words(text)) or (
        len(tight := re.sub(r"\W+", "", about.casefold())) > 3 and tight in re.sub(r"\W+", "", text.casefold()))


def proper(text: str) -> set[str]:
    """The names written in a text ("Pelican"): words with a capital that don't start a sentence."""
    found = re.findall(r"(?<=[^\s.!?:\-•])[ ,(\"]+([^\W\d_][\w]{3,})", text)
    return {w.casefold() for w in found if w[0].isupper() and not w.isupper()} - COMMON - NOT_NAMES


def named(item: dict, text: str) -> bool:
    """Whether a text names what a reminder is about: one of the names it was given, or one written in it."""
    given = [n for n in str(item.get("about") or "").split(",") if n.strip()]
    return any(names(n, text) for n in given) or bool(proper(item["text"]) & words(text))


def reminded(root, text: str) -> str:
    """The open reminders a message from the owner names, for the chat to see with it: news about one belongs in it."""
    try:
        items = json.loads((root / "reminders.json").read_text(encoding="utf-8"))
        about = [r for r in items if not r.get("done") and named(r, text)][:3]
        lines = [f"{r['id']}, {r['when'].replace('T', ' ')}: {r['text'][:400]}" for r in about]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""
    if not lines:
        return ""
    return "\n".join(["<open-reminders>\nThe owner's message names something these open reminders are about. If it is "
                      "news about one, put it in with change_reminder; if not, ignore them.", *lines, "</open-reminders>"])


def _read() -> dict:
    try:
        data = json.loads((config_dir() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    heard = data.get("heard")
    out = {"heard": [m for m in heard if isinstance(m, dict) and isinstance(m.get("at"), str)
                     and isinstance(m.get("text"), str)] if isinstance(heard, list) else []}
    for key in ("made", "asked"):
        out[key] = data[key] if isinstance(data.get(key), dict) else {}
    return out


def _save(data: dict) -> None:
    posted._write(config_dir() / FILE, json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def heard(text: str, now: datetime | None = None, after: str = "", came: datetime | None = None) -> None:
    """Notes a message from the owner, and what the chat had last said before it, which it may answer. came: when it came,
    if it waited behind the chat's turn: what was asked in between, it can't be the answer to."""
    if not text.strip():
        return
    now = now or datetime.now()
    data = _read()
    oldest = (now - posted.KEEP).isoformat()
    data["heard"] = [m for m in data["heard"] if m["at"] >= oldest][1 - KEPT:]
    # never before the message before it, whatever the line says: they are kept in order
    at = min(now.isoformat(), max([came.isoformat(), *(m["at"] for m in data["heard"][-1:])])) if came else now.isoformat()
    data["heard"].append({"at": at, "text": redact(text)[:CHARS],
                          **({"after": redact(after)[-CHARS:]} if after else {})})
    for key in ("made", "asked"):
        data[key] = {k: v for k, v in data[key].items() if str(v) >= oldest}
    _save(data)


def without(clean) -> None:
    """Goes over the messages kept here with `clean`: a one-time code the owner sent an errand isn't kept (codes.py)."""
    data = _read()
    heard = [{**m, "text": clean(m["text"])} for m in data["heard"]]
    if heard != data["heard"]:
        _save({**data, "heard": heard})


def made(rid: str, now: datetime | None = None) -> None:
    """A reminder was just set: "no, not that" or "at 11" right after it is about that one."""
    data = _read()
    data["made"][rid] = (now or datetime.now()).isoformat()
    _save(data)


def forget(start: datetime, since) -> None:
    data = _read()
    data["heard"] = [m for m in data["heard"] if not since(m["at"], start)]
    if (config_dir() / FILE).exists():
        _save({**data, "made": {}, "asked": {}})


def check(item: dict, items: list[dict], said: str, closing: bool = True, now: datetime | None = None) -> str:
    """The owner's words when they fit the reminder, ready to keep with it. Raises, saying to ask the owner, when they
    don't. closing: it is being ticked off, so being the one just set is no reason."""
    now = now or datetime.now()
    said = redact(said).strip()
    data = _read()
    messages = data["heard"]
    # The message the words are from, and always the newest too: the chat may quote the wrong one, or its own summary,
    # and the owner shouldn't have to say it again for that. Only what they really sent is ever looked at.
    tries = [(messages[-1]["text"], messages[-1])] if messages else [(said, {"at": now.isoformat()})]
    if messages and _plain(said):
        quoted = next((m for m in reversed(messages) if f" {_plain(said)} " in f" {_plain(m['text'])} "), None)
        if quoted is not None:
            tries.insert(0, (said, quoted))
    rid = item["id"]
    for text, message in tries:
        earlier = [m for m in messages if m["at"] < message["at"]]
        # one the chat has set since they said it can't be the one they meant
        there = [r for r in items if r["id"] == rid or str(data["made"].get(r["id"]) or "") <= message["at"]]
        if _plain(text) and _fits(item, there, text, message, earlier, data, closing):
            return text[:200]
    data["asked"][rid] = now.isoformat()
    _save(data)
    short = re.split(r"(?<=[.!?])\s", item["text"].strip(), maxsplit=1)[0]
    short = (short if len(short) <= 120 else short[:119].rsplit(" ", 1)[0] + "…").rstrip(".")
    question = f"{'Is this one done' if closing else 'Do you mean this one'}: \"{short}\"?"
    raise FilingError("nothing was changed yet. If they gave a new place, time or detail for it, put that in with "
                      "change_reminder: that needs no question, and no new reminder. Otherwise your whole reply is this "
                      f"question: {question} Then call this again with whatever they answer: a bare yes is enough.")


def _fits(item: dict, items: list[dict], said: str, message: dict, earlier: list[dict], data: dict,
          closing: bool) -> bool:
    rid, spoken, at = item["id"], words(said), message["at"]
    before = [m["at"] for m in earlier]
    asked = str(data["asked"].get(rid) or "")
    if asked and asked < at and not any(b > asked for b in before) and not (
            spoken & {"no", "nope"} and spoken & {"other"} and not telling(said) - ANSWERS - {"other"}):
        return True  # they were asked whether it is this one, and this, their next message, is the answer
    question = str(message.get("after") or "")
    if "?" in question and not telling(said) - ANSWERS and _mentions(item, question) and not (
            (spoken & {"one", "other"} or words(question) & {"or", "which"})
            and sum(_mentions(r, question) for r in items if not r.get("done")) > 1):
        return True  # a bare "yes" to a question of the chat's that names it, and doesn't have them pick from several
    if _agreed(item, items, said, question, earlier[-1] if earlier else None, at):
        return True
    if "?" in question and _picked(item, items, said, question):
        return True
    if (numbers := _numbers(said)) is not None and (its := _number(item, message)):
        return its in numbers
    set_at = str(data["made"].get(rid) or "")
    if not closing and set_at and not any(b > set_at for b in before):
        return True

    def apart(others: list[dict]) -> bool:
        rest = set().union(*(words(r["text"]) for r in others))
        cores = set().union(*(core(r["text"]) for r in others))
        return bool(spoken & EVERY) or bool(spoken & (telling(item["text"]) - rest)) or bool(
            spoken & (core(item["text"]) - cores))

    others = [r for r in items if r["id"] != rid]
    if named(item, said):
        # one this same message has just ticked off still counts, or it would take the next one with it
        same = [r for r in others if (not r.get("done") or str(r.get("finished") or "") >= at[:16]) and named(r, said)]
        return not same or apart(same)
    if any(not r.get("done") and named(r, said) for r in others):
        return False  # they named another one
    # what was posted between their message before this one and this one
    since = before[-1] if before else (datetime.fromisoformat(at) - DAY).isoformat()
    just = [p["text"] for p in posted._rows() if since < p["at"] <= at and p["text"].startswith("⏰")]
    if any(item["text"] in text for text in just):
        together = [r for r in others if any(r["text"] in text for text in just)]
        return not together or apart(together)
    return not item.get("about") and bool(spoken & telling(item["text"]))


def _agreed(item: dict, items: list[dict], said: str, question: str, last: dict | None, at: str) -> bool:
    """Whether a bare yes is about this reminder, going by what the chat asked, however loosely ("Shall I cancel the old
    one?"), and when that names none, by what the owner said just before it."""
    if not words(said) & YES or telling(said) - ANSWERS:
        return False
    asks = words(question)
    if question and not (("?" in question or "yes" in asks) and asks & ABOUT_REMINDERS):
        return False
    still = [r for r in items if not r.get("done")]

    def meant(text: str) -> list[str]:
        """The reminders a text is about: by a name, or by a word that only one of them has."""
        return [r["id"] for r in still if named(r, text) or words(text) & (
            core(r["text"]) - set().union(*(core(o["text"]) for o in still if o["id"] != r["id"]), set()))]

    there = meant(question)
    if there:
        return item["id"] in there and (len(there) == 1 or not asks & {"or", "which"})
    if last is None or datetime.fromisoformat(at) - datetime.fromisoformat(last["at"]) > JUST_BEFORE:
        return False
    return meant(last["text"]) == [item["id"]]


def _picked(item: dict, items: list[dict], said: str, question: str) -> bool:
    """Whether their answer picks this one out of the reminders the chat's question named ("Which one: Nadia, 2FA or the
    app password?" "the 2fa one")."""
    still = [r for r in items if not r.get("done")]
    asked = words(question)
    named_there, answers = [], words(said)
    for r in still:
        own = core(r["text"]) - set().union(*(core(o["text"]) for o in still if o["id"] != r["id"]), set())
        if own & asked:
            named_there.append((r["id"], own))
    return [rid for rid, own in named_there if own & answers] == [item["id"]]


def _numbers(said: str) -> set[int] | None:
    """The numbers in an answer that is nothing but numbers: "done 2", "1 and 3", "the second one". None otherwise."""
    spoken = words(said)
    found = {ORDER[w] for w in spoken if w in ORDER} | {int(w) for w in spoken if w.isdigit()}
    return found if found and not {w for w in telling(said) - ANSWERS if w not in ORDER and not w.isdigit()} else None


def _number(item: dict, message: dict) -> int:
    """The number a reminder had in the last message, in the day before theirs, that numbered them. 0: none."""
    since = (datetime.fromisoformat(message["at"]) - DAY).isoformat()
    for p in reversed([p["text"] for p in posted._rows() if since < p["at"] <= message["at"]]):
        lines = [(NUMBERED.match(line), line) for line in p.splitlines()]
        if any(m for m, _ in lines):
            return next((int(m[1]) for m, line in lines if m and item["text"].splitlines()[0] in line), 0)
    return 0


def _mentions(item: dict, question: str) -> bool:
    return named(item, question) or len(telling(item["text"]) & words(question)) > 1
