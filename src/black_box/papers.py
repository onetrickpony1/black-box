"""The right paper at the right moment: the ticket, the boarding pass or the booking as the newest thing in the chat when it
is needed, instead of a search through the mail at a door.

The moments, on the owner's clock:

- a flight: its booking right after the check-in message (travel.py), and its boarding pass three hours before it leaves,
  or the evening before when that would be in the night;
- a stay: at two in the afternoon of the day it begins, or on landing when that is later;
- a show, a train, anything with a ticket: two hours before, right after the owner's own reminder for it when there is one,
  or the evening before when it begins early;
- a table: no file, as nobody asks for one. Its reference is in the brief's line and in the reminder (`reference`).

A wrong ticket is worse than none. A file goes out only when it is the one that fits, and only once it shows itself to be
that: a whole PDF whose own text has the day and the booking, or a document the owner filed under that name and day. The
email is fetched then, read-only, and the file is deleted once sent. When it can't be fetched, or several fit, a line of
text says the reference and which email it is in, on time. When there is no file at all, nothing is sent.

What went out is kept in ``papers.json`` in the config folder.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from . import calendar, mail, mailreceipts, mentions, travel
from .config import config_dir, write_whole
from .said import telling
from .store import Store, read_front_matter

log = logging.getLogger(__name__)

STATE = "papers.json"
KEY = "papers:all"  # for "stop sending me tickets" (mentions.py)
EARLY = timedelta(minutes=10)  # fetching starts this long before the moment, so a bad connection can pass
AFTER_REMINDER = timedelta(minutes=5)  # how long it is tried when there is no time before it
AFTER_CHECK_IN = timedelta(minutes=30)
PASS_BEFORE = timedelta(hours=3)
SHOW_BEFORE = timedelta(hours=2)
REMINDED = timedelta(hours=6)  # a reminder this long before it is the one the ticket goes with
EVENING, WAKING = time(20), 7  # too early in the day: the evening before
STAY_AT, STAY_UNTIL = time(14), time(23)
ALL_DAY_AT = time(9)
SAME_FILE = timedelta(hours=24)  # one boarding pass for two flights is sent once
KEEP = timedelta(days=60)
EMAILS = 6  # fetched for one thing, the newest
PDFS = 8  # in one email
REFUSE = re.compile(rb"/(?:JavaScript|JS|Launch|EmbeddedFile|RichMedia)\b")  # a ticket has no use for these

STREAM = re.compile(rb"\bstream\r?\n.*?endstream", re.DOTALL)

PASS = re.compile(r"(?i)\bboarding[ -]?(?:pass|card)(?:es|s)?\b|\binstapkaart\w*|\bcarta d.imbarco\b|\bbordkarte\w*|"
                  r"\btarjeta de embarque\b|\bcarte d.embarquement\b")
TICKET = re.compile(r"(?i)(?:\b|_)(?:e-?)?(?:tickets?|toegangsbewij\w+|kaartjes?|bigliett[oi]|eintrittskart\w+|billets?|"
                    r"admit|admission|entrada|vouchers?)(?:\b|_)")
BOOKING = re.compile(r"(?i)\b(?:bookings?|booked|reservations?|reserved|confirmation|confirmed|itinerary|e-?tickets?|vouchers?|"
                     r"boeking\w*|reservering\w*|bevestiging\w*|prenotazion\w+|buchung\w*|check-?in)\b")
NOT_IT = re.compile(r"(?i)(?:\b|_)(?:invoices?|receipts?|factuur|fattura|rechnung|terms|conditions|voorwaarden|insurance|"
                    r"polic(?:y|ies)|menu|programme|brochure|statement|parking|floor ?plan)(?:\b|_)")
TABLE = re.compile(r"(?i)\b(?:table|restaurant|dinner|lunch|brunch|tafel|tavolo)\b")
OFF = re.compile(r"(?i)\b(?:cancel\w*|refund\w*|postponed|rescheduled|moved to|new date|called off|geannuleerd|annul\w*|"
                 r"verplaatst|uitgesteld)\b")
# What a booking says of its terms, which calls nothing off: "free cancellation until 4 February", "non-refundable"
_FREE = r"(?:for free|free of charge|without (?:charge|costs?|a fee)|any ?time|gratis|kosteloos)"
TERMS = re.compile(
    r"(?i)\b(?:(?:free|flexible|easy|gratis|kosteloze?|kosteloos)[ -](?:te )?(?:cancell?ations?|annuler(?:ing|en))\b"
    r"(?! (?:is |was )?(?:confirmed|complete|bevestigd))|"
    rf"(?:cancel|annuleren?)(?: (?:it|this|your (?:booking|stay|order|tickets?)))? {_FREE}|free to cancel|"
    r"(?:how|need|want|wish) to cancel|(?:can(?:not|.?t)?|may) (?:still )?be (?:cancell?ed|refunded)|"
    r"cancell?ation (?:polic(?:y|ies)|terms|conditions|insurance|cover|protection)|"
    r"annulerings(?:voorwaarden|beleid|verzekering)|(?:niet[ -])?annuleerbaar|"
    r"(?:non|not|fully|partly|partially)?[ -]?refundable|no refunds?|refund (?:polic(?:y|ies)|terms|conditions))\b")
PLAIN = set("ticket tickets concert show event booking reservation entry visit confirmed confirmation train flight hotel "
            "live tour".split())
MONTHS = ("jan|gen|ene", "feb|fév|fev", "mar|maa|mrt|mär", "apr|avr|abr", "may|mei|mag|mai", "jun|giu|juin", "jul|lug|juil",
          "aug|ago|aoû|aou", "sep|set", "oct|okt|ott", "nov", "dec|dic|diċ|dez|déc")


@dataclass
class Paper:
    """Something the owner needs a file for, and when."""
    kind: str  # booking, pass, stay or ticket
    key: str
    at: datetime  # the moment, on the computer's clock, like all of these
    until: datetime
    day: date  # what the file has to say
    names: list[str]  # the flight, or the title and the place
    ref: str
    head: str  # "🎫 Example Band tonight 20:30, Example Hall."
    file: str = "ticket"
    early: timedelta = EARLY
    patience: timedelta = timedelta(0)  # how long after the moment it is still tried
    quiet: bool = False  # the message before it said the reference: no text when there is no file
    short: str = ""  # the caption when the message before it said the rest
    sources: list[dict] = field(default_factory=list)  # the emails about it


@dataclass
class Found:
    name: str
    data: bytes = field(repr=False)
    text: str = field(repr=False, default="")


# what the mail says is coming

def _facts(root: Path, now: datetime, days: list[date]) -> list[tuple[dict, dict]]:
    """(email, fact) for each flight, stay and event that mentions one of these days, oldest email first."""
    wanted, out = [d.isoformat() for d in days], []
    for back in range(travel.FACTS_DAYS, -1, -1):
        path = mail.day_file(root, now.date() - timedelta(days=back))
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if '"facts"' not in text or not any(d in text for d in wanted):
            continue
        for line in text.splitlines():
            if not any(d in line for d in wanted):
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("facts"), list) and not _unsafe(r):
                out += [(r, f) for f in r["facts"] if isinstance(f, dict) and f.get("kind") in ("flight", "stay", "event")]
    return sorted(out, key=lambda rf: str(rf[0].get("time")))


def _still_so(root: Path, facts: list[tuple[dict, dict]], now: datetime) -> list[tuple[dict, dict]]:
    """Without the flights and stays that a later email moved to another day."""
    if not any(f["kind"] != "event" for _, f in facts):
        return facts
    flights, stays = travel.bookings(root, now)
    known = {travel._flight_key(f) for f in flights} | {(s["place"].casefold(), s["from"]) for s in stays}

    def there(fact: dict) -> bool:
        if fact["kind"] == "flight":
            return (f := travel._flight(fact)) is not None and travel._flight_key(f) in known
        return (s := travel._stay(fact)) is not None and (s["place"].casefold(), s["from"]) in known

    return [(r, f) for r, f in facts if f["kind"] == "event" or there(f)]


def _unsafe(r: dict) -> bool:
    return bool(r.get("forged")) or mailreceipts._junk(r.get("labels") or [])


def _title_words(text: str) -> set[str]:
    return telling(text) - PLAIN


def _events(facts: list[tuple[dict, dict]]) -> list[dict]:
    """The events, one for each however many emails told of it: the newest one's words, and all of them as sources. One that
    a later email about the same booking gives another time is only there at that time."""
    out: list[dict] = []
    for r, f in facts:
        start = str(f.get("start") or "")
        if f["kind"] != "event" or not _moment(start):
            continue
        ref = str(f.get("booking_ref") or "")
        new = {"title": str(f.get("title") or ""), "start": start, "where": str(f.get("where") or ""), "ref": ref}
        if ref:
            out = [e for e in out if e["ref"] != ref or e["start"] == start or e["sources"][-1]["id"] == r["id"]]
        same = next((e for e in out if e["start"] == start and (
            (ref and e["ref"] == ref) or _title_words(e["title"]) & _title_words(new["title"])
            or e["sources"][-1].get("from") == r.get("from"))), None)
        if same:
            same.update({k: v for k, v in new.items() if v})
            same["sources"].append(r)
        else:
            out.append({**new, "sources": [r]})
    return out


def _moment(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def references(store: Store, day: date, now: datetime) -> list[dict]:
    """The events of a day that an email gave a reference for, for the brief."""
    try:
        return [e for e in _events(_facts(store.root, now, [day])) if e["ref"] and e["start"][:10] == day.isoformat()]
    except Exception:  # noqa: BLE001 - the brief goes out without them
        log.exception("references couldn't be read from the mail")
        return []


def reference(known: list[dict], event: dict, line: str) -> str:
    """", reference 7731" for a calendar event's line in the brief, or ""."""
    for e in known:
        same = _title_words(e["title"]) & _title_words(str(event.get("title") or ""))
        at = e["start"] == str(event.get("start") or "")[:16]
        if (at if "T" in e["start"] else same) and (same or not event.get("all_day")) and e["ref"] not in line:
            return f", reference {e['ref']}"
    return ""


# the moments

def due(store: Store, now: datetime) -> list[Paper]:
    """What is needed now, or in the next minutes, with the emails about it."""
    owner = travel.owner_zone(store.root, now)
    today = travel.local(now, owner).date()
    facts = _still_so(store.root, _facts(store.root, now, [today + timedelta(days=n) for n in (-1, 0, 1, 2)]), now)
    out = [*_flights(facts, now, owner), *_stays(facts, now, owner, today), *_shows(store, facts, now, owner)]
    return [p for p in out if p.at - p.early <= now < p.until]


def _pc(wall: datetime, where) -> datetime:
    return travel.pc_time(travel.aware(wall, where))


def _by_evening(at: datetime, owner) -> datetime:
    """That moment, or the evening before when it is in the night or early."""
    here = travel.local(at, owner)
    return at if here.hour >= WAKING else _pc(datetime.combine(here.date() - timedelta(days=1), EVENING), owner)


def _flights(facts: list[tuple[dict, dict]], now: datetime, owner) -> list[Paper]:
    flights: dict[str, tuple[dict, list[dict]]] = {}
    for r, fact in facts:
        if fact["kind"] == "flight" and (f := travel._flight(fact)):
            key = travel._flight_key(f)
            flights[key] = (f, [*flights.get(key, (None, []))[1], r])
    checked_in, out = travel._read_state()["done"], []
    for key, (f, sources) in flights.items():
        departs = travel.pc_time(datetime.fromisoformat(f["departs_at"]))
        day, clock = date.fromisoformat(f["departs"][:10]), f["departs"][11:16]
        told = _moment(str((checked_in.get(key) or {}).get("checkin") or ""))
        if told:
            out.append(Paper("booking", f"{key} booking", told, min(told + AFTER_CHECK_IN, departs), day, [f["flight"]],
                             f["booking_ref"], f"✈️ Your booking for {f['flight']}.", "booking", timedelta(0), AFTER_CHECK_IN,
                             True, sources=sources))
        at = _by_evening(departs - PASS_BEFORE, owner)
        when = clock if travel.local(max(now, at), owner).date() == travel.local(departs, owner).date() else f"{day:%a} {clock}"
        out.append(Paper("pass", f"{key} pass", at, departs, day, [f["flight"]], f["booking_ref"],
                         f"✈️ {f['flight']} departs {when}.", "boarding-pass", sources=sources))
    return out


def _stays(facts: list[tuple[dict, dict]], now: datetime, owner, today: date) -> list[Paper]:
    stays: dict[tuple, tuple[dict, list[dict]]] = {}
    landings = []
    for r, fact in facts:
        if fact["kind"] == "stay" and (s := travel._stay(fact)):
            key = (s["place"].casefold(), s["from"][:10])
            stays[key] = (s, [*stays.get(key, (None, []))[1], r])
        elif fact["kind"] == "flight" and (f := travel._flight(fact)) and f["arrives_at"]:
            landings.append(travel.pc_time(datetime.fromisoformat(f["arrives_at"])))
    out = []
    for (place, first), (s, sources) in stays.items():
        day = date.fromisoformat(first)
        if day != today:
            continue
        at, until = (_pc(datetime.combine(day, t), owner) for t in (STAY_AT, STAY_UNTIL))
        at = max([at, *(t for t in landings if at <= t < until)])
        out.append(Paper("stay", f"{place} {first}", at, until, day, [s["place"]], s["booking_ref"],
                         f"🏨 {s['place']}, from today." + (f" Booking {s['booking_ref']}." if s["booking_ref"] else ""),
                         "booking", sources=sources))
    return out


def _shows(store: Store, facts: list[tuple[dict, dict]], now: datetime, owner) -> list[Paper]:
    from .brief import _place

    out, skips = [], calendar._skips()
    for e in _events(facts):
        if TABLE.search(e["title"]) or calendar.skipped(e["title"], e["start"], skips):
            continue
        start = datetime.fromisoformat(e["start"])
        day, timed = start.date(), "T" in e["start"]
        early, patience, short = EARLY, timedelta(0), ""
        if timed:
            begins = _pc(start, owner)
            at, until = _by_evening(begins - SHOW_BEFORE, owner), begins
            if reminded := _reminded(store, e, begins):
                at, early, patience, short = reminded, timedelta(0), AFTER_REMINDER, "🎫 Your ticket."
        else:
            at, until = _pc(datetime.combine(day, ALL_DAY_AT), owner), _pc(datetime.combine(day, STAY_UNTIL), owner)
        gap = (day - travel.local(max(now, at), owner).date()).days
        word = "tomorrow" if gap == 1 else "tonight" if timed and start.hour >= 17 else "today"
        where = _place(e["where"])
        out.append(Paper("ticket", f"{e['title'].casefold()} {e['start']}", at, until, day, [e["title"], e["where"]], e["ref"],
                         f"🎫 {e['title']} {word}{f' {start:%H:%M}' if timed else ''}" + (
                             f", {where}" if where and where.casefold() not in e["title"].casefold() else "") + ".",
                         early=early, patience=patience, short=short, sources=e["sources"]))
    return out


def _reminded(store: Store, e: dict, begins: datetime) -> datetime | None:
    """When the owner's own reminder for it goes off: the ticket goes with that one."""
    from .schedule import Schedule, moment_of

    for r in Schedule(store).reminders(include_done=True):
        at = travel.pc_time(moment_of(r))
        if begins - REMINDED <= at < begins and not r.get("cancelled") and e["start"][11:16] in r["text"] \
                and _title_words(e["title"]) & telling(r["text"]):
            return at
    return None


# whether a file is what it should be

def dated(day: date, text: str) -> bool:
    """Whether a text has this day in it: 2027-02-06, 06/02/2027, "Sat 6 February", "Feb 6th", 06FEB. With another year
    beside it, it is another day."""
    d, m, y = day.day, day.month, day.year
    if day.isoformat() in text or re.search(rf"(?<!\d)0?{d}[/.\-]0?{m}[/.\-](?:{y}|{y % 100:02d})(?!\d)", text):
        return True
    year = r"(?:[\s,./\-]{0,3}(\d{4})(?!\d))?"
    for pattern in (rf"(?<![\d:.])0?{d}(?:st|nd|rd|th|\.)?[\s\-/.]{{0,3}}(?:of |de |di )?(?:{MONTHS[m - 1]})[^\W\d]*\.?{year}",
                    rf"(?<![^\W\d_])(?:{MONTHS[m - 1]})[^\W\d]*\.?\s{{0,3}}0?{d}(?:st|nd|rd|th)?(?![\d:]){year}"):
        if any(found[1] in (None, str(y)) for found in re.finditer(pattern, text, re.I)):
            return True
    return False


def _has(name: str, text: str) -> bool:
    """A reference or a flight number, as a word of its own: "KM100", "KM 100", "KM0100"."""
    parts = re.findall(r"[^\W\d_]+|\d+", name)
    if len("".join(parts)) < 3:
        return False
    pattern = r"[\s\-]?".join(rf"0*{p.lstrip('0') or '0'}" if p.isdigit() and n else re.escape(p) for n, p in enumerate(parts))
    return bool(re.search(rf"(?<![^\W_]){pattern}(?![^\W_])", text, re.I))


def _named(p: Paper, text: str) -> bool:
    if p.ref and _has(p.ref, text):
        return True
    if p.kind in ("booking", "pass"):
        return _has(p.names[0], text)
    title = _title_words(p.names[0])
    want = title - telling(" ".join(p.names[1:])) or title  # another show at the same place isn't this one
    return bool(want) and len(want & telling(text)) * 3 >= len(want) * 2


def fits(p: Paper, name: str, text: str) -> bool:
    """Whether a PDF's own name and text say it is this one: the right sort of paper, for this booking, on this day."""
    both = f"{name}\n{text}"
    if not _named(p, text) or NOT_IT.search(name) or NOT_IT.search(text[:200]) and not TICKET.search(both):
        return False
    if p.kind == "pass":
        return bool(PASS.search(both)) and _has(p.names[0], text) and dated(p.day, text)
    if p.kind == "ticket":
        return bool(TICKET.search(both)) and dated(p.day, text)
    return bool(BOOKING.search(both)) and dated(p.day, text) and not PASS.search(name)


def _whole(data: bytes) -> bool:
    """A PDF from its first line to its last, with nothing in it that runs."""
    outside = STREAM.sub(b"", data)  # packed pictures can hold any three letters by chance
    return b"%PDF-" in data[:1024] and b"%%EOF" in data[-2048:] and not REFUSE.search(outside) \
        and len(data) <= mailreceipts.PDF_BYTES


def _attached(raw: bytes) -> list[Found]:
    out = []
    for part in mail._parse(raw).walk():
        name = str(part.get_filename() or "")
        if part.get_content_type() == "application/pdf" or name.lower().endswith(".pdf"):
            data = part.get_payload(decode=True)
            out.append(Found(mail.clean_line(name, 80), data if isinstance(data, bytes) else b""))
    return out


KINDS = {b"%PDF-": ".pdf", b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png"}


def _filed(store: Store, p: Paper) -> list[Found]:
    """Documents the owner filed themselves for this: they named them and gave the day."""
    out = []
    for note in (store.root / "docs").rglob("*.md"):
        try:
            fields, body = read_front_matter(note.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        words = f"{fields.get('title') or ''}\n" + re.sub(r"!?\[\[.*?\]\]", "", body)
        day = dated(p.day, words) or p.day.isoformat() in (str(fields.get("due"))[:10], str(fields.get("expires"))[:10])
        right = bool(PASS.search(words)) is (p.kind == "pass") and not NOT_IT.search(words)
        if not (day and right and _named(p, words)) or fields.get("kind") == "doc/bills":
            continue
        for file in store._attachments(note):
            data = file.read_bytes() if file.stat().st_size <= mailreceipts.PDF_BYTES else b""
            if any(data.startswith(start) for start in KINDS) and (not data.startswith(b"%PDF-") or _whole(data)):
                out.append(Found(file.name, data))
    return out


# finding it

def _about(store: Store, p: Paper, now: datetime) -> list[dict] | None:
    """The emails that may have the file: those that told of it, and later ones that name the booking or the flight. None when
    a later one says that it is off or on another day."""
    first = min(str(r["time"]) for r in p.sources)
    ids = {r["id"] for r in p.sources}
    senders = {str(r.get("from")).rpartition("@")[2] for r in p.sources}
    out = list(p.sources)
    for r in mail.records_between(store.root, date.fromisoformat(first[:10]), now.date()):
        said = f"{r.get('subject') or ''}\n{r.get('summary') or ''}"
        named = p.ref and _has(p.ref, said) or p.kind in ("booking", "pass") and _has(p.names[0], said)
        mine = named or str(r.get("from")).rpartition("@")[2] in senders and _title_words(p.names[0]) & telling(said)
        if mine and str(r["time"]) >= first and not _unsafe(r) and _off(r, r["id"] in ids):
            return None
        if named and r["id"] not in ids and str(r["time"]) >= first and not _unsafe(r):
            out.append(r)
    return sorted(out, key=lambda r: str(r["time"]))[-EMAILS:]


def _off(r: dict, told_of_it: bool) -> bool:
    """Whether an email calls the thing off, by its subject. The one that told of it only when it says so in its summary too:
    "Example Inn confirmed, cancel until 4 February" is a booking."""
    def says(text: object) -> bool:
        return bool(OFF.search(TERMS.sub(" ", str(text or ""))))

    if not says(r.get("subject")):
        return False
    return not (told_of_it and r.get("summary")) or says(r["summary"]) or any(
        isinstance(f, dict) and f.get("state") == "cancelled" for f in r.get("facts") or [])


def find(store: Store, p: Paper, emails: list[dict], connect=None) -> tuple[list[Found], list[dict], bool]:
    """The files that fit, the emails they (or ones like it that can't be read) are in, and whether every email could be
    fetched."""
    good, where, complete = _filed(store, p), [], True
    accounts = {a.address: a for a in mail.load_accounts_safe()}
    for address in dict.fromkeys(str(r.get("account")) for r in emails):
        mine = [r for r in emails if r.get("account") == address]
        if address not in accounts:
            complete = False
            continue
        try:
            imap = mail._open(accounts[address], connect)
        except mail.MailError as exc:
            log.info("a file couldn't be fetched: %s", exc)
            complete = False
            continue
        try:
            for r in mine:
                raw = mail._find_raw(imap, accounts[address], r, mailreceipts.MAIL_BYTES)
                if raw is None or len(raw) >= mailreceipts.MAIL_BYTES:
                    complete = False
                    continue
                pdfs = _attached(raw)
                for pdf in pdfs[:PDFS]:
                    pdf.text = mailreceipts.pdf_text(pdf.data) if _whole(pdf.data) else ""
                    if pdf.text and fits(p, pdf.name, pdf.text):
                        good.append(pdf)
                        where.append(r)
                    elif not pdf.text and (PASS if p.kind == "pass" else TICKET if p.kind == "ticket" else BOOKING).search(
                            pdf.name.replace("_", " ")):
                        where.append(r)  # by its name it is one, but it can't be read: never sent, only pointed at
                if len(pdfs) > PDFS:
                    complete = False
        except Exception as exc:  # noqa: BLE001 - the reference goes out as text
            log.info("a file couldn't be fetched: %s", type(exc).__name__)
            complete = False
        finally:
            imap.logout()
    once: dict[str, Found] = {}
    for f in good:  # the same ticket, mailed twice or filed as well
        words = " ".join(f.text.split())
        if not any(hashlib.sha256(f.data).digest() == hashlib.sha256(o.data).digest() or words and words == " ".join(
                o.text.split()) for o in once.values()):
            once[str(len(once))] = f
    return list(once.values()), where, complete


# sending it

def file_sender(chat: str = "") -> Callable[[Path, str], bool]:
    """Posts a file into the chat with `wrong-number send`. False when that failed."""
    from . import posted
    from .schedule import CHAT

    exe = shutil.which("wrong-number") or str(Path.home() / ".local" / "bin" / "wrong-number")
    chat = chat or CHAT

    def send(path: Path, caption: str) -> bool:
        try:
            result = subprocess.run([exe, "send", str(path), "--chat", chat, "--caption", caption], capture_output=True,
                                    text=True, check=False, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode == 0 and chat == CHAT:
            posted.record(caption)
        return result.returncode == 0

    return send


CALLED = {"ticket": "ticket", "pass": "boarding pass", "stay": "booking's PDF", "booking": "booking"}


def _caption(p: Paper) -> str:
    return p.short or (p.head if p.kind == "booking" else f"{p.head} Your {'booking' if p.kind == 'stay' else CALLED[p.kind]}.")


def _instead(p: Paper, why: str, r: dict | None) -> str:
    """The line that goes out in the file's place: the reference, and where the file is."""
    ref = f" Reference {p.ref}." if p.ref and p.ref not in p.head else ""
    if r is None:
        return p.head + ref
    sent = date.fromisoformat(str(r["time"])[:10])
    at = f"the email from {mail.sender(r)} of {sent.day} {sent:%b}"
    if why == "several":
        return f"{p.head}{ref} There's more than one {CALLED[p.kind]}, so look in {at}."
    return f"{p.head}{ref} I couldn't get the {CALLED[p.kind]} itself: it's in {at}."


def _read_state() -> dict:
    try:
        state = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    for key in ("done", "looked", "files"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    return state


def _save_state(state: dict, now: datetime) -> None:
    oldest = (now - KEEP).isoformat()
    state["done"] = {k: v for k, v in state["done"].items() if str(v) >= oldest}
    state["files"] = {k: v for k, v in state["files"].items() if str(v) >= oldest}
    state["looked"] = {k: v for k, v in state["looked"].items() if isinstance(v, dict) and str(v.get("at")) >= oldest}
    config_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    write_whole(config_dir() / STATE, json.dumps(state, indent=2) + "\n")


def tick(store: Store, now: datetime, send: Callable[[str], bool], send_file: Callable[[Path, str], bool] | None = None,
         connect=None) -> list[str]:
    """From the minute tick, after the reminders and the check-in message. Returns what it sent, for the log."""
    if mentions.is_out(store, KEY):
        return []
    now, state, done = now.replace(second=0, microsecond=0), _read_state(), []
    for p in due(store, now):
        key = hashlib.sha256(p.key.encode()).hexdigest()[:16]  # the file tells nothing about where the owner goes
        if key in state["done"]:
            continue
        try:
            said = _one(store, p, key, state, now, send, send_file, connect)
        except Exception as exc:  # noqa: BLE001 - the others still go
            log.warning("a %s couldn't be looked for: %s", p.kind, type(exc).__name__)
            continue
        done += [said] if said else []
        _save_state(state, now)
    return done


def _one(store: Store, p: Paper, key: str, state: dict, now: datetime, send, send_file, connect) -> str:
    emails = _about(store, p, now)
    if emails is None:
        state["done"][key] = now.isoformat()
        return ""
    ids = [r["id"] for r in emails]
    looked = state["looked"].get(key) or {}
    if looked.get("ids") == ids:
        return ""  # nothing new since it was looked for
    files, where, complete = find(store, p, emails, connect)
    last = now >= p.at + p.patience
    if len(files) == 1 and complete:
        mark = hashlib.sha256(files[0].data).hexdigest()[:16]
        before = _moment(str(state["files"].get(mark) or ""))
        if before and now - before < SAME_FILE or send_file is not None and _send(files[0], p, send_file):
            state["files"].setdefault(mark, now.isoformat())
            state["done"][key] = now.isoformat()
            return "" if before else f"{CALLED[p.kind]} for {p.day}"
        why = "failed"
    elif len(files) > 1:
        why = "several"
    elif where and complete:
        why = "unsure"
    elif not complete:
        why = "failed"
    else:  # no file: nothing to say, unless one comes by mail in time
        state["looked"][key] = {"at": now.isoformat(), "ids": ids}
        return ""
    if not last:
        return ""  # tried again next minute
    pointed = where[-1] if where else next((r for r in reversed(emails) if (PASS if p.kind == "pass" else TICKET).search(
        f"{r.get('subject') or ''} {r.get('summary') or ''}")), None)
    # an email that couldn't be fetched may have had no file at all: then only a reference is worth a line
    if p.quiet or why == "failed" and pointed is None and (not p.ref or p.kind == "pass"):
        state["done"][key] = now.isoformat()
        return ""
    if not send(_instead(p, why, pointed)):
        return ""  # wrong-number is down: again next minute
    state["done"][key] = now.isoformat()
    return f"where the {CALLED[p.kind]} for {p.day} is"


def _send(f: Found, p: Paper, send_file: Callable[[Path, str], bool]) -> bool:
    suffix = next((s for start, s in KINDS.items() if f.data.startswith(start)), ".pdf")
    with tempfile.TemporaryDirectory(prefix="black-box-") as folder:  # gone again once it is sent
        path = Path(folder) / f"{p.file}{suffix}"
        path.write_bytes(f.data)
        return send_file(path, _caption(p))


