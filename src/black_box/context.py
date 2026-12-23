"""What goes to the chat with the owner's message, besides what was posted: the notes about what it names, and at the
first message of a conversation (and of a day) their own rules, who they are and where they are.

The owner writes "how did it go with the internship": the answer was filed, but the chat went looking for it, or
answered without it. The hook in posted.py adds these to the message, so it is there before Claude reads it. It runs on
every message, so it only reads small files, says little, and says nothing rather than something that may not fit: a
note comes along for its title, another name it goes by, or a name written in it, never for ordinary words.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

from .said import COMMON, NOT_NAMES, telling
from .store import read_front_matter

KINDS = ("people", "projects", "things", "places")
NOTES = 3  # brought along with one message
CHARS = 900  # for all of them
LINE = 220
RULES = 1500
PROFILE = 900
MOST_WORDS = 400  # of a message: a longer one is a text they sent, not something they say
HOME = "The owner is at home"
BIGGEST = 200_000  # bytes of a note that is read at all
# written with a capital in notes, but too ordinary to be what a message is about
ORDINARY = set("""christmas easter birthday receipt photo invoice order bill gift peer meeting street road new north south
east west saint http https www eur usd gbp pdf""".split())

DAY = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")
CAPITALS = re.compile(r"[^\W\d_][\w&'’-]*(?: [^\W\d_][\w&'’-]*)*")
# "marco's dad" isn't about the owner's dad, whoever it is that has no note
FAMILY = set("""dad mum mom father mother brother sister grandpa grandma grandad nan nanna nannu uncle aunt cousin wife
husband partner boyfriend girlfriend friend boss""".split())
LINKS = re.compile(r"(?:\b(?:Photo|Receipt|File): )?(?:!?\[\[[^\]]*\]\]|\b(?:inbox|receipts|docs)/\S+(?: \S+)*?"
                   r"\.(?:md|jpe?g|png|heic|webp|pdf|ogg)\b\.?)")
BRIDGE = re.compile(r"\[The user (?:sent an? |is replying to )[^\n«]*(?:«[^»]*»)?\]?")
# the line wrong-number puts before a message that waited behind the chat's turn (one from before 24 Dec 2026 puts none)
CAME = re.compile(r"^\[The user sent a message at (\S+) and it waited until now\. It follows\.\](?:\n|$)", re.M)
CAPTION = re.compile(r"^Caption sent with it \([^\n]*?\): (\".*\")\s*$", re.M)


def _raw(text: str) -> list[str]:
    return re.findall(r"\w+(?:'s)?", text.casefold().replace("’", "'"))


def words(text: str) -> list[str]:
    """The words of a text, in order, without 's: "Marco's dad" and "marcos dad" are to match."""
    return re.findall(r"\w+", re.sub(r"['’]s\b", "", text.casefold()).replace("'", "").replace("’", ""))


def came(prompt: str) -> tuple[str, datetime | None]:
    """A message without the line that says when it came, and that time on this computer's clock. None: it didn't wait, or
    wrong-number doesn't say. Several that were put together count from the first."""
    times = []
    for at in CAME.findall(prompt):
        try:
            times.append(datetime.fromisoformat(at).astimezone().replace(tzinfo=None))
        except (ValueError, OverflowError, OSError):
            continue
    return CAME.sub("", prompt), min(times, default=None)


def owners_words(prompt: str) -> str:
    """A message without what wrong-number puts around it: where a file was saved, the message it replies to."""
    text = CAPTION.sub(lambda m: _string(m[1]), prompt)
    text = BRIDGE.sub(" ", text)
    text = re.sub(r"^\[Voice message[^\]\n]*\]|\(The recording is saved at [^\n]*\)$", " ", text, flags=re.M)
    return text.strip()


def _string(quoted: str) -> str:
    try:
        return str(json.loads(quoted))
    except ValueError:
        return quoted.strip('"')


def _spans(name: list[str], text: list[str]) -> list[tuple[int, int]]:
    """Where a name stands in a text, word for word ("marcos" counts as "marco")."""
    n = len(name)
    return [(i, i + n) for i in range(len(text) - n + 1)
            if all(t == w or t == w + "s" for w, t in zip(name, text[i:i + n], strict=True))]


class _Note:
    def __init__(self, title: str, where: str, body: str, aka: list[str], birthday: str = ""):
        self.title, self.where, self.birthday = title, where, birthday
        self.person = where.startswith("people/")
        self.names = [w for w in (words(n) for n in [title, *aka]) if set(w) - COMMON and len("".join(w)) > 2]
        self.lines: list[tuple[str, str]] = []  # (day, text), oldest first
        day = ""
        for raw in body.splitlines():
            if m := DAY.match(raw.strip()):
                day = m[1]
                continue
            line = " ".join(LINKS.sub("", raw).split()).strip(" ·-*")
            if len(line) > 2 and not line.startswith("#"):
                self.lines.append((day, line))

    def inner(self) -> set[tuple[str, ...]]:
        """The names written in it: "Nadia Vella" and "Nadia" in "Supervisor: Nadia Vella". The last word of one
        doesn't count by itself: too often it is an ordinary word ("Bolt Send")."""
        out: set[tuple[str, ...]] = set()
        for _, line in self.lines:
            for found in CAPITALS.finditer(line):
                starts = not found.start() or line[:found.start()].rstrip()[-1:] in (*".!?", "")
                run: list[str] = []
                for n, word in enumerate([*found[0].split(), ""]):
                    if word[:1].isupper() and not (word.isupper() and len(word) > 1):
                        run.append(word if n or not starts else "")  # a sentence starts with a capital anyway
                        continue
                    if run and not run[0]:
                        run = run[1:]
                    if len(run) > 1:
                        out.add(tuple(words(" ".join(run))))
                    if run:
                        out.add(tuple(words(run[0])))
                    run = []
        return {w for w in out if w and len(w[0]) > (3 if len(w) == 1 else 1)}

    def show(self, asked: set[str], room: int) -> str:
        """The lines that share the most with the message, and the newest, in the order they were written."""
        order = sorted(range(len(self.lines)), key=lambda i: (len(asked & telling(self.lines[i][1])), i), reverse=True)
        picked, used = [], 0
        # one line out of a numbered list says little
        order = [i for i in order if asked & telling(self.lines[i][1]) or not re.match(r"\d+\.", self.lines[i][1])]
        for i in order[:4]:
            text = self.lines[i][1]
            text = text if len(text) <= LINE else text[:LINE - 1].rsplit(" ", 1)[0] + "…"
            if used + len(text) > room and picked:
                break
            picked.append((i, text))
            used += len(text)
        out, day = [], ""
        for i, text in sorted(picked):
            out.append((f"{self.lines[i][0]}: " if self.lines[i][0] not in ("", day) else "") + text)
            day = self.lines[i][0]
        more = " (there is more in it)" if len(picked) < len(self.lines) else ""
        born = f" Birthday {self.birthday}." if self.birthday else ""
        return f"{self.title} [{self.where}]{more}:{born} " + " / ".join(out)


def _notes(root: Path) -> list[_Note]:
    out = []
    for kind in KINDS:
        for path in sorted((root / kind).glob("*.md")):
            try:
                if path.stat().st_size > BIGGEST:
                    continue
                fields, body = read_front_matter(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            aka = fields.get("aka") or []
            aka = aka.split(",") if isinstance(aka, str) else aka if isinstance(aka, list) else []
            out.append(_Note(str(fields.get("title") or path.stem.replace("-", " ")), f"{kind}/{path.name}", body,
                             [str(a) for a in aka], str(fields.get("birthday") or "")))
    for heading in ("People", "Projects"):  # me.md has a line for each: "- **Nadia:** your supervisor"
        for line in _section(_me(root), heading):
            if m := re.match(r"\*\*(.+?):?\*\*:?\s*(.+)", line):
                note = _Note(re.sub(r"\s*\(.*", "", m[1]), "me.md", m[2], [])
                note.person = heading == "People"
                if not any(n.names == note.names for n in out):
                    out.append(note)
    return out


def _too_wide(root: Path) -> set[str]:
    """Names in notes that say little: the owner's own, and the places they live and go to."""
    from .travel import PLACES

    text = _me(root)
    own = " ".join(_section(text, "Who you are")[:1])
    places = " ".join(re.findall(r"\*\*(.+?)\*\*", " ".join(_section(text, "Places"))))
    return COMMON | NOT_NAMES | ORDINARY | set(PLACES) | {"amsterdam"} | {
        w for w in words(own) if w.title() in own} | set(words(places))


def about(root: Path, prompt: str) -> str:
    """The notes a message from the owner names, or ""."""
    text = owners_words(prompt)
    said = words(text)
    if not said or len(said) > MOST_WORDS:
        return ""
    raw = _raw(text)
    others = {i + 1 for i, w in enumerate(raw) if w.endswith("'s") or w in ("his", "her", "their")
              or (len(w) > 4 and w.endswith("s"))} if len(raw) == len(said) else set()
    notes = _notes(root)
    # the longest name first: "Marco's dad" isn't about Dad
    found: list[_Note] = []
    taken: list[tuple[int, int]] = []
    for name, note in sorted(((n, note) for note in notes for n in note.names), key=lambda x: -len(x[0])):
        for at in _spans(name, said):
            if any(a <= at[0] and at[1] <= b and (a, b) != at for a, b in taken):
                continue
            taken.append(at)
            if note not in found and not (at[0] in others and name[0] in FAMILY):
                found.append(note)
    left = [w if not any(a <= i < b for a, b in taken) else "" for i, w in enumerate(said)]
    if any(left):
        # by first name ("luke" for "Luke Borg"), then by a name written in a note
        first = [n for n in notes if n not in found and n.person and any(
            len(name) > 1 and name[0] in left and name[0] not in COMMON for name in n.names)
            and not re.search("['’]s ", n.title)]
        found += first if len(first) < 3 else []
        wide = _too_wide(root)
        inner = [(n, {w for w in n.inner() if set(w) - wide and _spans(list(w), left)}) for n in notes if n not in found]
        for note, names in inner:
            if any(sum(w in names_ for _, names_ in inner) < 3 for w in names):
                found.append(note)
    if not found:
        return ""
    found = found[:NOTES]
    asked = telling(" ".join(said))
    lines = [note.show(asked, CHARS // len(found)) for note in found if note.lines or note.birthday]
    if not lines:
        return ""
    return "\n".join(["<from-the-notes>\nFiled earlier about what the owner's message names, for you to know, not to "
                      "repeat.", *lines, "</from-the-notes>"])


# the start of a conversation

def _me(root: Path) -> str:
    try:
        return read_front_matter((root / "me.md").read_text(encoding="utf-8", errors="replace"))[1]
    except OSError:
        return ""


def _section(text: str, heading: str) -> list[str]:
    """The points under a heading of me.md."""
    m = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return [line[2:].strip() for line in m[1].splitlines() if line.startswith("- ")] if m else []


def _first(text: str, most: int) -> str:
    """The first sentence or two of a point, as many as fit."""
    out = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if out and len(out) + len(sentence) > most:
            break
        out = f"{out} {sentence}".strip()
    return out if len(out) <= most else out[:most - 1].rsplit(" ", 1)[0] + "…"


def _within(lines: list[str], most: int) -> list[str]:
    out, used = [], 0
    for line in lines:
        used += len(line)
        if used > most:
            break
        out.append(line)
    return out


def rules(root: Path) -> list[str]:
    """The owner's own rules, the newest when there are too many."""
    try:
        text = (root / "rules.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = [re.sub(r"\s*\(\d{4}-\d{2}-\d{2}\)$", "", line) for line in text.splitlines() if line.startswith("- ")]
    return _within(lines[::-1], RULES)[::-1]


def profile(root: Path) -> list[str]:
    """Who they are: what they put right themselves first, then the start of me.md."""
    text = _me(root)
    points = _section(text, "Corrections")[::-1][:6]
    for heading in ("Who you are", "Work and study", "Places"):
        points += _section(text, heading)[:4]
    return _within([f"- {_first(p.replace('**', ''), 160)}" for p in points], PROFILE)


def whereabouts(root: Path, now: datetime) -> str:
    """"The owner is in Rome, not at home. They leave on Mon 4 May at 09:00 and are home from Mon 4 May 11:30." When they
    leave is on the clock where they are, when they are home on the clock there: named when the two differ. "" when they
    are at home with no trip coming up."""
    from . import travel, trips

    spans = trips.spans(root, now)
    here = next((s for s in spans if s["from"] <= now < trips._until(s)), None)
    if here:
        text = f"The owner is in {here['place']}, not at home"
        there, home = trips.clocks(here, now)
        if leaves := trips.there(here, "to"):
            text += f". They leave on {trips.day_text(leaves)} at {leaves:%H:%M}{there}" if leaves.time() != \
                datetime.min.time() else f" until {trips.day_text(leaves)}"
        if here["back"] and here["back"] != here["to"]:
            text += f" and are home from {trips.day_text(here['back'])} {here['back']:%H:%M}{home}"
        return text + "."
    place = travel.read(root)["place"]
    text = HOME if place == travel.HOME else f"The owner is in {place}"
    nxt = next((s for s in spans if s["from"] > now), None)
    if not nxt and text == HOME:
        return ""
    if nxt:
        text += f". Next trip: {nxt['place']}, there from {trips.day_text(trips.there(nxt, 'from'))}" + (
            f" to {trips.day_text(trips.there(nxt, 'to'))}" if nxt["to"] else "")
    return text + "."


def opening(root: Path) -> str:
    """For the first message of a conversation, and the first of a day in one that goes on."""
    parts = []
    if own := rules(root):
        parts.append("Their own rules, which come before anything else here:\n" + "\n".join(own))
    if me := profile(root):
        parts.append("Who they are, from me.md, where \"you\" is the owner:\n" + "\n".join(me))
    if not parts:
        return ""
    return "\n".join(["<about-the-owner>", *parts, "</about-the-owner>"])


# what has been settled since it was posted

ABOUT_MONEY = re.compile(r"(?i)💸|\b(?:pay|paid|unpaid|payment|due|bill|invoice|owe|subscription|collector|betal\w*|"
                         r"factuur|incasso|renews?)\b")


def _json(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    data = data.get("bills") if isinstance(data, dict) else data
    return [i for i in data if isinstance(i, dict)] if isinstance(data, list) else []


def _skips() -> list[dict]:
    from .calendar import _skips as skipped_events

    return skipped_events()


class Since:
    """What became of the things in the messages black-box posted: old news is no longer told as current."""

    def __init__(self, root: Path):
        self.reminders = [r for r in _json(root / "reminders.json") if r.get("finished") or not r.get("done")]
        self.bills = _json(root / "bills.json")
        self.skips = _skips()
        self.suggestions = [s for s in _json(root / "suggestions.json") if s.get("answered")]

    def mark(self, text: str, at: str) -> str:
        """The message, posted at that time, with a word after each line that is settled by now, and the id of each
        reminder in it that is still open."""
        lines = [line + (self._reminder(line, at) or self._bill(line, at) or self._event(line, at))
                 for line in text.splitlines()]
        out = "\n".join(lines)
        for s in self.suggestions:
            asked = " ".join(str(s.get("text") or "").split())[:120]
            if asked and asked in " ".join(text.split()) and str(s["answered"]) >= at[:16]:
                reply = {"accepted": "yes", "declined": "no"}.get(str(s.get("state")), "closed")
                out += f" (answered since: {reply})"
                break
        return out

    def _reminder(self, line: str, at: str) -> str:
        for r in self.reminders:
            was = r.get("was") if isinstance(r.get("was"), dict) else {}
            texts = [str(t).strip()[:100] for t in (r.get("text"), was.get("text")) if t]
            if not any(t and t in line for t in texts):
                continue
            if not r.get("done"):
                return f" [{r.get('id')}]" if r.get("asked") else ""
            if str(r["finished"]) >= at[:16]:
                return " (cancelled since)" if r.get("cancelled") else " (done since)"
        return ""

    def _event(self, line: str, at: str) -> str:
        text = " ".join(re.findall(r"\w+", line.casefold()))
        for r in self.skips:
            day = date.fromisoformat(r["day"])
            if str(r.get("at") or "") >= at and r["title"] in text and f"{day.day} {day:%b}".casefold() in text:
                return " (left out since: not theirs to go to)"
        return ""

    def _bill(self, line: str, at: str) -> str:
        if not ABOUT_MONEY.search(line):
            return ""
        text = " ".join(words(line))
        named = [b for b in self.bills if (company := " ".join(words(str(b.get("company") or ""))))
                 and re.search(rf"\b{re.escape(company)}\b", text)]
        amounts = set(re.findall(r"\d+\.\d\d\b", line))
        exact = [b for b in named if isinstance(b.get("amount"), int | float) and f"{b['amount']:.2f}" in amounts]
        about = exact or named
        if not about or any(b.get("state") == "open" or str(b.get("closed") or "") < at[:16] for b in about):
            return ""  # one of them is still to be paid, or was settled before this was even said
        what = {"paid": "paid", "ended": "ended", "not_mine": "not theirs", "ignored": "to be left alone"}.get(
            str(about[-1].get("state")), "")
        return what and f" ({what} since)"
