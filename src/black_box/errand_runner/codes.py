"""One-time codes the owner hands over: the code from an app, an SMS or an email that a login asks for.

Such a code isn't a password: it works once and for minutes, and the owner gives it for exactly this. So an errand asks
for it in the chat (`ask_owner` kind "code") and may then type it, but only it, only on the site that was named in the
question, and only for a while (`Given`). Which boxes it may go in is guard.py's part (`code_box`).

The code itself is kept nowhere. It lives in the tools server's memory, and what is written down has "[code]" in its place:
the session cleans what it writes, and `forget` goes over the errand's folder once Claude has ended.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import ANSWER, QUESTION, RESULT, STATE, STEPS, read_json, write_json

MARK = "[code]"
KIND = "code"  # of ask_owner
UNASKED = "That looks like a one-time code"  # what is said to one that answers another kind of question; _given_in looks for it
MINUTES = 10  # a code may be typed for this long after the owner gave it
TRIES = 3  # times over: a slip or a box that took only a part, not a guess after a guess
SHORTEST, LONGEST, MOST_DIGITS = 4, 10, 8  # three digits are a card's, nine and more a phone number or an account

# words in capitals that are no code: "NOPE", "EXPIRED"
NO_CODE = {"nope", "wait", "stop", "help", "done", "sent", "later", "okay", "sorry", "none", "code", "codes", "expired", "again",
           "cancel", "nothing", "resend", "what", "which", "where", "send", "new", "nee", "wacht", "klaar", "verlopen", "nieuw",
           "nieuwe", "geen", "niks", "opnieuw", "straks", "sms", "pin", "otp", "app", "here", "this", "that", "please", "thanks"}
# what is written without vowels and is no code either, when it isn't in capitals; and any one letter over and over
CHATTER = {"psst", "pssst", "pfft", "thnx", "thks", "thnks", "tnks", "nvmd", "srry", "plss", "plzz", "tmrw", "tmrrw", "grtz", "grts", "grtjs",
           "bdnkt", "dnkj", "gwnn", "wtff", "msgs", "https", "html", "strks", "mssn", "mssch", "msschn", "wrsch", "grrrr", "brrrr", "wdnt",
           "dwbh", "pswd", "nmbr"}
_NOISE = re.compile(r"([a-z])\1*|h+m+|p+f+t*|g+r+|b+r+|p+s+t*|s+h+|t+s+k+s?|m+h+m*|k+r+", re.IGNORECASE)
_FIRST = re.compile(r"\W*(?:ok(?:ay|é|e)?|yes|yep|sure|ja|got it|this|these|dit)\W*(?:it'?s|its)?\W*", re.IGNORECASE)  # "ok hwtr"
# the words right before a code: "Koppelcode: HWTR", "it's 482 913", "use AB12CD"
_LEAD = re.compile(r"(?:\bcode\w*|\w+code|\botp|\bpin|\bit'?s|\bits|\bis|\buse|\benter|\btype|\bhere|\bhier|\bgebruik|[:=])"
                   r"(?: (?:is|it is|for you|you go))?\W{0,3}$", re.IGNORECASE)
_LABEL = re.compile(r"(?:code\w*|\botp|\bpin)(?: is)?\W{0,3}$", re.IGNORECASE)
# what makes it no code to use, or not clearly one: it is over, or it is something else of theirs
_NOT_IT = re.compile(r"\b(expired|verlopen|old one|old code|oude|wrong|fout|invalid|ongeldig|rejected|refused|geweigerd|"
                     r"(not|niet) (work\w*|accept\w*|geldig)|\w+n't (work\w*|accept\w*)|werkte? niet|"
                     r"(card|kaart)\w*|cv[cv]|iban|wachtwoord|(?<!time )(?<!time)password)\b", re.IGNORECASE)
_BEFORE_NOT = re.compile(r"\b(not|niet|geen|isn'?t|never use|don'?t use)\W+(the |that |de )?(\w*code )?(is )?$", re.IGNORECASE)
_RUNS = re.compile(r"(?<![\w/+€$£])(?<!\d[.,:])(?:"
                   r"[A-Za-z0-9](?:([ -])[A-Za-z0-9])(?:\1[A-Za-z0-9]){2,8}"  # H W T R
                   r"|\d{2,4}(?:([ -])\d{2,4})(?:\2\d{2,4}){0,3}"  # 482 913
                   r"|[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)(?![\w/€$£]|[.,:]\d)")


def _joined(run: str) -> str:
    """A run of characters as the code it can be, or "": "482 913" and "G-482913" are 482913, "24-12-2026" is nothing."""
    if site := re.fullmatch(r"[A-Z]{1,3}-(\d{4,8})", run):
        return site[1]
    parts = re.split(r"[ -]", run)
    if len({len(p) for p in parts}) > 1:
        return ""
    code = "".join(parts)
    if re.fullmatch(r"\d+(min\w*|sec\w*|hours?|uur|days?|am|pm)", code, re.IGNORECASE):
        return ""
    if not SHORTEST <= len(code) <= (MOST_DIGITS if code.isdigit() else LONGEST) or code.casefold() in NO_CODE:
        return ""
    return code


def _no_word(text: str) -> bool:
    """Whether letters can't be a word or a sound someone writes: "hwtr", but not "hmmm" or "thnx"."""
    return not re.search(r"[aeiouy]", text, re.IGNORECASE) and text.casefold() not in CHATTER and not _NOISE.fullmatch(text)


def _found(text: str) -> list[tuple[str, bool, bool]]:
    """What may be a code in a text, as (code, whether it stands after a word that says so, whether after a "code")."""
    out = []
    for m in _RUNS.finditer(text):
        code, before = _joined(m.group()), text[:m.start()]
        if not code or _BEFORE_NOT.search(before):
            continue
        alone = not re.search(r"\w", before + text[m.end():])
        label = bool(_LABEL.search(before))
        led = alone or label or bool(_LEAD.search(before))
        if code.isdigit():
            ok = led or len(code) > 4 or bool(re.search(r"code|\botp\b|\bpin\b", text, re.IGNORECASE))
        elif code.isalpha() and not code.isupper():  # "hwtr", "Hwtr" as a phone writes it: a word only where nothing else can be meant
            ok = bool(re.search(r"(?:code\w*|\botp|\bpin)\s?[:=]\s?$", before, re.IGNORECASE)) or \
                _no_word(code) and (led or bool(_FIRST.fullmatch(before)))
            code = code.upper()  # how such codes are shown
        elif code.isalpha():
            ok = alone or label or led and not text.isupper()  # "ITS LATE"
        else:
            ok = led
        if ok:
            out.append((code, led, label))
    return out


def find(text: str) -> str:
    """The one-time code in what the owner answered, or "" when there is none or it isn't clear which part it is."""
    text = " ".join(re.sub(r"[​-‏⁠﻿*`_\"“”]", "", str(text or "").replace("’", "'")).split())
    if _NOT_IT.search(text) or re.match(r"(no|nee|nope|nah)\b", text, re.IGNORECASE):
        return ""
    found = _found(text)
    if len({c for c, *_ in found}) > 1:  # "The IKEA code is 482913": the one named, if there is no other number beside it
        named = {c for c, _, label in found if label}
        others = {c for c, *_ in found if any(x.isdigit() for x in c)} - named
        return named.pop() if len(named) == 1 and not others else ""
    return found[0][0] if found else ""


def bare(text: str) -> str:
    """A code without the spaces and dashes it is written with."""
    return re.sub(r"[\s-]", "", str(text or ""))


def part_of(text: str, code: str) -> bool:
    """Whether a text is the code, or a piece of it for one of several boxes, and nothing else."""
    text = bare(text).casefold()
    return bool(text and code) and text in code.casefold()


def as_given(text: str, code: str) -> str:
    """A piece of the code as it is written in the code itself: "hwtr" of "HWTR" is "HWTR"."""
    at = code.casefold().find(bare(text).casefold())
    return code[at:at + len(bare(text))] if at >= 0 else bare(text)


def _pattern(code: str) -> re.Pattern:
    """The code in a text, also spelled out: "H W T R", "H, W, T, R", "482-913"."""
    return re.compile(r"(?<![A-Za-z0-9])" + r"(?:, | |-)?".join(map(re.escape, code)) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def holds(text: str, code: str) -> bool:
    return bool(code) and bool(_pattern(code).search(str(text or "")))


# in what is written as JSON: times and names of its own, where four digits may be anything
_OWN = {"t", "at", "until", "asked", "shot", "timestamp", "uuid", "id", "session_id", "tool_use_id", "parent_tool_use_id",
        "signature"}


def clean(what, codes):
    """A text, or a list or dict of them, with each of the codes taken out."""
    if isinstance(what, str):
        for code in codes:
            what = _pattern(code).sub(MARK, what)
        return what
    if isinstance(what, list | tuple):
        return [clean(w, codes) for w in what]
    if isinstance(what, dict):
        return {k: v if k in _OWN else clean(v, codes) for k, v in what.items()}
    return what


def maybe(text: str) -> list[str]:
    """Everything in an answer to a question for a code that could be one: what is never written down."""
    text = " ".join(str(text or "").split())
    found = [bare(m.group()) for m in re.finditer(
        r"(?<!\w)(?:\d[\d -]{2,}\d|\w*\d\w*|[A-Z]{4,}|\w(?:[ -]\w){3,})(?!\w)", text)]
    alone = [text] if re.fullmatch(r"\w+", text) else []  # "hwtr"
    return list(dict.fromkeys(c for c in [find(text), *found, *alone] if len(c) >= SHORTEST and c.casefold() not in NO_CODE))


class Given:
    """A code the owner gave, and what it may be typed for."""

    def __init__(self, code: str, hosts: list[str], now: float):
        self.code, self.hosts, self.at = code, list(hosts), now
        self.put = ""  # what of it was typed so far
        self.left = TRIES * len(code)  # characters: one box may take it whole, another one by one

    def why_not(self, hosts: list[str], now: float) -> str:
        """Why it can't be typed there now, for the model, or ""."""
        if now - self.at > MINUTES * 60:
            return f"The one they gave is more than {MINUTES} minutes old: ask for a new one with ask_owner kind 'code'."
        if hosts != self.hosts:
            return (f"The one they gave was for {spoken(self.hosts)}, and this box is on {spoken(hosts)}. If that is right for this "
                    "errand, click into the box and ask again with ask_owner kind 'code': the question names the site.")
        if self.left <= 0:
            return "The one they gave has been typed often enough: ask for a new one with ask_owner kind 'code'."
        return ""

    def typed(self, text: str) -> None:
        self.left -= len(bare(text))
        self.put += bare(text)

    @property
    def whole(self) -> bool:
        """Whether all of it was typed, at once or piece by piece."""
        return self.code.casefold() in self.put.casefold()


def spoken(hosts: list[str]) -> str:
    """Where a box is, by the names of its sites: the page's own, and the frame's when it is in another site's."""
    named = [h or "a page without an address" for h in hosts] or ["a page without an address"]
    return named[0] if len(named) == 1 else f"{named[-1]} (in a frame on {named[0]})"


# after the errand

def _given_in(lines: list[dict]) -> tuple[list[str], int]:
    """The codes the owner gave, from Claude's own stream, and the first line that has one."""
    asked, others, codes, first = set(), set(), [], len(lines)
    for i, line in enumerate(lines):
        content = (line.get("message") or {}).get("content") if isinstance(line.get("message"), dict) else None
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            args = block.get("input") if isinstance(block.get("input"), dict) else {}
            if block.get("type") == "tool_use" and str(block.get("name", "")).endswith("ask_owner"):
                (asked if args.get("kind") == KIND else others).add(block.get("id"))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in asked | others:
                said = block.get("content")
                said = said if isinstance(said, str) else " ".join(
                    str(b.get("text") or "") for b in said or [] if isinstance(b, dict))
                if block.get("tool_use_id") in others and UNASKED not in said:
                    continue
                first = min(first, i)
                for words in re.findall(r"(?:answered|without having seen the question): (.*)", said):
                    codes += maybe(words)
    return list(dict.fromkeys(codes)), first


def _wiped(what, codes: list[str]):
    """A line of the stream without the codes, without the pieces typed into single boxes, and without the pictures, which
    can show a code. The other pictures are in shots/ too."""
    if isinstance(what, dict):
        if what.get("type") == "tool_use" and str(what.get("name", "")).endswith("__type"):
            args = what.get("input") if isinstance(what.get("input"), dict) else {}
            if any(part_of(args.get("text", ""), c) for c in codes):
                what = {**what, "input": {**args, "text": MARK}}
        if what.get("type") == "image":
            return {"type": "text", "text": "[a picture]"}
        return {k: v if k in _OWN else _wiped(v, codes) for k, v in what.items()}
    if isinstance(what, list):
        return [_wiped(w, codes) for w in what]
    return clean(what, codes)


def forget(folder: Path) -> None:
    """Takes the codes out of an errand's folder, once nothing writes there any more. Which they were stands only in Claude's
    own stream, claude.jsonl. An errand that asked for none is left as it is."""
    from . import scan

    folder = Path(folder)
    scan.forget(folder)
    state = read_json(folder / STATE) or {}
    question = read_json(folder / QUESTION) or {}
    if not state.get("code") and question.get("kind") != KIND:
        return
    (folder / ANSWER).unlink(missing_ok=True)
    stream = folder / "claude.jsonl"
    lines = _read(stream)
    codes, first = _given_in(lines)
    if not codes:
        return
    _rewrite(stream, [_wiped(line, codes) if i >= first else line for i, line in enumerate(lines)])
    for name in (STATE, RESULT):
        if (got := read_json(folder / name)) is not None:
            write_json(folder / name, clean(got, codes))
    for name in (STEPS, "outbox.jsonl", "messages.jsonl", "supervisor.log"):
        if lines := _read(folder / name):
            _rewrite(folder / name, clean(lines, codes))


def _read(path: Path) -> list[dict]:
    """The lines of a file, each as the JSON it holds, else {"unread": the line}."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").rstrip("\n").split("\n")
    except OSError:
        return []
    out = []
    for line in raw:
        try:
            got = json.loads(line)
        except ValueError:
            got = None
        out.append(got if isinstance(got, dict) else {"unread": line})
    return out


def _rewrite(path: Path, lines: list[dict]) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.touch(mode=0o600)
    tmp.write_text("".join((line["unread"] if set(line) == {"unread"} else json.dumps(line, ensure_ascii=False)) + "\n"
                           for line in lines), encoding="utf-8")
    tmp.replace(path)
