"""What the owner is waiting for from someone else: a refund, an answer, a cancellation that has to hold. black-box
notices when it comes, says once when it is late, and offers to chase it.

An errand leaves one behind through its `finish` tool, the owner adds one in the chat, and a cancelled subscription is
watched by itself. Each is a wait in ``loose-ends.json`` in the data folder.

Closing the wrong one is the main risk, so one closes by itself only on proof:

- a refund: a receipt with a minus (mailreceipts.py read the email and found the amount in it) with the order or
  reference number, or the exact shop and amount. No other email about a refund counts, whatever it promises.
- an answer: an email from the address that was written to, or from its domain, unless many people share that domain.
  Not an automatic "we got your message", nor a newsletter.

What only looks like it is asked about in one line. Nothing from an email decides where an errand goes: it starts at the
site an earlier errand was on, or one the owner gave, or has to find the official one.

A refund's days count from when the shop has the goods: when the owner said the errand's drop-off reminder was done.

Questions go out one at a time and never beside another open one, so a plain yes or no always settles them.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import errands, mail, mailreceipts, mentions, offers, suggestions
from .errand_runner.runner import launch
from .redact import redact
from .store import FilingError, Store, parse_date, plural

FILE = "loose-ends.json"
KINDS = ("refund", "answer", "cancellation", "other")
CHASE = "chase"  # the action of "Chase it?" and "Ask for it back?"
MATCH = "loose_end"  # and of "Is that the money for the kettle?"
HOURS = (9, 22)
DAYS = {"refund": 14, "answer": 5, "other": 7}  # when nobody said how long it takes
SLACK = 3  # days more for a refund: the parcel's way to the shop, and the bank's
LOOK_DAYS = 8  # how far back new mail is looked at
FIRST_LOOK = 60  # and the first time, for a wait that began earlier
ACK_WITHIN = timedelta(hours=2)  # "we got your message" comes this soon
DOUBTS = 3  # times a wait may be asked about on something that only looks like it
NEXT_QUESTION = timedelta(days=1)  # an unanswered question of this module holds back the next one this long
CHARGE_DAYS = 14  # how old a charge may be and still be news
ABSORB = timedelta(days=7)
OLD = 90  # days after it was due that nobody waits for it any more
KEEP = timedelta(days=400)  # a cancelled yearly subscription would be charged within this
LINES = 6

ADDRESS = re.compile(r"[^@\s<>\"]+@[^@\s<>\"]+\.[a-z]{2,}", re.IGNORECASE)
HOST = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")
SECOND = frozenset("com co org net gov edu ac or ne".split())  # "shop.com.mt" is one company, "com.mt" isn't
# domains that belong to many people or businesses: mail from there says nothing about who wrote
SHARED_NAMES = frozenset(
    "gmail googlemail outlook hotmail yahoo ymail rocketmail icloud aol proton protonmail gmx yandex zoho fastmail "
    "tutanota tuta hey posteo mailbox onvol maltanet ziggo kpnmail xs4all hetnet telfort casema wanadoo laposte libero "
    "virgilio tiscali btinternet virginmedia talktalk comcast verizon google facebook facebookmail instagram linkedin "
    "whatsapp wix wixsite squarespace wordpress blogspot weebly typeform jotform github gitlab booking airbnb "
    "tripadvisor shopify myshopify etsy ebay zendesk freshdesk hubspot mailchimp mailgun sendgrid amazonses paypal klarna "
    "stripe".split())
SHARED = frozenset("live.com live.nl live.co.uk msn.com me.com mac.com web.de mail.com email.com pm.me go.net.mt "
                   "planet.nl home.nl t-online.de orange.fr free.fr sfr.fr sky.com att.net sbcglobal.net cox.net qq.com 163.com "
                   "126.com mail.ru".split())
ACK = re.compile(
    r"(?i)\b(?:auto(?:matic|mated)?[- ]?(?:reply|response|message)|out of (?:the )?office|"
    r"(?:we(?:'ve| have)?|has been|was|been) received|(?:confirm\w*|acknowledg\w*) (?:the )?(?:receipt|receiving)|"
    r"received your|"
    r"thank(?:s| you) for (?:contacting|reaching out|your (?:message|e-?mail|enquiry|inquiry|request))|"
    r"(?:will|'ll) (?:get back|be in touch|reply|respond|answer)|ontvangstbevestiging|automatisch antwoord|"
    r"afwezig\w*|(?:hebben|is) .{0,30}ontvangen)\b")
REPLY = re.compile(r"(?i)^\s*(?:re|aw|antw|sv|r)\s*:")


# the file

def _state(store: Store) -> dict:
    state = errands._load(store.root / FILE, {})
    for key in ("waits", "used"):
        if not isinstance(state.get(key), list):
            state[key] = []
    state["waits"] = [w for w in state["waits"] if isinstance(w, dict) and w.get("id") and w.get("kind") in KINDS]
    for w in state["waits"]:  # one kept with a sign, as they were at first
        w["currency"] = _currency(w.get("currency")) or w.get("currency") or ""
    return state


def _keep(store: Store, state: dict, message: str) -> None:
    errands._save(store.root / FILE, state)
    store.commit(message)


def _iso(now: datetime) -> str:
    return now.isoformat(timespec="minutes")


def _line(value: object, limit: int) -> str:
    return mail.clean_line(redact(mail.strip_links(str(value or ""))), limit).rstrip(" .")


def _currency(text: object) -> str:
    """The three letters receipts have: "€" and "euros" as "EUR". "" when it can't be read."""
    said = str(text or "").strip()
    found = mail.CURRENCIES.get(said, said).upper()
    return found if re.fullmatch(r"[A-Z]{3}", found) else "EUR" if found in ("EURO", "EUROS") else ""


def refs_in(text: str) -> list[str]:
    """The order and reference numbers in a few words, without their dashes: "order 123-4567, return RA99012"."""
    parts = (re.sub(r"[^a-z0-9]", "", p.casefold()) for p in re.split(r"[\s,;:#()]+", str(text or "")))
    return list(dict.fromkeys(p for p in parts if len(p) >= 5 and re.search(r"\d", p)))[:6]


def _host(url: str) -> str:
    """The site of a web address or a bare name, or ""."""
    url = str(url or "").strip()
    try:
        host = (urlsplit(url if "://" in url else f"https://{url}").hostname or "").casefold()
    except ValueError:
        return ""
    return host if HOST.fullmatch(host) else ""


def domain(host: str) -> str:
    """"mail.shop.com.mt" as "shop.com.mt"."""
    labels = host.casefold().strip(".").split(".")
    return ".".join(labels[-(3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND else 2):])


def shared(name: str) -> bool:
    return not name or name in SHARED or name.split(".")[0] in SHARED_NAMES


# adding one

def add(store: Store, who: str, what: str = "", kind: str = "answer", by: str = "", days: int | None = None,
        business_days: bool = False, amount: float | None = None, currency: str = "", reference: str = "",
        email: str = "", site: str = "", since: str = "", errand: str = "", now: datetime | None = None,
        reminder: str = "", chases: str = "") -> dict:
    """Waits for something from now on, or from `since`. errand is an ended errand it follows from, by name or id: its
    day, its site and its drop-off reminder are taken from it (reminder is that one's id, when it was set by hand). by
    is a last day; days counts from when the wait begins. chases is the wait an errand went after, which gets the new
    date instead of a second one beside it."""
    now = now or datetime.now()
    who = _line(who, 60)
    if not who:
        raise FilingError("say who it is from")
    kind = kind if kind in KINDS else "other"
    folder, run, result = _errand(store, errand)
    todo = result.get("todo") or {}
    # where it started before where it ended: a return may end on the carrier's site
    host = _host(site) or next((h for u in (run.get("start_url"), result.get("url"))
                                if (h := _host(u)) and not shared(domain(h))), "")
    reminder = reminder.strip() or str(result.get("reminder") or "")
    if reminder and not result.get("reminder") and reminder not in _reminders(store):
        raise FilingError(f"no reminder with id {reminder!r}")
    begin = str(run.get("created") or "") if folder else ""
    if since:
        try:
            begin = _iso(datetime.fromisoformat(since.strip()).replace(tzinfo=None))
        except ValueError:
            raise FilingError(f"since must be YYYY-MM-DD, not {since!r}") from None
    last = parse_date(by).isoformat() if by else ""
    if days is not None:
        days = max(0, min(int(days), 365))
    # the shop's days begin when it has the goods, so "by" worked out from today has to move along
    if last and days is None and kind == "refund" and reminder:
        days, last = max(1, (date.fromisoformat(last) - (errands._day(begin) or now.date())).days), ""
    if amount is not None:
        amount = errands._amount(abs(amount)) or None
    if amount and not (currency := _currency(currency or "EUR")):
        raise FilingError("currency is three letters, such as EUR")
    found = ADDRESS.search(email or "")
    new = {"kind": kind, "who": who, "what": _line(what, 80), "amount": amount,
           "currency": currency if amount else "", "refs": refs_in(reference),
           "email": found.group().casefold() if found else "", "site": host, "by": last,
           "days": days if days is not None else None if last else DAYS.get(kind),
           "guessed": not last and days is None, "business": bool(business_days),
           "reminder": reminder, "hand_in_by": str(todo.get("by") or "")[:10],
           "errand": folder.name if folder else ""}
    with store.locked():
        state = _state(store)
        old = next((w for w in state["waits"] if w["id"] == chases and w["kind"] != "cancellation"), None) or next(
            (w for w in state["waits"] if w["state"] == "open" and _one(w, new)), None)
        if old:
            # the news of a chase or of a second errand: a new date, and what wasn't known yet
            told = {k: v for k, v in new.items() if v not in ("", None, [], False)}
            if not new["guessed"] or chases:  # a new date, so it may be late again
                told.update(by=new["by"], days=new["days"], guessed=new["guessed"], business=new["business"], late="")
            else:
                for k in ("days", "guessed"):
                    told.pop(k, None)
            told["refs"] = list(dict.fromkeys([*old["refs"], *new["refs"]]))
            if chases:  # the goods went back long ago
                told = {k: v for k, v in told.items() if k not in ("kind", "who", "what", "amount", "currency")}
                old.update(reminder="", hand_in_by="", since=begin or _iso(now))
            old.update({**told, "state": "open", "closed": "", "because": ""})
            wait = old
        else:
            wait = {"id": uuid.uuid4().hex[:6], **new, "since": begin or _iso(now), "created": _iso(now),
                    "state": "open", "closed": "", "because": "", "late": "", "looked": "", "seen": [], "doubt": {}, "tell": {}}
            state["waits"].append(wait)
        _keep(store, state, f"Waiting for {who}: {wait['what'] or wait['kind']}")
    return wait


def _errand(store: Store, which: str) -> tuple[Path | None, dict, dict]:
    if not which:
        return None, {}, {}
    from .errand_runner import RESULT, RUN, chat, read_json

    try:
        folder = chat.pick(store.root, which, alive=False)
    except chat.ErrandError as exc:
        raise FilingError(str(exc)) from None
    return folder, read_json(folder / RUN, {}) or {}, read_json(folder / RESULT, {}) or {}


def _one(old: dict, new: dict) -> bool:
    """Whether two waits are one: an errand and its follow-up both say what is awaited, and the owner may too."""
    if old["kind"] != new["kind"] or errands._key(old["who"]) != errands._key(new["who"]):
        return False
    if old["refs"] and new["refs"]:
        return bool(set(old["refs"]) & set(new["refs"]))
    if old["amount"] and new["amount"] and abs(old["amount"] - new["amount"]) >= 0.005:
        return False
    a, b = errands._words(old["what"]), errands._words(new["what"])
    return not a or not b or bool(a & b - {"enquiry", "email", "message", "your", "my"}) or a == b


def from_errand(store: Store, run: dict, result: dict, now: datetime | None = None) -> str:
    """What an errand that has ended is waiting for, kept once. Returns its id, or ""."""
    said = result.get("awaits") or {}
    if result.get("loose_end"):  # kept already: the last message is being sent again
        return str(result["loose_end"])
    if not said.get("who") or result.get("outcome") != "done" or run.get("dry_run"):
        return ""
    # an amount in a currency that can't be read isn't known: what comes is asked about
    known = not said.get("currency") or _currency(said["currency"])
    wait = add(store, said["who"], said.get("what", ""), said.get("kind", "other"), said.get("by", ""),
               said.get("days"), bool(said.get("business_days")), said.get("amount") if known else None, said.get("currency", ""),
               said.get("reference", ""), said.get("email", ""), errand=str(run["id"]), now=now,
               chases=str((run.get("after") or {}).get("loose_end") or ""))
    result["loose_end"] = wait["id"]
    return wait["id"]


def _absorb(store: Store, state: dict, now: datetime) -> None:
    """A subscription that was cancelled is watched for a charge that comes all the same."""
    cancelled = errands._subs_state(store.root).get("cancelled")
    for key, sub in cancelled.items() if isinstance(cancelled, dict) else []:
        at = str(sub.get("at") or "")
        ident = hashlib.sha256(f"{key}\0{at}".encode()).hexdigest()[:8]
        if at < (now - ABSORB).isoformat() or any(ident in (w["id"], w.get("subscription")) for w in state["waits"]):
            continue
        mine = next((w for w in state["waits"] if w["kind"] == "cancellation" and w["state"] == "open"
                     and mailreceipts._alike(w["who"], str(sub.get("merchant")))), None)
        if mine:  # an errand cancelled it, and said until when it still runs
            mine.update(subscription=ident, sub=sub, amount=mine["amount"] or sub.get("amount"),
                        currency=mine["currency"] or sub.get("currency") or "")
            continue
        state["waits"].append({
            "id": ident, "subscription": ident, "kind": "cancellation", "who": errands.label(sub), "what": "",
            "sub": sub, "amount": sub.get("amount"), "currency": sub.get("currency") or "", "refs": [], "email": "", "site": "",
            "by": "", "days": None, "guessed": False, "business": False, "reminder": "", "hand_in_by": "", "errand": "",
            "since": at, "created": _iso(now), "state": "open", "closed": "", "because": "", "late": "", "looked": "",
            "seen": [], "doubt": {}, "tell": {}})


# until when

def _reminders(store: Store) -> dict[str, dict]:
    from .schedule import Schedule

    return {r["id"]: r for r in Schedule(store).reminders(include_done=True)}


def _begins(wait: dict, reminders: dict[str, dict]) -> date | None:
    """The day its days count from; None while the owner still has to hand something in."""
    if not wait.get("reminder"):
        return errands._day(wait["since"])
    item, by = reminders.get(wait["reminder"]), errands._day(wait.get("hand_in_by"))
    if item is None:
        return by or errands._day(wait["since"])
    if not item.get("done"):
        return None
    done = errands._day(item.get("finished"))
    return (by or done) if item.get("cancelled") else done or by


def due(wait: dict, reminders: dict[str, dict]) -> date | None:
    """The last day it is on time."""
    if wait.get("by"):
        return errands._day(wait["by"])
    day = _begins(wait, reminders)
    if day is None or wait.get("days") is None:
        return None
    left = wait["days"] + (SLACK if wait["kind"] == "refund" else 0)
    if not wait.get("business"):
        return day + timedelta(days=left)
    while left > 0:
        day += timedelta(days=1)
        left -= day.weekday() < 5
    return day


# noticing

def check(store: Store, now: datetime, send: Callable[[str], bool]) -> list[str]:
    """From the minute tick, after the mail: closes what has come, and says what came or is late. No Claude run."""
    with store.locked():
        state = _state(store)
        before = repr(state)
        _absorb(store, state, now)
        waits = [w for w in state["waits"] if w["state"] == "open"]
        if any(w["kind"] == "refund" for w in waits):
            _refunds(store, state, now)
        if any(w["kind"] in ("answer", "other") for w in waits):
            _answers(store, state, now)
        if any(w["kind"] == "cancellation" for w in waits):
            _charges(store, state, now)
        _tidy(state, _reminders(store) if waits else {}, now)
        if repr(state) != before:
            _keep(store, state, "Kept up to date: what you are waiting for")
        closed = {w["id"] for w in state["waits"] if w["state"] != "open"}
        if closed:
            suggestions.close_about(store, lambda i: i.get("action") in (CHASE, MATCH)
                                    and (i.get("data") or {}).get("id") in closed, now)
    return _tell(store, now, send) if state["waits"] else []


def _close(wait: dict, state: str, because: str, now: datetime) -> None:
    wait.update(state=state, closed=now.isoformat(timespec="seconds"), because=because, doubt={}, tell={})


def _doubt(wait: dict, key: str, text: str, because: str) -> None:
    """Something that may be it: asked about once, a few times per wait at most."""
    wait["seen"].append(key)
    if wait["doubt"] or wait.get("doubts", 0) >= DOUBTS:
        return
    wait["doubt"] = {"key": key, "text": text, "because": because}


def _oldest(waits: list[dict]) -> list[dict]:
    return sorted(waits, key=lambda w: w["since"])


def _receipt_key(row: dict) -> str:
    return str(row.get("key") or row.get("file") or f"{row.get('merchant')}|{row.get('date')}|{row.get('total')}")


def _total(row: dict) -> float:
    try:
        return round(float(row.get("total") or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _refunds(store: Store, state: dict, now: datetime) -> None:
    reported = mail.read_state()["reported"]
    records: dict[str, dict] | None = None
    for row in mailreceipts.known_purchases(store):
        key, amount = _receipt_key(row), -_total(row)
        if amount <= 0 or key in state["used"]:
            continue
        waits = _oldest([w for w in state["waits"] if w["state"] == "open" and w["kind"] == "refund"
                         and key not in w["seen"] and str(row.get("date", "")) >= w["since"][:10]])
        fits = [(w, how) for w in waits if (how := _refund_fits(w, row, amount))]
        if not fits:
            continue
        sure = [w for w, how in fits if how == "number"] or [w for w, how in fits if how == "sum"]
        money = errands._money(amount, str(row.get("currency") or ""))
        because = f"a refund of {money} on {row.get('date')}"
        if len(sure) == 1:
            [wait] = sure
            state["used"] = [*state["used"], key][-200:]
            _close(wait, "came", because, now)
            if records is None:
                records = {str(r.get("msgid")): r for r in mail.recent(store.root, now, LOOK_DAYS)}
            record = records.get(key) or {}
            if not _said_by_mail(record, reported):
                wait["tell"] = {"text": f"✅ {_cap(wait['who'])} refunded {_thing(wait) or 'you'}, {money}.",
                                "reported": [i for i in (record.get("id"), f"receipt-{key}") if i]}
        else:
            wait = (sure or [w for w, _ in fits])[0]
            _doubt(wait, key, f"{_cap(wait['who'])} refunded {money}. Is that {_money_for(wait, amount)}?", because)


def _refund_fits(wait: dict, row: dict, amount: float) -> str:
    """"number" for the same order or reference, "sum" for the exact shop and amount, "maybe" when it only looks like
    it."""
    alike = mailreceipts._alike(str(row.get("merchant", "")), wait["who"])
    full = wait["amount"] is not None and abs(amount - wait["amount"]) < 0.005 \
        and row.get("currency") == wait["currency"]
    refs = {r for name in ("order", "invoice") for r in refs_in(row.get(name))}
    numbers = bool(refs & set(wait["refs"]))
    if not alike and not (numbers and full):
        return ""
    if numbers:  # a part of it, or more: is that all?
        return "number" if full or wait["amount"] is None else "maybe"
    other = bool(refs and wait["refs"])  # a number of another sort (the refund's own), or another order's
    if full:
        same = errands._key(str(row.get("merchant", ""))) == errands._key(wait["who"])
        return "sum" if same and not other else "maybe"
    if other:
        return ""
    return "maybe" if wait["amount"] is None or wait["amount"] / 2 <= amount < wait["amount"] else ""


def _answers(store: Store, state: dict, now: datetime) -> None:
    waits = _oldest([w for w in state["waits"] if w["state"] == "open" and w["kind"] in ("answer", "other")])
    first = [errands._day(w["since"]) for w in waits if not w["looked"]]
    back = max([LOOK_DAYS, *(min((now.date() - d).days + 1, FIRST_LOOK) for d in first if d)])
    own = {a.address.casefold() for a in mail.load_accounts_safe()}
    reported = mail.read_state()["reported"]
    for r in mail.recent(store.root, now, back):
        if str(r.get("from", "")).casefold() in own | {str(r.get("account")).casefold()}:
            continue
        fits = [(w, how) for w in waits if w["state"] == "open" and r["id"] not in w["seen"]
                and (how := _answer_fits(w, r))]
        if not fits:
            continue
        sure = [w for w, how in fits if how == "sure"]
        who = _line(r.get("from_name"), 60) or str(r.get("from"))
        because = f"an email from {who} on {str(r['time'])[:10]}"
        if len(sure) == 1:
            [wait] = sure
            wait["seen"].append(r["id"])
            _close(wait, "came", because, now)
            if not _said_by_mail(r, reported):
                said = str(r.get("summary") or "").strip()
                wait["tell"] = {"text": f"✅ {_cap(wait['who'])} answered{_about(wait)}." + (f" {said}" if said else ""),
                                "reported": [r["id"]]}
        else:
            subject = errands._words(f"{r.get('subject', '')} {r.get('summary', '')}")
            wait = max(sure or [w for w, _ in fits], key=lambda w: len(errands._words(w["what"]) & subject))
            _doubt(wait, r["id"], f"{who} ({r.get('from')}) wrote to you. Is that "
                   + (f"the answer{_about(wait, 'to')}?" if wait["kind"] == "answer" else
                      f"what you're waiting for{_about(wait)}?"), because)
    for w in waits:
        w["looked"] = w["looked"] or _iso(now)


def _answer_fits(wait: dict, r: dict) -> str:
    """"sure" for a reply from the address or the domain that was written to, "maybe" for one that may be it."""
    time, address = str(r.get("time", "")), str(r.get("from", "")).casefold()
    if time <= wait["since"] or r.get("forged") or r.get("auto") or mail.NO_REPLY.match(address) \
            or mailreceipts._junk(r.get("labels") or []):
        return ""
    site = domain(address.rpartition("@")[2])
    written = {domain(h) for h in (wait["email"].rpartition("@")[2], wait["site"]) if h}
    if address and address == wait["email"]:
        how = "sure"
    elif site in written and not shared(site) and not mail._automatic({**r, "bulk": False, "category": ""}):
        how = "sure"
    elif mailreceipts._alike(str(r.get("from_name", "")), wait["who"]) and not mail._automatic(r):
        how = "maybe"  # the person behind a contact form often writes from an address of their own
    else:
        return ""
    replies = bool(REPLY.match(str(r.get("subject", ""))))
    if r.get("bulk") and not replies and address != wait["email"]:
        return ""  # their newsletter
    if ACK.search(f"{'' if replies else r.get('subject', '')} \n {r.get('summary') or ''}"):
        soon = datetime.fromisoformat(time) - datetime.fromisoformat(wait["since"]) <= ACK_WITHIN
        return "" if soon else "maybe"
    return "maybe" if wait["kind"] == "other" else how


def _said_by_mail(r: dict, reported: dict) -> bool:
    """Whether the owner has had this email's news as mail, or is about to: an alert, or a line in a digest."""
    if not r or r.get("backfill"):
        return False
    return bool(r.get("important")) and not mail._routine(r) or r["id"] in reported and not r.get("bulk")


def _charges(store: Store, state: dict, now: datetime) -> None:
    """Money taken after a cancellation, from the receipts. Their emails were read whole and checked; the mail sorter's
    word alone isn't enough, as "you were charged, ring us to cancel" is a common scam."""
    rows = mailreceipts.known_purchases(store)
    subs = errands._subs_state(store.root)["subscriptions"]
    oldest = (now.date() - timedelta(days=CHARGE_DAYS)).isoformat()
    for wait in [w for w in state["waits"] if w["state"] == "open" and w["kind"] == "cancellation"]:
        ended = max(wait.get("by") or "", ((errands._day(wait["since"]) or now.date()) + timedelta(days=1)).isoformat())
        sub = {"merchant": wait["who"], "item": wait["what"], "account": "", "amount": wait["amount"],
               **{k: v for k, v in (wait.get("sub") or {}).items() if v}}
        for row in rows:
            key, amount, day = _receipt_key(row), _total(row), str(row.get("date", ""))
            if amount <= 0 or key in wait["seen"] or day <= ended or day < oldest or not _charge_fits(sub, row, amount):
                continue
            ev = _charge(row, amount)
            if any(s.get("since", "") < wait["since"][:10] and errands._fits(s, ev) for s in subs):
                continue  # another one with them, which goes on
            wait["seen"].append(key)
            if any(_total(o) == -amount and str(o.get("date", "")) >= day
                   and mailreceipts._alike(str(o.get("merchant", "")), sub["merchant"]) for o in rows):
                continue  # and they gave it back
            if _declined(store, wait):
                _close(wait, "dropped", "you left the last charge", now)
                break
            wait["charge"] = {"key": key, "money": errands._money(amount, str(row.get("currency") or "")), "day": day,
                              "told": ""}


def _charge(row: dict, amount: float) -> dict:
    what = str(row.get("what") or "")
    return {"account": str(row.get("account") or ""), "merchant": str(row.get("merchant") or ""),
            "item": errands._plan(what) if what else "", "amount": amount}


def _charge_fits(sub: dict, row: dict, amount: float) -> bool:
    """Whether a purchase is the cancelled subscription again, and not something else from the same company."""
    ev = _charge(row, amount)
    if not errands._fits(sub, ev):
        return False
    if sub.get("amount") and abs(amount - sub["amount"]) < 0.005:
        return True
    if sub.get("item") and ev["item"]:  # a change of plan is a cancellation too: the new plan's price is no surprise
        return errands._key(sub["item"]) == errands._key(ev["item"])
    return row.get("category") == "subscriptions" or bool(errands._period(str(row.get("what") or ""))[0])


def _declined(store: Store, wait: dict) -> bool:
    return any(i.get("action") == CHASE and i.get("state") == "declined"
               and (i.get("data") or {}).get("id") == wait["id"] for i in suggestions._load(store))


def _tidy(state: dict, reminders: dict[str, dict], now: datetime) -> None:
    for w in state["waits"]:
        last = due(w, reminders) if w["state"] == "open" and w["kind"] != "cancellation" else None
        if last and (now.date() - last).days > OLD:
            _close(w, "old", "nothing came for three months", now)
    oldest = (now - KEEP).isoformat()
    state["waits"] = [w for w in state["waits"] if max(w["since"], w["created"], w["closed"]) >= oldest]


# telling

def _left_out(store: Store) -> set[str]:
    return {k.removeprefix("loose:") for k in mentions.read(store)["left_out"] if k.startswith("loose:")}


def _change(store: Store, ident: str, message: str, change: Callable[[dict], None]) -> None:
    with store.locked():
        state = _state(store)
        for w in state["waits"]:
            if w["id"] == ident:
                change(w)
        _keep(store, state, message)


def _tell(store: Store, now: datetime, send: Callable[[str], bool]) -> list[str]:
    from . import travel

    here = travel.local(now, travel.owner_zone(store.root, now))
    if not HOURS[0] <= here.hour < HOURS[1]:
        return []
    out, sent = _left_out(store), []
    waits = [w for w in _state(store)["waits"] if w["id"] not in out]
    for w in waits:
        if not w["tell"]:
            continue
        if not send(w["tell"]["text"]):
            return sent  # wrong-number is down: at the next tick
        sent.append(w["tell"]["text"])
        mail.mark_reported(w["tell"].get("reported") or [], now)  # the digest needn't say it again
        _change(store, w["id"], "Told you what came", lambda w: w.update(tell={}))
    question = _question(store, waits, here.date(), now)
    if question:
        text = _ask(store, *question, now, send)
        sent += [text] if text else []
    return sent


def _free(store: Store, now: datetime) -> bool:
    """Whether a question can go out now: a yes to it must not be able to mean another one."""
    for i in suggestions._load(store):
        if not suggestions.is_open(i, now) or not i.get("pushed"):
            continue
        age = now - datetime.fromisoformat(i["pushed"])
        if i.get("action") == "errand" or age <= suggestions.TOGETHER + timedelta(minutes=1) \
                or i.get("action") in (CHASE, MATCH) and age < NEXT_QUESTION:
            return False
    return True


def _question(store: Store, waits: list[dict], today: date, now: datetime) -> tuple[dict, str, str, str] | None:
    """The one question to ask now, if any: (wait, action, key, text)."""
    waits = _oldest([w for w in waits if w["state"] == "open"])
    reminders = _reminders(store)
    late = [w for w in waits if not w["late"] and w["kind"] != "cancellation" and not w["doubt"]
            and (last := due(w, reminders)) and today > last]
    if late and not _mail_read(now):
        late = []
    elif any(w["kind"] == "refund" for w in late) and _unread_receipts(store):
        late = [w for w in late if w["kind"] != "refund"]
    doubts = [w for w in waits if w["doubt"]]
    charged = [w for w in waits if (w.get("charge") or {}).get("told") == ""]
    if not (doubts or charged or late) or not _free(store, now):
        return None
    if doubts:
        w = doubts[0]
        return w, MATCH, w["doubt"]["key"], w["doubt"]["text"]
    if charged:
        w = charged[0]
        c = w["charge"]
        day = date.fromisoformat(c["day"])
        return w, CHASE, c["key"], (f"{_cap(w['who'])} charged you again after you cancelled: {c['money']} on "
                                    f"{day.day} {day:%b}. Ask for it back?")
    asking = {(i.get("data") or {}).get("id") for i in suggestions._load(store)
              if i.get("action") == MATCH and suggestions.is_open(i, now)}
    w = next((w for w in late if w["id"] not in asking), None)
    return (w, CHASE, f"late|{due(w, reminders)}", f"{still(w)}. Chase it?") if w else None


def _ask(store: Store, wait: dict, action: str, key: str, text: str, now: datetime, send: Callable[[str], bool]) -> str:
    key = f"loose|{wait['id']}|{key}"
    text = f"{text} (yes / no)"
    data = {"id": wait["id"], **({"because": wait["doubt"]["because"]} if action == MATCH else {})}
    item = suggestions.add(store, action, text, data, key, now, source="loose end")
    if item is None and not suggestions.known(store, key):
        return ""
    if item is not None and not suggestions.push_new(store, send, now, only=item["id"]):
        suggestions.withdraw(store, item["id"])
        return ""

    def said(w: dict) -> None:
        if action == MATCH:
            w.update(doubt={}, doubts=w.get("doubts", 0) + 1)
        elif w["kind"] == "cancellation":
            w["charge"]["told"] = _iso(now)
        else:
            w["late"] = _iso(now)

    _change(store, wait["id"], "Asked you about something you are waiting for", said)
    return text if item else ""


def _mail_read(now: datetime) -> bool:
    """Whether every inbox was looked at in the last hour: never "still hasn't answered" about mail nobody could see."""
    state = mail.read_state()["accounts"]
    for a in mail.load_accounts_safe():
        mine = state.get(a.address) or {}
        try:
            if not mine.get("ok") or now - datetime.fromisoformat(str(mine.get("checked"))) > timedelta(hours=1):
                return False
        except ValueError:
            return False
    return True


def _unread_receipts(store: Store) -> bool:
    """Whether an email that may be the refund came and couldn't be read yet (Claude's limit was reached)."""
    tries = mail.read_state().get("receipt_tries") or {}
    waiting = {k for k in tries if not k.startswith("bill-")}
    return bool(waiting - {r["key"] for r in mailreceipts.entries(store.root)})


# saying it

def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _thing(wait: dict) -> str:
    """"kettle" as "the kettle", and "my deposit" as "your deposit"."""
    what = re.sub(r"(?i)^(?:(?:the |a |my |your )?(?:refund|money(?: back)?|answer|reply)"
                  r"(?: (?:of|for|on|about|to|from) |$)|about )", "", wait["what"].strip())
    what = re.sub(r"(?i)^my\b", "your", what)
    if not what:
        return ""
    if re.match(r"(?i)(?:the|your|an?|his|her|their|our|two|three|\d+)\b", what):
        return what[:1].lower() + what[1:]
    return what if wait["kind"] != "refund" and re.match(r"(?i)(?:if|whether|when|how|what|why|where)\b", what) \
        else f"the {what}"


def _about(wait: dict, word: str = "") -> str:
    """" your enquiry", or " about the boiler"."""
    thing = _thing(wait)
    if re.match(r"(?i)(?:the|your) (?:\w+ )?(?:enquiry|inquiry|e-?mail|message|question|request|letter)\b", thing):
        thing = re.sub(r"(?i)^the ", "your ", thing)
        return f" {word} {thing}" if word else f" {thing}"
    return f" about {thing}" if thing else ""


def _sum(wait: dict) -> str:
    return errands._money(wait["amount"], wait["currency"])


def _money_for(wait: dict, amount: float) -> str:
    thing, money = _thing(wait), _sum(wait)
    part = wait["amount"] is not None and abs(amount - wait["amount"]) >= 0.005
    text = f"the money for {thing}" if thing else "the money you're waiting for"
    return f"all of {text} (you expected {money})" if part else text


def still(wait: dict) -> str:
    """"Example Shop still hasn't refunded the kettle (EUR 18.40)"."""
    who, thing, money = _cap(wait["who"]), _thing(wait), _sum(wait)
    if wait["kind"] == "refund":
        return f"{who} still hasn't refunded {thing or 'you'}" + (f" ({money})" if money else "")
    if wait["kind"] == "answer":
        return f"{who} still hasn't answered{_about(wait)}"
    return f"Still nothing from {wait['who']}" + (f" about {thing}" if thing else "") + (f" ({money})" if money else "")


def digest_lines(store: Store, today: date) -> list[str]:
    """What is late, for the Sunday digest."""
    out, reminders = _left_out(store), _reminders(store)
    lines = []
    for w in _oldest([w for w in _state(store)["waits"] if w["state"] == "open" and w["kind"] != "cancellation"]):
        last = due(w, reminders)
        if w["id"] not in out and last and last < today:
            lines.append(f"{still(w)}, expected by {last.day} {last:%b}")
    return lines[:LINES] + ([f"and {len(lines) - LINES} more"] if len(lines) > LINES else [])


# the chat's tools

def _shown(wait: dict) -> bool:
    """A cancellation is only watched: it is a loose end once they charged again."""
    return wait["kind"] != "cancellation" or bool(wait.get("charge"))


def _row(wait: dict, reminders: dict[str, dict]) -> dict:
    last = due(wait, reminders) if wait["kind"] != "cancellation" else None
    first = wait["state"] == "open" and not wait["by"] and wait["reminder"] and _begins(wait, reminders) is None
    charge = wait.get("charge")
    row = {"id": wait["id"], "kind": wait["kind"], "from": wait["who"], "what": wait["what"], "amount": _sum(wait),
           "expected_by": last.isoformat() if last else "", "nobody_said_how_long": wait["guessed"] and bool(last),
           "since": wait["since"][:10],
           "starts_when": "the owner has handed it in and says so (a reminder asks them)" if first else "",
           "late": bool(wait["late"]) and wait["state"] == "open", "reference": ", ".join(wait["refs"]),
           "charged_after_cancelling": f"{charge['money']} on {charge['day']}" if charge else "",
           "state": wait["state"] if wait["state"] != "open" else "", "because": wait["because"],
           "closed": wait["closed"][:10]}
    return {k: v for k, v in row.items() if v not in ("", None, False)}


def listed(store: Store, everything: bool = False) -> list[dict]:
    """What the owner is waiting for, the longest wait first; with everything, what came or was dropped too."""
    reminders = _reminders(store)
    return [_row(w, reminders) for w in _oldest(_state(store)["waits"])
            if _shown(w) and (everything or w["state"] == "open")]


def described(store: Store, wait: dict) -> dict:
    return _row(wait, _reminders(store))


WORDS = {"refund": "refund money cash back paid", "answer": "answer reply enquiry email",
         "cancellation": "charge cancelled", "other": ""}


def _pick(waits: list[dict], which: str, now: datetime) -> dict:
    """The wait the owner means by a few words, or the one they were just asked about."""
    from .said import words

    which = which.strip()
    if found := [w for w in waits if w["id"] == which]:
        return found[0]
    if not waits:
        raise FilingError("nothing is being waited for")
    if which:
        want = words(which)
        have = [(len(want & words(f"{w['who']} {w['what']}")) * 3 + 4 * mailreceipts._alike(w["who"], which)
                 + len(want & words(WORDS[w["kind"]])), w) for w in waits]
        most = max(n for n, _ in have)
        found = [w for n, w in have if n == most] if most else []
    else:
        asked = [w for w in waits if (at := w["closed"] or w["late"] or (w.get("charge") or {}).get("told"))
                 and at >= _iso(now - NEXT_QUESTION)]
        newest = max((w["closed"] or w["late"] or w["charge"]["told"] for w in asked), default="")
        found = [w for w in asked if newest and newest == (w["closed"] or w["late"] or w["charge"]["told"])] or waits
    if len(found) == 1:
        return found[0]
    raise FilingError(("more than one fits: ask the owner which, in one line" if found else f"nothing fits {which!r}")
                      + ". There is: " + "; ".join(f"{w['id']} ({_name(w)})" for w in found or waits))


def _name(wait: dict) -> str:
    return ", ".join(p for p in (wait["who"], wait["what"] or wait["kind"], _sum(wait)) if p)


def mark(store: Store, which: str = "", state: str = "came", now: datetime | None = None) -> dict:
    """The owner's word on one: it came, it can be dropped, or it is open after all."""
    if state not in ("came", "dropped", "open"):
        raise FilingError("state is one of: came, dropped, open")
    now = now or datetime.now()
    with store.locked():
        data = _state(store)
        waits = [w for w in data["waits"] if (w["state"] != "open") == (state == "open")
                 and (_shown(w) or w["id"] == which.strip())]
        wait = _pick(waits, which, now)
        if state == "open":
            wait.update(state="open", closed="", because="", tell={})
        else:
            _close(wait, state, "you said so", now)
        _keep(store, data, f"{_name(wait)}: {state}")
        if state != "open":
            suggestions.close_about(store, lambda i: i.get("action") in (CHASE, MATCH)
                                    and (i.get("data") or {}).get("id") == wait["id"], now)
    return {"what": _name(wait), "state": state}


# a yes

def _by_id(store: Store, item: dict) -> dict | None:
    ident = (item.get("data") or {}).get("id")
    return next((w for w in _state(store)["waits"] if w["id"] == ident and w["state"] == "open"), None)


def _matched(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    if _by_id(store, item) is None:
        return {"done": "That was closed already."}
    _change(store, item["data"]["id"], "Came: what you were waiting for",
            lambda w: _close(w, "came", str(item["data"].get("because") or "you said so"), now))
    return {"done": "It is off the list."}


def _chase(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    """Goes after it: an errand on the company's website, or an email to a person, which the owner sees before it goes."""
    from .errand_runner import chat

    wait = _by_id(store, item)
    if wait is None:
        return {"done": "Nothing was started: it has come, or was dropped. Tell the owner so in one line."}
    ask, more = _wish(wait)
    website = wait["kind"] in ("refund", "cancellation") and not wait["email"] or bool(wait["site"])
    if not website or not offers.available():
        to = f" to {wait['email']}" if wait["email"] else ""
        return {"write": f"Write a short, friendly email{to} for the owner now: {ask}. {more} Give it to send_email, which "
                         "posts it here and asks before it goes: as an answer (mail_id) when there is an email of theirs to "
                         "answer. Without an address, write it in the chat and ask for one. Nothing was sent yet."}
    try:
        started = chat.start(store, ask, "\n\n".join(p for p in (more, HOW, _earlier(store, wait)) if p),
                             f"https://{wait['site']}/" if wait["site"] else "", launcher=launch, now=now,
                             name=f"{wait['who'][:30]} chase", after={"loose_end": wait["id"]})
    except chat.ErrandError as exc:  # three are running: the question stays open
        raise FilingError(str(exc)) from None
    return {"errand": started["name"], "say": started["say"]}


HOW = ("Use only the company's own official website, never an address from an email. Look first whether their site "
       "already shows it as done (the order, the account). If not, ask them through the site: a form, a chat, a contact "
       "page. Ask me before anything is sent. Don't pay for anything or open a dispute with a bank or a court. When they "
       "give a day by which it will be done or answered, say so with awaits when you finish.")


def _wish(wait: dict) -> tuple[str, str]:
    """What to ask for, and what helps to find it."""
    thing, money = re.sub(r"^your\b", "my", _thing(wait)), _sum(wait)
    since = date.fromisoformat(wait["since"][:10])
    on = f"{since.day} {since:%B %Y}"
    if charge := wait.get("charge"):
        ask = f"Ask {wait['who']} to pay back {charge['money']}, taken on {charge['day']} after I cancelled on {on}, and " \
              "to make sure it stays cancelled"
    elif wait["kind"] == "refund":
        ask = f"Ask {wait['who']} where my refund is" + (f" for {thing}" if thing else "") \
            + (f", {money}" if money else "")
    elif wait["kind"] == "answer":
        about = re.sub(r"\byour\b", "my", _about(wait, "to"))
        ask = f"Ask {wait['who']} again for an answer{about}, first asked on {on}"
    else:
        ask = f"Ask {wait['who']} how it stands" + (f" with {thing}" if thing else "")
    more = [f"I've been waiting since {on}."]
    if wait["refs"]:
        more.append(f"Order or reference numbers (dashes left out): {', '.join(wait['refs'])}.")
    return ask, " ".join(more)


def _earlier(store: Store, wait: dict) -> str:
    """How the errand it comes from ended."""
    from .errand_runner import RESULT, errands_root, read_json

    if not wait["errand"]:
        return ""
    result = read_json(errands_root(store.root) / wait["errand"] / RESULT, {}) or {}
    said = f"An earlier errand arranged this: {result['summary']}" if result.get("summary") else ""
    return "\n".join(p for p in (said, str(result.get("details") or "")[:1500]) if p)


suggestions.register(CHASE, _chase)
suggestions.register(MATCH, _matched)


# !forget

def without(now: str, was: str, since: Callable[[object], bool]) -> str:
    """The file without what was added in a forgotten stretch. Waits from before it keep how they stand, so nothing that
    was closed or said comes back, but lose what was learnt about them then."""
    import json

    state = json.loads(now)
    old = {w.get("id"): w for w in (json.loads(was) if was else {}).get("waits", [])}
    kept = []
    for w in state.get("waits", []):
        if since(w.get("created")):
            continue
        if before := old.get(w.get("id")):
            stands = {k: w[k] for k in ("state", "closed", "late", "seen", "looked", "doubts") if k in w}
            w = {**before, **stands, "tell": {}, "doubt": {}, "because": "" if since(w.get("closed")) else w["because"]}
        kept.append(w)
    return json.dumps({**state, "waits": kept}, indent=2, ensure_ascii=False) + "\n"


def summary(store: Store) -> str:
    """For the command line."""
    rows = listed(store)
    if not rows:
        return "Nothing is being waited for."
    return f"Waiting for {plural(len(rows), 'thing')}:\n" + "\n".join(
        f"  {r['id']}  {r['from']}: {r.get('what') or r['kind']}" + (f", {r['amount']}" if r.get("amount") else "")
        + (f", by {r['expected_by']}" if r.get("expected_by") else ", once you've handed it in" if r.get("starts_when")
           else "") for r in rows)
