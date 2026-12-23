"""Whether the owner said yes to this very email or Signal message, before it goes out.

The chat's Claude decides what the owner meant, and it reads strangers' mail and web pages all day. What is sent can't be taken
back, so outbox.py and texts.py both ask here first. The yes is a tap under that question, or a message from the owner that:

- came after that question was really posted (`shown` in suggestions.json, kept by `suggestions.push_new`),
- agrees: "yes", "send it", "looks good", and not "no", "wait" or something else altogether,
- can only mean that one. What counts is what was waiting when they wrote it. With several, it has to name the one meant (its
  person, address or subject), be a reply to its question, or say both or all.

When that isn't sure nothing is sent, and the error says what to ask.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from datetime import datetime, timedelta

from .store import FilingError, Store

tapped: ContextVar[bool] = ContextVar("tapped", default=False)  # the yes is a tap of the owner's (taps.py)

EMAIL, SIGNAL = "send_email", "signal_message"
KINDS = {EMAIL: {"email", "mail", "send"}, SIGNAL: {"signal", "send"}}  # what each can be called, when the others can't
YES = {"yes", "yep", "yeah", "yup", "yea", "yess", "ya", "y", "ja", "oui", "si", "iva"}
# these agree only when the message says nothing else: "looks good", not "good news from the bank"
AGREES = {"send", "sure", "ok", "okay", "k", "kk", "good", "great", "perfect", "fine", "nice", "correct", "right", "exactly", "works",
          "excellent", "lovely", "cool", "alright", "absolutely", "definitely", "confirm", "confirmed", "approve", "approved",
          "proceed", "lgtm", "retry"}
FILLER = {"ahead", "each", "everything", "just", "look", "looks", "sounds", "thank", "thanks", "try", "very", "really", "two", "three"}
PHRASES = re.compile(r"\b(?:do (?:it|that)|go ahead|go for it|try (?:it |that )?again)\b|^(?:go|again)$")
NOT_NOW = {"what", "which", "who", "whom", "when", "why", "how", "where", "later", "tomorrow", "tonight"}
NO = re.compile(r"\b(?:no|not|nope|nah|dont|never|wait|stop|hold|cancel|nee|non)\b")
NO_BUTS = re.compile(r"(?i)\b(?:no (?:problem|worries|changes?|mistakes?|typos?)|not bad)\b")  # says OK
ALL = re.compile(r"\b(?:all of (?:them|those|these)|send each|all (?:two|three|four)|(?:yes|send|ok to|okay to)(?: to)?"
                 r"(?: them)? (?:all|everything)(?= please| thanks|$))\b")
THUMBS, REFUSALS = re.compile("[👍👌✅✔🆗💯]"), re.compile("[👎❌🛑✋🚫⛔]")
QUOTE = re.compile(r"\[The user is replying to [^\n«]*(?:«([^»]*)»)?")  # wrong-number puts the message they reply to before theirs
CUT = re.compile(r" … \((?:at least )?\d+ characters left out\) … ")


def check(store: Store, item: dict) -> None:
    """Raises, saying what to do, unless the owner said yes to sending this one."""
    from . import said, suggestions

    if tapped.get():
        return
    what = "email" if item["action"] == EMAIL else "message"
    shown = _time(item.get("shown"))
    if shown is None:  # posted before this was kept
        raise FilingError(f"nothing was sent: when this {what} was posted isn't known, so what they wrote can't be matched to it. "
                          f"Call {'send_email' if what == 'email' else 'message_person'} again with the same text, and their "
                          "yes to the new question sends it")
    items = suggestions._load(store)
    unclear: list[dict] = []
    since = [(at, m["text"]) for m in said._read()["heard"] if (at := _time(m["at"])) and at > shown]
    for at, text in reversed(since):  # the newest first: a no after a yes stands
        others = [i for i in items if i["id"] != item["id"] and _rival(i, item, shown, at)]
        own, shared, theirs = _names(item, others)
        spoken, quoted = _split(text)
        about = _means(spoken, quoted, item, others, own, theirs, items)
        if _refuses(spoken):
            if about is False:
                continue  # a no to another one
            break
        if _agrees(spoken, own | shared | theirs, bool(others) and about is True):
            if about:
                return
            unclear = unclear or others
    if not since:
        raise FilingError(f"nothing was sent: the owner hasn't written since the {what} was posted here, and only their own yes "
                          "sends it. Wait for it")
    if unclear:
        there = [item, *unclear]
        tap = ", or tap 👍 under the email they mean" if any(i["action"] == EMAIL for i in there) else ""
        raise FilingError("nothing was sent: these were waiting together, and what they wrote isn't a clear yes to this one: "
                          + "; ".join(f"{i['id']} ({_called(i)})" for i in there) + ". If they named another, answer that one. "
                          f"Otherwise ask them in one line which: they can say who it is to{tap}")
    raise FilingError(f"nothing was sent: what they wrote since isn't a plain yes to this {what}. Ask them in one line whether to "
                      f"send the {_called(item)}: a \"yes\"{' or a tap on 👍 under it' if what == 'email' else ''} sends it")


def _time(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _called(item: dict) -> str:
    data = item.get("data") or {}
    if item["action"] == EMAIL:
        return f"email to {data.get('name') or data.get('to')}, {data.get('subject')!r}"
    if item["action"] == SIGNAL:
        return f"Signal message to {data.get('name')}"
    return str(item.get("text"))


# what was waiting

def _rival(other: dict, item: dict, shown: datetime, at: datetime) -> bool:
    """Whether what they wrote then could have been the answer to this other question: it was up and open at that moment. An
    email, a message or an errand's question always, any other offer only when it was posted after this one. Unsure: it could."""
    pushed = _time(other.get("shown")) or _time(other.get("pushed"))
    if pushed is None or pushed > at:
        return False
    if other["action"] not in (*KINDS, "errand") and pushed < shown.replace(second=0, microsecond=0):
        return False
    if other.get("state") == "open":
        return (_time(other.get("expires")) or datetime.max) > at
    if closed := _time(other.get("closed")):
        if other.get("state") == "withdrawn" and shown < closed:  # its new version is on the way: they still see the old one
            closed += timedelta(minutes=1)
        return closed >= at
    answered = _time(other.get("answered"))  # to the minute
    return answered is not None and answered + timedelta(minutes=1) > at


# what they meant

def _words(text: str) -> list[str]:
    from .texts import _words

    return _words(re.sub(r"['’]s\b", "", text).replace("'", "").replace("’", ""))


def _names(item: dict, others: list[dict]) -> tuple[set[str], set[str], set[str]]:
    """The words that name this one alone, this one and another, and only another."""
    from . import said

    def marks(i: dict) -> set[str]:
        data = i.get("data") or {}
        given = [data.get("name"), data.get("to"), data.get("subject")] if i["action"] in KINDS else [i.get("text")]
        found = {w for w in _words(" ".join(str(g or "") for g in given)) if len(w) > 1}
        return found - said.COMMON - YES - AGREES - FILLER - NOT_NOW - {"may"} | KINDS.get(i["action"], set())

    mine, theirs = marks(item), set().union(*map(marks, others))
    return mine - theirs, mine & theirs, theirs - mine


def _has(marks: set[str], spoken: str) -> bool:
    return any(w in marks or w[:-1] in marks and w.endswith("s") for w in _words(spoken))


def _split(text: str) -> tuple[str, str | None]:
    """Their own words, and the message they replied to (None: it wasn't a reply; "": it couldn't be shown)."""
    from .context import owners_words

    reply = QUOTE.search(text)
    if reply and reply[1] is None and text[reply.end():].startswith("«"):
        return "", ""  # a quote without its end: whose words are whose can't be told
    return NO_BUTS.sub("ok", owners_words(text)), (reply[1] or "") if reply else None


def _is_question(quoted: str, item: dict) -> bool:
    """Whether the message they replied to is this question, the whole of it: an older version of an email has other words."""
    def plain(text: str) -> list[str]:
        found = _words(text.replace("\\", ""))
        return found[:-2] if found[-2:] == ["yes", "no"] else found

    whole, parts = plain(str(item.get("text"))), [plain(p) for p in CUT.split(quoted)]
    if len(parts) == 1:
        return parts[0] == whole
    head, tail = parts[0][:-1], parts[-1][1:]  # a word may have been cut in two there
    return bool(head and tail) and whole[:len(head)] == head and whole[-len(tail):] == tail


def _means(spoken: str, quoted: str | None, item: dict, others: list[dict], own: set[str], theirs: set[str],
           items: list[dict]) -> bool | None:
    """Whether they mean this one. None: it can't be told."""
    text, kinds = " ".join(_words(spoken)), KINDS[EMAIL] | KINDS[SIGNAL]
    if others and (ALL.search(text) or len(others) == 1 and "both" in text.split()):
        return True if _has(own - kinds, spoken) == _has(theirs - kinds, spoken) else None
    if quoted and _is_question(quoted, item):
        return None if _has(theirs - kinds, spoken) else True
    if quoted and any(_is_question(quoted, i) for i in items if i["id"] != item["id"]):
        return False  # to another question, or to this one as it read before they had it changed
    if quoted is not None:
        own = own - kinds
    elif not others:
        return True
    mine = _has(own, spoken)
    return mine if mine != _has(theirs, spoken) else None


def _refuses(spoken: str) -> bool:
    return bool(REFUSALS.search(spoken) or NO.search(" ".join(_words(spoken))))


def _agrees(spoken: str, known: set[str], picked: bool) -> bool:
    """Whether it is a yes. known: the words that name what was waiting. picked: they named this one among several, which is an
    answer too ("Jane's")."""
    from . import said

    words = _words(spoken)
    if THUMBS.search(spoken) or words and words[0] in YES:
        return True
    if "?" in spoken:
        return False
    if YES & set(words):
        return True
    left = {w for w in words if (len(w) > 2 or w.isdigit()) and w not in said.COMMON | AGREES | FILLER and not _has(known, w)}
    return not left and not NOT_NOW & set(words) and (
        picked or bool(AGREES & set(words)) or bool(PHRASES.search(" ".join(words))))
