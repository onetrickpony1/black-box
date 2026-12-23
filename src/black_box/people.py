"""People: birthdays, what the owner has said about someone, and who they are seeing today.

Everything comes from the notes in ``people/`` (and the calendar the brief already reads). A person's birthday is
``birthday: MM-DD`` or ``birthday: YYYY-MM-DD`` in their note's front matter, other names they go by are
``aka: ["Lukey", "Luke B"]`` (or ``aka: Lukey, Luke B``), and each thing said about them is a line under a dated
heading, as file_note writes it. Nothing here reaches outside the data folder.

A thing someone would like to have is such a line with 🎁 in front ("🎁 she'd love a pasta machine"), in the owner's own
words; once it is given, that is written behind it, and what was given is a line with "🎁 Gave:". A wish comes back once, in
the brief about three weeks before the birthday, with the day it was noted.
"""

from __future__ import annotations

import calendar as months
import functools
import re
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .redact import redact
from .store import FilingError, Store, front_matter, parse_date, read_front_matter, slug

AHEAD = 7  # days before a birthday that the brief mentions it
WISH, GAVE = "🎁 ", "🎁 Gave: "
GIFT_AHEAD = (8, 21)  # days before a birthday that a wish comes back: time to find and order it
WISH_FOR = 370  # days: every wish has had its birthday by then
WISHES = 3  # said together
GIVEN = re.compile(r" \(given \d{1,2} \w{3} \d{4}\)$")
HEADING = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})\s*$")
# Calendar entries that are clearly a birthday: "Luke's birthday", "James' birthday", "Birthday: Luke",
# "Luke Borg's birthday" (Google's birthday calendar), "Happy birthday Luke"
CALENDAR_BIRTHDAY = (
    re.compile(r"^\s*(?P<name>.+?)['’]s?\s+(?:\d+\w*\s+)?birthday\s*[!.]?\s*$", re.I),
    re.compile(r"^\s*birthday\s*[:\-–]\s*(?P<name>.+?)\s*$", re.I),
    re.compile(r"^\s*happy\s+birthday,?\s+(?:to\s+)?(?P<name>.+?)\s*!*\s*$", re.I),
)


@dataclass
class Person:
    path: Path
    title: str
    aka: list[str] = field(default_factory=list)
    birthday: tuple[int | None, int, int] | None = None  # (year or None, month, day)
    lines: list[tuple[date, str]] = field(default_factory=list)  # oldest first
    text: str = ""

    @property
    def names(self) -> list[str]:
        return [n for n in [self.title, *self.aka] if len(n.strip()) >= 2]

    @property
    def last_mentioned(self) -> date | None:
        return self.lines[-1][0] if self.lines else None


def parse_birthday(value: object) -> tuple[int | None, int, int] | None:
    """MM-DD, --MM-DD or YYYY-MM-DD as (year or None, month, day), or None when it isn't a date."""
    text = str(value or "").strip().strip("\"'")
    m = re.fullmatch(r"(?:(\d{4})-|--)?(\d{1,2})-(\d{1,2})", text)
    if not m:
        return None
    year = int(m.group(1)) if m.group(1) else None
    month, day = int(m.group(2)), int(m.group(3))
    try:
        date(year or 2000, month, day)  # 2000 was a leap year, so 29 February passes without a year
    except ValueError:
        return None
    return year, month, day


def birthday_text(birthday: tuple[int | None, int, int]) -> str:
    """YYYY-MM-DD, or MM-DD when the year isn't known."""
    year, month, day = birthday
    return (f"{year:04d}-" if year else "") + f"{month:02d}-{day:02d}"


def on_year(birthday: tuple[int | None, int, int], year: int) -> date:
    """The birthday in a given year. 29 February falls on the 28th in a year without one."""
    _, month, day = birthday
    return date(year, month, min(day, months.monthrange(year, month)[1]))


def nearest(birthday: tuple[int | None, int, int], today: date) -> date:
    """This year's, last year's or next year's birthday: whichever is closest to today."""
    return min((on_year(birthday, today.year + d) for d in (-1, 0, 1)), key=lambda d: abs((d - today).days))


def next_on_or_after(birthday: tuple[int | None, int, int], today: date) -> date:
    this = on_year(birthday, today.year)
    return this if this >= today else on_year(birthday, today.year + 1)


def load(store: Store) -> list[Person]:
    """Every note in people/, read once."""
    out = []
    for path in sorted((store.root / "people").glob("*.md")):
        try:
            out.append(_read(path))
        except OSError:
            continue
    return out


def _read(path: Path) -> Person:
    text = path.read_text(encoding="utf-8", errors="replace")
    fields, body = read_front_matter(text)
    title = str(fields.get("title") or path.stem.replace("-", " ")).strip()
    aka = fields.get("aka") or []
    if isinstance(aka, str):
        aka = [a for a in (s.strip() for s in aka.split(",")) if a]
    aka = [str(a).strip() for a in aka if str(a).strip()] if isinstance(aka, list) else []
    lines: list[tuple[date, str]] = []
    day: date | None = None
    for line in body.splitlines():
        m = HEADING.match(line.strip())
        if m:
            try:
                day = date.fromisoformat(m.group(1))
            except ValueError:
                day = None
            continue
        line = line.strip()
        if day is None or not line or line.startswith(("#", "![[", "[[")):
            continue
        line = re.sub(r"^[-*]\s+", "", line)
        if line:
            lines.append((day, line))
    lines.sort(key=lambda dl: dl[0])  # stable: lines of one day keep their order
    return Person(path, title, aka, parse_birthday(fields.get("birthday")), lines, text)


def _pattern(name: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(name.strip()) + r"(?!\w)", re.I)


def find(store: Store, name: str, people: list[Person] | None = None) -> Person | None:
    """The person called `name`: by title, another name (aka) or file name, ignoring case; failing that, the one
    person whose names contain it as a whole word ("Luke" for "Luke Borg")."""
    people = load(store) if people is None else people
    whole = functools.partial(unicodedata.normalize, "NFC")  # an accent can also be a character of its own
    want = whole(name.strip()).casefold()
    if not want:
        return None
    for p in people:
        if want in {whole(n).casefold() for n in [p.title, *p.aka]} or slug(name) == p.path.stem:
            return p
    pattern = _pattern(whole(name))
    hits = [p for p in people if any(pattern.search(whole(n)) for n in p.names)]
    return hits[0] if len(hits) == 1 else None


def named_in(text: str, people: list[Person]) -> list[Person]:
    """The people whose title or another name appears in `text` as whole words, ignoring case."""
    return [p for p in people if any(_pattern(n).search(text) for n in p.names)]


# writing


def set_birthday(store: Store, schedule, person: str, when: str, now: datetime | None = None) -> dict:
    """Put a birthday in the person's note (made if there is none) and keep one yearly reminder for it: an older
    birthday reminder for the same person is replaced, so changing the date never leaves two."""
    now = now or datetime.now()
    name = redact(" ".join(person.split()))
    if not name:
        raise FilingError("say whose birthday it is")
    birthday = parse_birthday(when)
    if birthday is None:
        raise FilingError(f"a birthday is MM-DD or YYYY-MM-DD, not {when!r}")
    if birthday[0] and on_year(birthday, birthday[0]) > now.date():
        raise FilingError(f"{when} hasn't happened yet")
    value = birthday_text(birthday)
    with store.locked():
        found = find(store, name)
        if found is None:
            path = store.root / "people" / f"{slug(name)}.md"
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.exists():  # a file of that name that isn't a note we could read: never overwritten
                raise FilingError(f"{store.rel(path)} is there but couldn't be read")
            path.write_text(front_matter({"title": name, "kind": "people", "created": now.date().isoformat(),
                                          "birthday": value}) + f"# {name}\n", encoding="utf-8")
            title = name
        else:
            path, title = found.path, found.title
            fields, body = read_front_matter(path.read_text(encoding="utf-8"))
            fields["birthday"] = value
            path.write_text(front_matter(fields) + body, encoding="utf-8")
        rel = store.rel(path)
        schedule._save_reminders(_keep_reminder(schedule, rel, title, birthday, now),
                                 f"{title}'s birthday is {value}")  # one commit: the note and the reminder
    from . import travel

    first = next_on_or_after(birthday, travel.local(now, schedule.owner_zone(now)).date())
    return {"person": title, "path": rel, "birthday": value, "next": first.isoformat()}


def _keep_reminder(schedule, rel: str, title: str, birthday, now: datetime) -> list[dict]:
    """The reminders with this person's old birthday reminders cancelled and one new yearly one added."""
    items = schedule.reminders(include_done=True, strict=True)
    # one from before reminders had a person, or whose note was renamed since, is known by its text: this whole name only
    text = re.compile(rf"\W*{re.escape(title)}(?:['’]s?)? birthday(?: is)?(?: today)?\W*", re.IGNORECASE)
    for item in items:
        if item.get("done"):
            continue
        whose = str(item.get("person") or "")
        if whose and (schedule.store.root / whose).exists():
            ours = whose == rel
        else:
            ours = item.get("repeat") == "yearly" and bool(text.fullmatch(item["text"]))
        if ours:
            item["done"] = True
            item["cancelled"] = True
    from . import travel

    where = schedule.owner_zone(now)  # nine in the morning where the owner is, like any reminder they set
    here = travel.local(now, where)
    first = next_on_or_after(birthday, here.date())
    at = datetime.combine(first, datetime.min.time()).replace(hour=9)
    if at < here:  # today, after nine: the first reminder is next year's
        at = at.replace(year=at.year + 1, day=on_year(birthday, at.year + 1).day)
    items.append({"id": uuid.uuid4().hex[:6], "when": at.isoformat(timespec="minutes"),
                  "text": f"🎂 {title}'s birthday today", "repeat": "yearly", "day": birthday[2],
                  "created": now.isoformat(timespec="minutes"), "done": False, "person": rel,
                  "tz": travel.zone_key(where)})
    return items


# gifts


def _wish(text: str) -> str:
    """The wish in a note's line that isn't given yet, or ""."""
    return text.removeprefix(WISH) if text.startswith(WISH) and not text.startswith(GAVE) and not GIVEN.search(text) else ""


def gift(store: Store, person: str, what: str, given: bool = False, receipt: str = "", when: str = "", undo: bool = False,
         now: datetime | None = None) -> str:
    """Keeps something a person would like, in the owner's words, or with given, what the owner gave them, which also takes
    the wish it was off the list. undo takes a given mark off again. Returns what to say."""
    from . import travel
    from .mail import clean_line

    now = now or datetime.now()
    day = parse_date(when) if when else travel.local(now, travel.owner_zone(store.root, now)).date()
    name, what = redact(" ".join(person.split())), clean_line(redact(what), 200).rstrip(" .")
    if not name or not what:
        raise FilingError("say who it is for and what it is")
    with store.locked():
        people = load(store)
        found = find(store, name, people)
        if found is None and len(several := [p.title for p in people if any(_pattern(name).search(n) for n in p.names)]) > 1:
            raise FilingError(f"{name} can be {' or '.join(several)}: ask the owner which, in one short line")
        title = found.title if found else name
        if not given and not undo:
            if found and any(_wish(t).casefold() == what.casefold() for _, t in found.lines):
                return f"Noted already for {title}."
            store.file_note("people", title, WISH + what, when=day.isoformat())
            return f"Noted for {title}." + ("" if found and found.birthday else
                                            " [Their birthday isn't known, so this won't come up by itself before it]")
        lines = [t for _, t in found.lines] if found else []
        if undo:
            mine = _closest([t for t in lines if t.startswith(WISH) and (GIVEN.search(t) or t.startswith(GAVE))], what)
            if not mine:
                raise FilingError(f"nothing given to {title} fits {what!r}")
            gone = [t for t in mine if t.startswith(GAVE)]
            _rewrite(store, found.path, {t: None if t in gone else GIVEN.sub("", t) for t in mine})
            store.commit(f"Not given after all: {title}")
            return f"{title} hasn't had it, then."
        wishes = _closest([t for t in lines if _wish(t)], what)
        if len(wishes) > 1:
            raise FilingError("more than one wish fits: ask the owner which: " + "; ".join(_wish(t) for t in wishes))
        said = _receipt_words(store, receipt, what) if receipt.strip() else what
        if wishes:
            _rewrite(store, found.path, {wishes[0]: f"{wishes[0]} (given {day.day} {day:%b} {day.year})"})
        store.file_note("people", title, GAVE + said, when=day.isoformat())  # commits both
    return f"Noted: you gave {title} {said}."


def _closest(lines: list[str], what: str) -> list[str]:
    """The lines that share the most telling words with a few words; none when nothing is shared."""
    from .said import telling

    want = telling(what)
    have = [(len(want & telling(line)), line) for line in lines]
    most = max((n for n, _ in have), default=0)
    return list(dict.fromkeys(line for n, line in have if most and n == most))


def _receipt_words(store: Store, receipt: str, what: str) -> str:
    """"a blue teapot, EUR 34.00, Example Shop"."""
    from .mailreceipts import _sidecar

    row = next((r for r in store.ledger() if _sidecar(r.get("file", "")) == _sidecar(receipt.strip())), None)
    if row is None:
        raise FilingError(f"no receipt at {receipt!r}: leave it out, or give the path file_receipt returned")
    return f"{what}, {row['currency']} {float(row['total']):.2f}, {row['merchant']}"


def _rewrite(store: Store, path: Path, new: dict[str, str | None]) -> None:
    """Puts other words in the place of a note's lines, each once; None takes the line out."""
    out, left = [], dict(new)
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        text = re.sub(r"^[-*]\s+", "", line.strip())
        if text in left:
            if (to := left.pop(text)) is None:
                continue
            line = line.replace(text, to)
        out.append(line)
    path.write_text("".join(out), encoding="utf-8")


def _noted(day: date, today: date) -> str:
    return f"{day.day} {day:%b}" + (f" {day.year}" if (today - day).days > 300 else "")


def _wish_lines(store: Store, people: list[Person], today: date) -> tuple[list[str], dict[str, dict]]:
    """The wishes that come back today, and what to note once they went out. The morning they are due may have been missed
    (the computer was off), so any later one until GIFT_AHEAD does as well."""
    from . import mentions

    said, lines, now = mentions.read(store)["said"], [], {}
    for p in people:
        wishes = [(day, wish) for day, text in p.lines if (wish := _wish(text)) and 0 <= (today - day).days <= WISH_FOR]
        if not wishes:
            continue
        birthday = next_on_or_after(p.birthday, today) if p.birthday else _calendar_birthday(store, p, people, today)
        gap = (birthday - today).days if birthday else 0
        if not GIFT_AHEAD[0] <= gap <= GIFT_AHEAD[1]:
            continue
        keys = {f"gift:{p.path.stem}:{slug(wish)}": (day, wish) for day, wish in wishes}
        new = {k: v for k, v in keys.items() if k not in said}
        if not new:
            continue
        far = f"in {gap // 7} weeks" if gap % 7 == 0 else f"in {gap} days"
        shown = list(new.items())[-WISHES:]
        lines.append(f"🎂 {p.title}'s birthday is {far} ({birthday:%a} {birthday.day} {birthday:%b}). You noted: "
                     + "; ".join(f"{wish.rstrip('.')} ({_noted(day, today)})" for _, (day, wish) in shown) + ".")
        now |= {k: {"text": wish} for k, (_, wish) in new.items()}
    return lines, now


def _calendar_birthday(store: Store, p: Person, people: list[Person], today: date) -> date | None:
    """A birthday that only the calendar knows, from the copy black-box has of it already: nothing is read for this."""
    from .ahead import at_once
    from .config import load_config

    first, last = (today + timedelta(days=n) for n in GIFT_AHEAD)
    try:
        cfg = load_config()
        if cfg.calendar_ics or not cfg.calendar_connector:
            return None
        found = calendar_birthdays(at_once(cfg, first, last, root=store.root)["events"])
    except Exception:  # noqa: BLE001 - the brief goes out without it
        return None
    return next((day for day, name in found if find(store, name, people) is p), None)


# reading


def about(store: Store, name: str, today: date | None = None, recent: int = 8) -> dict:
    """What the person tool returns: the note, the birthday, when they were last mentioned and the newest lines."""
    today = today or date.today()
    p = find(store, name)
    if p is None:
        close = [q.title for q in load(store) if name.strip().casefold()[:3] in q.title.casefold()]
        raise FilingError(f"no note in people/ for {name!r}" + (f" (there is {', '.join(close[:5])})"
                                                                if close else ""))
    out: dict[str, object] = {"person": p.title, "path": store.rel(p.path)}
    if p.aka:
        out["aka"] = p.aka
    if p.birthday:
        nxt = next_on_or_after(p.birthday, today)
        out["birthday"] = birthday_text(p.birthday)
        out["next_birthday"] = nxt.isoformat()
        if p.birthday[0]:
            out["turns"] = nxt.year - p.birthday[0]
    if p.last_mentioned:
        out["last_mentioned"] = p.last_mentioned.isoformat()
    if wishes := [f"{w} (noted {_noted(d, today)})" for d, t in p.lines if (w := _wish(t))]:
        out["would_like"] = wishes
    if gave := [f"{t.removeprefix(GAVE)} ({d:%b %Y})" for d, t in p.lines if t.startswith(GAVE)]:
        out["gifts_given"] = gave
    from . import owed

    try:
        if not (money := owed.standing(store, p.title)).startswith("Nothing is open"):
            out["money"] = money
    except FilingError:  # its file is broken: the rest about them is still worth having
        pass
    out["recent"] = [{"date": d.isoformat(), "text": t} for d, t in p.lines[-recent:][::-1]]
    out["note"] = p.text[-8000:]
    return out


def calendar_birthdays(events: list[dict]) -> list[tuple[date, str]]:
    """(day, name) for each calendar entry that is clearly a birthday."""
    out = []
    for e in events:
        for pattern in CALENDAR_BIRTHDAY:
            m = pattern.match(str(e.get("title") or ""))
            if m and m.group("name").strip() and "birthday" not in m.group("name").casefold():
                try:
                    out.append((date.fromisoformat(e["start"][:10]), m.group("name").strip(" ,!")))
                except (KeyError, ValueError):
                    pass
                break
    return out


def is_birthday_event(event: dict) -> bool:
    return bool(calendar_birthdays([event]))


def _relative(day: date, today: date) -> str:
    """"today", "tomorrow", "on Saturday", "next Tuesday", "yesterday", "on Saturday" (past), "last week"."""
    gap = (day - today).days
    if gap == 0:
        return "today"
    if gap == 1:
        return "tomorrow"
    if gap == -1:
        return "yesterday"
    if 2 <= gap <= 6:
        return f"on {day:%A}"
    if gap == 7:
        return f"next {day:%A}"
    if 8 <= gap <= 13:
        return f"on {day:%a} {day.day} {day:%b}"
    if -6 <= gap <= -2:
        return f"on {day:%A}"
    if -13 <= gap <= -7:
        return "last week"
    return f"on {day.day} {day:%b}"


def brief_lines(store: Store, today: date, events: list[dict],
                sent: list[Callable[[], None]] | None = None) -> tuple[list[str], list[str]]:
    """For the morning brief: (lines for Today, lines for People). `events` are the calendar's events from today to
    AHEAD days on. A birthday on the calendar and in a note is said once. `sent` is given what to call once the brief has
    gone out: a wish and what someone owes count as said only then."""
    from . import mentions, owed

    people = load(store)
    known = people + owed.strangers(store, people)
    births: dict[tuple[str, date], str] = {}  # (who, day) -> name
    for p in people:
        if p.birthday:
            births[(str(p.path), next_on_or_after(p.birthday, today))] = p.title
    for day, name in calendar_birthdays(events):
        who = find(store, name, people) or (named_in(name, people)[:1] or [None])[0]
        births.setdefault((str(who.path) if who else name.casefold(), day), who.title if who else name)
    today_lines, people_lines = [], []
    said: set[str] = set()  # people whose birthday has a line of its own: not said again when seeing them
    for (who, day), name in sorted(births.items(), key=lambda kv: (kv[0][1], kv[1])):
        if day == today:
            today_lines.append(f"🎂 {name}'s birthday is today")
        elif (day - today).days == AHEAD:
            people_lines.append(f"🎂 {name}'s birthday is next {day:%A} ({day.day} {day:%b})")
        else:
            continue
        said.add(who)
    wishes, noted = _wish_lines(store, people, today)
    people_lines += wishes
    if noted and sent is not None:
        sent.append(lambda: mentions.note(store, noted, None, datetime.combine(today, datetime.min.time())))
    seen: list[str] = []
    money_said: dict[str, dict] = {}
    for e in events:
        if e.get("start", "")[:10] > today.isoformat() or _ended_before(e, today) or is_birthday_event(e):
            continue
        words = " ".join(str(e.get(k) or "") for k in ("title", "description"))
        for p in named_in(words, known):
            if p.title in seen:
                continue
            seen.append(p.title)
            # on a trip together they are seen every day: money is for the first
            money, note = owed.seen(store, p, known, today) if e.get("start", "")[:10] == today.isoformat() else ("", {})
            money_said |= note
            line = seeing(p, today, birthday=str(p.path) not in said, money=money)
            if line:
                people_lines.append(line)
    if money_said and sent is not None:
        sent.append(lambda: owed.told(store, money_said, today))
    return today_lines, people_lines


def _ended_before(event: dict, today: date) -> bool:
    """Whether an event from the calendar's list was over before today (an all-day event's end is the next day)."""
    end = str(event.get("end") or event.get("start") or "")[:10]
    if not end:
        return False
    if event.get("all_day") and end > str(event.get("start", ""))[:10]:
        return end <= today.isoformat()
    return end < today.isoformat()


def seeing(p: Person, today: date, birthday: bool = True, money: str = "") -> str:
    """"You're seeing Luke today: started a new job (3 Dec); birthday was last week." Only people the owner has
    said something about or given a birthday, or there is `money` with; "" for anyone else. Without `birthday` when the brief
    has said it. A wish isn't said here: it comes back before the birthday."""
    bits = [money] if money else []
    for day, text in [(d, t) for d, t in p.lines if not t.startswith(WISH)][-2:][::-1]:
        bits.append(f"{_tidy(text, p)} ({day.day} {day:%b})")
    if p.birthday and birthday:
        day = nearest(p.birthday, today)
        if abs((day - today).days) <= 13:
            bits.append(f"birthday {'is' if day >= today else 'was'} {_relative(day, today)}")
    if not bits:
        return ""
    return f"You're seeing {p.title} today: " + "; ".join(bits) + "."


def _tidy(text: str, p: Person) -> str:
    """A note line as part of a sentence: without the person's own name in front, without the full stop, short."""
    text = " ".join(text.split())
    for name in sorted(p.names, key=len, reverse=True):
        if text.casefold().startswith(name.casefold() + " "):
            text = text[len(name) + 1:]
            break
    text = text.rstrip(" .")
    return text if len(text) <= 90 else text[:89].rstrip() + "…"
