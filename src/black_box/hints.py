"""Takes a hint: an offer that keeps getting the same answer isn't made again and again.

After the third no in a row to one kind of offer, or the fifth without a yes, black-box stops offering it and says so
once. After the third yes in a row to calendar entries or reminders of one kind, it asks once whether to just do them from
now on. Offers sent together count as one, so "no" to three things at once isn't three hints, and a no that became an
"actually yes" was never a no.

What was learned is a line in ``rules.md``, where the owner's other rules are, and holds only while that line is there:
taking it out ("offer those again", "ask me first again") is `drop_rule`, or deleting the line by hand. ``hints.json`` in the
data folder has when each was learned and from when answers count again.

Bills, failed deliveries, trials turning paid and anything else about money or that has to be dealt with never goes quiet. Only
calendar entries and reminders are ever done without a question.

The calendar can only be reached by the chat's Claude, so an event is handed to it: `wrong-number notify --wake` posts a
line and gives that Claude a turn (the one it would have had for the owner's yes), and the hook in posted.py tells it which
one to put in. When it hasn't after HAND_WAIT, the owner is asked as before.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path

from . import suggestions
from .store import FilingError, Store

log = logging.getLogger(__name__)

FILE = "hints.json"
ACTION = "just_do_it"
NOES, UNANSWERED, YESES = 3, 5, 3
SEEN_FOR = timedelta(hours=6)  # one that ran out sooner may never have been read: it says nothing
FRESH = timedelta(days=1)  # an old run of answers isn't news
DWELL = timedelta(minutes=10)  # after a no: "actually yes" often comes right after it
SETTLE = timedelta(minutes=2)  # after a yes: the chat is still busy with it
HOURS = (9, 21)  # on the owner's clock, for what isn't an answer to something they just said
HAND_WAIT = timedelta(minutes=30)
NOTIFIED = "[notification]"  # how wrong-number marks what a program, and not the owner, gives the chat's Claude

MATTERS = re.compile(r"""(?ix) \b(?: pay(?:s|ing|ment\w*)? | paid | unpaid | bills? | billing | invoices? | owed? | debts? | debit
    | collect(?:or|ion)s? | overdue | fees? | fines? | tax(?:es)? | rent | mortgage | insurance | premium | deposits? | refunds?
    | charge[ds]? | costs? | price | renew\w* | subscriptions? | trials? | cancel\w* | bank | failed | missed | redeliver\w*
    | return\ to\ sender | passport | visa | permit | court | eur | usd | gbp | factu\w+ | betaal\w* | betal\w* | rekening | incasso | aanmaning
    | huur | boete | belasting\w* | verzekering\w* | proef\w* ) \b | [€$£] | \b\d+[.,]\d\d\b(?!\s*(?:am|pm)) """)

# kinds of events, by their title: (name, what it is recognised by, what it is called)
EVENTS = (
    ("delivery", re.compile(r"(?i)\b(?:deliver\w*|parcels?|courier|bezorg\w*|levering)\b"), "delivery slots"),
    ("appointment", re.compile(r"(?i)\b(?:appointments?|dentist|doctor|gp|physio\w*|clinic|hospital|check-?up|haircut|barber|"
                               r"hairdresser|optician|therap\w+|hygienist|afspraak|tandarts|huisarts|fysio\w*|kapper)\b"),
     "appointments"),
    ("table", re.compile(r"(?i)\b(?:table|dinner|lunch|brunch|restaurant|bistro)\b"), "restaurant tables"),
    ("show", re.compile(r"(?i)\b(?:concert|cinema|film|movie|theatre|theater|show|gig|festival|exhibition|museum)\b"),
     "concerts and shows"),
    ("online", re.compile(r"(?i)\b(?:webinar|online|livestream|info(?:rmation)? session|open day|workshop)\b"),
     "webinars and workshops"),
)


# what kind an offer is

def _sender(item: dict) -> str:
    """Who the email was from. Anybody can write that name, and it goes into rules.md: letters and digits, a few words."""
    name = " ".join(re.sub(r"[^\w&'@. -]", " ", str((item.get("data") or {}).get("from") or "")).split()[:4])
    return name[:30].strip(" .-'")


def _event(item: dict) -> tuple[str, str]:
    """An event's kind and what that is called, ("", "") when nothing tells it from others."""
    title = str((item.get("data") or {}).get("title") or "")
    for name, pattern, called in EVENTS:
        if pattern.search(title):
            return name, called
    sender = _sender(item)
    return (f"from {sender.casefold()}", f"things from {sender}") if sender else ("", "")


def quiet_kind(item: dict) -> tuple[str, str]:
    """(the kind, what is no longer offered), for an offer that may go quiet; ("", "") for one that never does."""
    action, key = item.get("action"), str(item.get("key") or "")
    if action == "start_errand":  # its news is still told, only the question goes
        return ("check-in", "check you in for flights") if key.startswith("errand|check-in|") else (
            "move", "move deliveries that come while you're away") if key.startswith("errand|away|") else ("", "")
    if action not in ("add_calendar_event", "add_reminder") or MATTERS.search(
            f"{item.get('text')} {' '.join(str(v) for v in (item.get('data') or {}).values())}"):
        return "", ""
    if action == "add_calendar_event":
        kind, called = _event(item)
        return (f"event {kind}", f"put {called} in your calendar") if kind else ("", "")
    sender = _sender(item)
    return (f"deadline from {sender.casefold()}", f"remind you of deadlines from {sender}") if sender else ("", "")


def auto_kind(item: dict) -> tuple[str, str]:
    """(the kind, what could be done without asking), for what is harmless and easily undone."""
    if item.get("action") == "add_calendar_event":
        kind, called = _event(item)
        return (f"event {kind}", called) if kind else ("", "")
    if item.get("action") == "add_reminder" and (item.get("data") or {}).get("due"):
        return "deadline", "deadlines"
    return "", ""


def _quiet_rule(what: str) -> str:
    what = what.replace("your calendar", "the calendar").replace(" you're", " they're").replace(" you ", " the owner ")
    return f"black-box no longer offers to {what}"


def _auto_rule(kind: str, called: str) -> str:
    return "black-box sets reminders for deadlines in emails without asking, and says so" if kind == "deadline" else \
        f"black-box puts {called} from emails in the calendar without asking, and says so"


# what was learned

def _state(store: Store) -> dict:
    from .errands import _load

    state = _load(store.root / FILE, {})
    for part in ("quiet", "auto", "since", "asked"):
        if not isinstance(state.get(part), dict):
            state[part] = {}
    return state


def _save(store: Store, state: dict, message: str) -> None:
    from .errands import _save as write

    write(store.root / FILE, state)
    store.commit(message)


def _rules(store: Store) -> str:
    try:
        return (store.root / "rules.md").read_text(encoding="utf-8", errors="replace").casefold()
    except OSError:
        return ""


def _holds(state: dict, part: str, kind: str, rules: str) -> bool:
    mine = state[part].get(kind)
    return bool(isinstance(mine, dict) and mine.get("rule") and str(mine["rule"]).casefold() in rules)


def taken(store: Store, item: dict) -> str:
    """For an offer about to be made: "quiet" when its kind isn't offered any more, "auto" when it is just done, else ""."""
    try:
        state, rules = _state(store), _rules(store)
    except FilingError as exc:
        log.warning("what was learned from answers can't be read: %s", exc)
        return ""
    if _holds(state, "quiet", quiet_kind(item)[0], rules):
        return "quiet"
    return "auto" if _holds(state, "auto", auto_kind(item)[0], rules) else ""


def _taken_back(store: Store, now: datetime) -> None:
    """The owner took a rule out: answers count again from here."""
    with store.locked():
        state, rules = _state(store), _rules(store)
        gone = [(part, kind) for part in ("quiet", "auto") for kind in state[part] if not _holds(state, part, kind, rules)]
        for part, kind in gone:
            del state[part][kind]
            state["since"][kind] = suggestions._iso(now)
        if gone:
            _save(store, state, "Asks as before again")


# hearing the hint

def _answers(items: list[dict], kind_of: Callable[[dict], tuple[str, str]], since: dict, now: datetime
             ) -> dict[str, tuple[str, list[tuple[str, str]]]]:
    """For each kind, what it is called and how its offers ended, newest first, as (when, "yes", "no" or "unanswered").
    What went out together and got the same answer is one."""
    found: dict[str, tuple[str, list]] = {}
    for i in items:
        kind, called = kind_of(i)
        sent, end = str(i.get("pushed") or ""), str(i.get("answered") or "")
        if not kind or not sent or i.get("auto"):
            continue
        how = {"accepted": "yes", "declined": "no"}.get(str(i.get("state")), "")
        if i.get("state") == "open" and str(i.get("expires") or "") <= suggestions._iso(now):
            how, end = "unanswered", str(i.get("expires"))
            if suggestions._parse(end) - (suggestions._parse(sent) or now) < SEEN_FOR:
                continue
        if how and end > str(since.get(kind) or ""):
            found.setdefault(kind, (called, []))[1].append((sent, end, how))
    out = {}
    for kind, (called, rows) in found.items():
        single, last = [], {}
        for sent, end, how in sorted(rows):
            at = suggestions._parse(sent)
            if at and how in last and at - last[how] <= suggestions.TOGETHER:
                last[how] = at
                continue
            last[how] = at or now
            single.append((end, how))
        out[kind] = called, sorted(single, reverse=True)
    return out


def _run(answers: list[tuple[str, str]], *hows: str) -> list[str]:
    """The newest answers up to the first that isn't one of these."""
    out = []
    for _, how in answers:
        if how not in hows:
            break
        out.append(how)
    return out


def _stop_offering(store: Store, items: list[dict], now: datetime, send: Callable[[str], bool]) -> bool:
    state, rules = _state(store), _rules(store)
    for kind, (what, answers) in _answers(items, quiet_kind, state["since"], now).items():
        run = _run(answers, "no", "unanswered")
        noes = run.count("no")
        if _holds(state, "quiet", kind, rules) or noes < NOES and len(run) < UNANSWERED:
            continue
        ago = now - (suggestions._parse(answers[0][0]) or now)
        if ago > FRESH or answers[0][1] == "no" and ago < DWELL or answers[0][1] != "no" and not _by_day(store, now):
            continue
        why = f"you've passed on the last {_count(noes)}" if noes >= NOES else f"the last {_count(len(run))} got no answer" \
            if not noes else f"the last {_count(len(run))} came to nothing"
        still = {"check-in": " I'll still say when check-in opens.", "move": " I'll still say when one is due."}.get(kind, "")
        if not send(f"I'll stop offering to {what}: {why}.{still} \"Offer those again\" brings them back."):
            return False
        _learn(store, "quiet", kind, _quiet_rule(what), now)
        return True
    return False


def _offer_to_just_do(store: Store, items: list[dict], now: datetime, send: Callable[[str], bool]) -> bool:
    """A question of its own, once: put into the next offer, a no could mean either."""
    state = _state(store)
    waiting = [i for i in items if suggestions.is_open(i, now) and i.get("pushed")]
    if any(i.get("action") == "errand" or str(i["pushed"]) >= suggestions._iso(now - suggestions.TOGETHER) for i in waiting):
        return False  # a bare yes has to be about this
    for kind, (called, answers) in _answers(items, auto_kind, state["since"], now).items():
        ago = now - (suggestions._parse(answers[0][0]) or now)
        if kind in state["asked"] or len(_run(answers, "yes")) < YESES or not SETTLE <= ago <= FRESH:
            continue
        what = "📌 You've said yes to the last three reminders for deadlines. Shall I just set those" if kind == "deadline" else \
            f"📅 You've said yes to the last three {called}. Shall I just put those in your calendar"
        text = f"{what} from now on, and tell you? (yes / no)"
        item = suggestions.add(store, ACTION, text, {"kind": kind, "called": called}, f"hint|{kind}", now, source="hint")
        if item and not suggestions.push_new(store, send, now, only=item["id"]):
            suggestions.withdraw(store, item["id"])
            return False
        with store.locked():
            state = _state(store)
            state["asked"][kind] = suggestions._iso(now)
            _save(store, state, "Asked whether to just do it from now on")
        return bool(item)
    return False


def _count(n: int) -> str:
    return {3: "three", 4: "four", 5: "five", 6: "six", 7: "seven"}.get(n, str(n))


def _by_day(store: Store, now: datetime) -> bool:
    return HOURS[0] <= suggestions._owner_now(store, now).hour < HOURS[1]


def _learn(store: Store, part: str, kind: str, rule: str, now: datetime) -> None:
    with store.locked():
        state = _state(store)
        if rule.casefold() not in _rules(store):
            store.add_rule(rule)
        state[part][kind] = {"rule": rule, "at": suggestions._iso(now)}
        _save(store, state, f"Learned: {rule[:60]}")


def _agreed(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    """The yes to "shall I just do those from now on?"."""
    data = item.get("data") or {}
    _learn(store, "auto", str(data.get("kind")), _auto_rule(str(data.get("kind")), str(data.get("called"))), now)
    return {"done": "From now on these are done without asking, and told each time.",
            "say": "OK, from now on I'll just do it and tell you. \"Ask me first again\" stops that."}


suggestions.register(ACTION, _agreed)
suggestions.AGAIN.add(ACTION)


def answered(store: Store, item: dict, yes: bool, now: datetime) -> dict:
    """After an answer: a yes to what had just gone quiet ("no", then "actually yes") takes that back."""
    kind = quiet_kind(item)[0]
    if not yes or not kind:
        return {}
    try:
        with store.locked():
            state = _state(store)
            if not _holds(state, "quiet", kind, _rules(store)):
                return {}
            store.drop_rule(str(state["quiet"][kind]["rule"]))
            _taken_back(store, now)
    except FilingError as exc:  # the yes itself went through
        log.warning("a rule learned from answers couldn't be taken out: %s", exc)
        return {}
    return {"also_say": "And I'll keep offering those."}


# doing it without a question

def remind_now(store: Store, made: list[dict], now: datetime) -> list[dict]:
    """The reminders among new offers that need no question are set right away; what to tell is kept with each. Returns the
    offers that are left."""
    for item in [i for i in made if i.get("state") == "auto" and i.get("action") == "add_reminder"]:
        data = item["data"]
        here = suggestions._owner_now(store, now)
        when = suggestions.deadline_reminder(str(data.get("due", "")), here)
        try:
            suggestions.ACTIONS["add_reminder"](store, item, now, False)
            on = suggestions.when_text(suggestions._iso(when), here)
            end = {"state": "accepted", "untold": f"I'll remind you {'' if on.startswith(('today', 'tomorrow')) else 'on '}{on}."}
        except FilingError:
            end = {"state": "closed"}
        _mark(store, [item["id"]], now, answered=suggestions._iso(now), **end)
    return [i for i in made if i.get("state") == "open"]


def _mark(store: Store, ids: Iterable[str], now: datetime, drop: tuple[str, ...] = (), **new: object) -> None:
    ids = set(ids)
    with store.locked():
        items = suggestions._load(store, strict=True)
        for i in items:
            if i["id"] in ids:
                i.update(new)
                for key in drop:
                    i.pop(key, None)
        suggestions._save(store, items, "Kept up what is done without asking")


def along(store: Store, mail_ids: Iterable[str], send: Callable[[str], bool], now: datetime) -> Callable[[str], bool]:
    """`send`, for the message about these emails: a reminder set because of one of them is told in it."""
    try:
        sources = {f"mail:{i}" for i in mail_ids}
        mine = [i for i in suggestions._load(store) if i.get("untold") and i.get("source") in sources]
    except Exception:  # noqa: BLE001 - the mail matters more
        log.exception("what was set couldn't be told with its email")
        mine = []
    if not mine:
        return send

    def told(text: str) -> bool:
        if not send("\n\n".join([text, *(f"📌 {_about(i, len(mine))}{i['untold']}" for i in mine)])):
            return False
        _mark(store, [i["id"] for i in mine], now, drop=("untold",))
        return True

    return told


def _about(item: dict, several: int = 2) -> str:
    return f"{suggestions._deadline_text(item.get('data') or {})}. " if several > 1 else ""


def put_in(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    """An event that goes in without a question, as a plan: checked for clashes, and "take that out" undoes it."""
    from .plans import plan

    data = item.get("data") or {}
    out = plan(store, str(data.get("title") or ""), str(data.get("start") or ""), str(data.get("end") or ""),
               str(data.get("where") or ""), calendar_tool=have_calendar, now=now)
    out["say"] = str(out["say"]).replace("In your calendar: ", "📅 Added: ", 1)
    return out


def wake(text: str) -> bool:
    """Posts a line in the owner's chat and gives its Claude a turn. False when that didn't work."""
    from .schedule import CHAT

    exe = shutil.which("wrong-number") or str(Path.home() / ".local" / "bin" / "wrong-number")
    try:
        return subprocess.run([exe, "notify", "--chat", CHAT, "--wake", text], capture_output=True, text=True, check=False,
                              timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def handed(root: Path, prompt: str) -> str:
    """For the hook in the chat, when a program and not the owner wrote: the events that are to go in without a question."""
    if not prompt.startswith(NOTIFIED):
        return ""
    ids = [i["id"] for i in suggestions._load(Store(root)) if i.get("state") == "auto" and i.get("handed")]
    if not ids:
        return ""
    return ("<for-the-calendar>\nThis is black-box, not the owner. They agreed that events like these go in without a question. For each "
            "id, call answer_suggestion with yes=true and do what it says. Then your whole reply is what each `say` gives, one "
            f"line each: {', '.join(ids)}\n</for-the-calendar>")


def _hand_over(store: Store, items: list[dict], later: set[str], now: datetime, send: Callable[[str], bool]) -> bool:
    from . import posted

    mine = [i for i in items if i.get("state") == "auto" and i.get("action") == "add_calendar_event"]
    if over := [i["id"] for i in mine if str(i.get("expires") or "") <= suggestions._iso(now)]:
        _mark(store, over, now, state="closed", answered=suggestions._iso(now))
    mine = [i for i in mine if i["id"] not in over and i.get("source") not in later]
    stuck = [i for i in mine if i.get("handed") and str(i["handed"]) <= suggestions._iso(now - HAND_WAIT)]
    new = [i for i in mine if not i.get("handed")]
    if new:
        if not posted.installed(store.root):
            stuck += new
        else:
            _mark(store, [i["id"] for i in new], now, handed=suggestions._iso(now))  # first: the chat may be quicker than this
            if wake("📅 For your calendar:" if len(new) == 1 else f"📅 {len(new)} for your calendar:"):
                return True
            stuck += new
    for i in stuck:  # asked, as before
        _mark(store, [i["id"]], now, drop=("auto", "handed"), state="open")
        if not suggestions.push_new(store, send, now, only=i["id"]):
            break
    return bool(stuck)


def _tell(store: Store, items: list[dict], later: set[str], now: datetime, send: Callable[[str], bool]) -> bool:
    mine = [i for i in items if i.get("untold") and i.get("source") not in later]
    if not mine or not send("\n".join(f"📌 {_about(i)}{i['untold']}" for i in mine)):
        return False
    _mark(store, [i["id"] for i in mine], now, drop=("untold",))
    return True


def tick(store: Store, send: Callable[[str], bool], now: datetime) -> list[str]:
    """Every minute, after the mail: does what needs no question, and takes the hints. Returns what it did, for the log.
    At most one lesson at a time."""
    items = suggestions._load(store)
    if not items and not (store.root / FILE).exists():
        return []
    done = []
    if any(i.get("untold") or i.get("state") == "auto" for i in items):
        from .mail import _pending

        groups, waiting, _ = _pending(store, now)
        later = {f"mail:{i}" for i in [*waiting, *(r["id"] for g in groups for r in g)]}  # its email is told first
        if _tell(store, items, later, now, send):
            done.append("told what was set")
        if _hand_over(store, items, later, now, send):
            done.append("events for the calendar")
        if done:
            return done  # one thing at a time in the chat
    if (store.root / FILE).exists():
        _taken_back(store, now)
    return ["took a hint"] if _stop_offering(store, items, now, send) or _offer_to_just_do(store, items, now, send) else []
