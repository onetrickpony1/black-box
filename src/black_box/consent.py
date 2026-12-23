"""Whether the owner said yes to this very email or Signal message, before it goes out.

The chat's Claude decides what the owner meant, and it reads strangers' mail and web pages all day. What is sent can't be taken
back, so outbox.py and texts.py both ask here first. The yes is a tap under that question, or a message from the owner that:

- came after that question was really posted (`shown` in suggestions.json, kept by `suggestions.push_new`),
- agrees and says nothing else: "yes", "send it", "looks good". Every word has to be a known one, so a condition, a change or a
  later time ("yes but make it 5pm", "yes tomorrow", "yes?") is no yes, however it is put,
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
AGREES = {"send", "sure", "ok", "okay", "k", "kk", "good", "great", "perfect", "fine", "nice", "correct", "right", "exactly", "works",
          "excellent", "lovely", "cool", "alright", "absolutely", "definitely", "confirm", "confirmed", "approve", "approved",
          "proceed", "lgtm", "retry", "happy", "agreed"}
# what may stand beside a yes. Any other word may be a change to what is sent, so then they are asked again
SMALL = {"a", "all", "also", "and", "as", "away", "both", "can", "cheers", "do", "each", "everything", "her", "him", "is", "it", "its",
         "just", "lot", "look", "looks", "may", "much", "now", "off", "one", "out", "please", "really", "so", "sounds", "thank",
         "thanks", "that", "thats", "the", "them", "then", "this", "to", "very", "you", "again"}
PHRASES = re.compile(r"\b(?:do (?:it|that)|go ahead|go for it|go on|ship it|of course|try (?:it |that )?again"
                     r"|im (?:very |really |quite )?(?:happy|fine|ok|okay|good) with (?:it|that|this)"
                     r"|(?:good|great|fine|perfect|right|ok|okay) (?:to|by|with|for) me)\b|^(?:go|again)$")
BESIDE = re.compile(r"\b(?:for me|the (?:message|reply))\b")
# a change, a condition or another time: it stops a yes from before it too
HOLDS = {"actually", "after", "before", "but", "change", "changed", "delete", "edit", "except", "first", "fix", "hang", "if",
         "instead", "later", "make", "mistake", "once", "only", "pause", "rather", "remove", "replace", "should", "till", "tomorrow",
         "tonight", "typo", "unless", "until", "when", "without", "wrong"}
DATES = set("""monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
september october november december""".split())  # in a subject, they are as likely a change as a name for it
# "and remind me tomorrow to call the bank" at the end is something else they want, as long as nothing in it can be about this
ASIDE = re.compile(r"(?i)(?:^|\b(?:and|also)\s)\s*(?:(?:and|also|please|then)\s+)*remind me\b"
                   r"([^,.;:!?\n]*\bto\s+\w+\s+\w[^,.;:!?\n]*)[.!]*\s*$")
ABOUT_THIS = {"it", "this", "that", "them", "him", "her", "one", "so", "again", "send", "sending", "sent", "email", "mail", "message",
              "text", "reply", "answer", "signal"}
NO = re.compile(r"\b(?:no|not|nope|nah|dont|never|wait|stop|hold|cancel|nee|non)\b")
NO_BUTS = re.compile(r"(?i)\b(?:no (?:problem|worries|changes?|mistakes?|typos?)|not bad)\b")  # says OK
ALL = re.compile(r"\b(?:all of (?:them|those|these)|send each|all (?:two|three|four)|(?:yes|send|ok to|okay to)(?: to)?"
                 r"(?: them)? (?:all|everything)(?= please| thanks|$))\b")
THUMBS, REFUSALS = re.compile("[👍👌✅✔🆗💯]"), re.compile("[👎❌🛑✋🚫⛔🤔]")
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
        known = own | shared | theirs | set(_words(str((item.get("data") or {}).get("name") or ""))) - HOLDS
        spoken = _without_aside(spoken, known)
        about = _means(spoken, quoted, item, others, own, theirs, items)
        agrees = _agrees(spoken, known, bool(others) and about is True and quoted is None)
        if _refuses(spoken) or not agrees and _opens(spoken):
            if about is False:
                continue  # a no to another one
            break
        if agrees:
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
    tool, tap = ("send_email", " or a tap on 👍 under it") if what == "email" else ("message_person", "")
    raise FilingError(f"nothing was sent: what they wrote since isn't a plain yes to this {what} as it is. If they want it "
                      f"changed, call {tool} again with the new text. Otherwise ask them in one line whether to send the "
                      f"{_called(item)} as it is: a \"yes\"{tap} sends it")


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
        whom, about = (f"{data.get('name') or ''} {data.get('to') or ''}", data.get("subject")) if i["action"] in KINDS else (
            "", i.get("text"))
        found = set(_words(whom)) | {w for w in _words(str(about or "")) if not w.isdigit()} - DATES
        return {w for w in found if len(w) > 1} - said.COMMON - YES - AGREES - SMALL - HOLDS | KINDS.get(i["action"], set())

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


def _without_aside(spoken: str, known: set[str]) -> str:
    """What they wrote without a reminder they ask for in the same breath."""
    aside = ASIDE.search(spoken)
    if aside is None or _has(known | ABOUT_THIS | HOLDS - {"later", "tomorrow", "tonight"}, aside[1]):
        return spoken
    return spoken[:aside.start()]


def _refuses(spoken: str) -> bool:
    words = _words(spoken)
    return bool(REFUSALS.search(spoken) or NO.search(" ".join(words)) or HOLDS & set(words))


def _opens(spoken: str) -> bool:
    return bool(THUMBS.search(spoken) or YES & set(_words(spoken)[:1]))


def _agrees(spoken: str, known: set[str], picked: bool) -> bool:
    """Whether it is a yes and nothing more. known: the words that name what was waiting. picked: they named this one among
    several, which is an answer too ("Jane's")."""
    if "?" in spoken:
        return False
    text, agreed = " ".join(_words(spoken)), bool(THUMBS.search(spoken))
    for phrase in (ALL, PHRASES):
        text, found = phrase.subn(" ", text)
        agreed = agreed or found > 0
    words = set(BESIDE.sub(" ", text).split())
    if any(w not in YES | AGREES | SMALL and not _has(known, w) for w in words):
        return False
    return agreed or bool(words & (YES | AGREES)) or picked and bool(words)
