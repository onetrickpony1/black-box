"""Whether nothing at all is open, so that a brief may say so: "Nothing on today, and nothing open: no bills, nothing
waiting, nothing to do."

That is a promise, so it is only made when everything behind it was read just now and is empty. Anything open, however long
ago it was told, and anything that couldn't be read, isn't there or wasn't looked at yet, and the brief says "Nothing on
today" as it always did.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from . import travel
from .config import load_config
from .schedule import Schedule
from .store import Store

log = logging.getLogger(__name__)

MAIL_READ = timedelta(hours=2)  # each account within this


def nothing_open(store: Store, schedule: Schedule, now: datetime) -> bool:
    cfg = load_config()
    if not cfg.calendar_ics and not cfg.calendar_connector:
        return False  # "nothing on" is as much as can be said
    for look in (_mail, _bills, _waits, _todo, _parcels, _dates, _questions):
        try:
            if why := look(store, schedule, now):
                log.info("not all clear: %s", why)
                return False
        except Exception as exc:  # noqa: BLE001 - what can't be read isn't clear
            log.info("not all clear: %s couldn't be looked at (%s)", look.__name__, type(exc).__name__)
            return False
    return True


# each gives what is open, or ""

def _mail(store: Store, schedule: Schedule, now: datetime) -> str:
    from . import loose_ends, mail

    accounts = mail.load_accounts()
    if not accounts:
        return "there is no mail to know bills and answers from"
    state = json.loads(mail.state_path().read_text(encoding="utf-8"))
    for a in accounts:
        mine = state["accounts"][a.address]
        checked = datetime.fromisoformat(mine["checked"]).replace(tzinfo=None)
        if mine.get("ok") is not True or now - checked > MAIL_READ:
            return "mail that couldn't be read"
    if mail.waiting_for_sorting(store.root, now) or loose_ends._unread_receipts(store):
        return "mail that wasn't read yet"
    if mail.awaiting_reply(store.root, now):
        return "an email waiting for an answer"
    for r in mail.recent(store.root, now, mail.FOLLOW_UP_DAYS):  # whether these were answered can't be seen
        if not r.get("backfill") and not str(r.get("thread", "")).isdigit() and r["id"] not in state.get("answered", {}) \
                and mail.facts([r], "reply_needed"):
            return "an email that may be waiting for an answer"
    return ""


def _bills(store: Store, schedule: Schedule, now: datetime) -> str:
    from . import bills, mailreceipts

    return "a bill" if bills.groups(store) else "an email about a bill" if bills._todo(store, now, mailreceipts.LIVE_DAYS) else ""


def _waits(store: Store, schedule: Schedule, now: datetime) -> str:
    from . import checks, loose_ends

    return "something they wait for" if loose_ends.listed(store) else \
        "something that is being checked for" if checks._on(checks._load(store, strict=True)) else ""


def _todo(store: Store, schedule: Schedule, now: datetime) -> str:
    from . import lists

    today = travel.local(now, schedule.owner_zone(now)).date()
    if any(r.get("until_done") or r.get("asked") or schedule.local_when(r, now).date() <= today
           for r in schedule.reminders(strict=True)):
        return "a reminder"
    path = lists._find(store, "to do")
    return "the to-do list" if path and any(not i.done for i in lists._read(path)[2]) else ""


def _parcels(store: Store, schedule: Schedule, now: datetime) -> str:
    from . import errands

    return "a parcel" if any(p.get("status") != "delivered" for p in errands._current(
        errands._parcels_state(store.root)["parcels"], now.date())) else ""


def _dates(store: Store, schedule: Schedule, now: datetime) -> str:
    """A bill filed with its last day, or something else that comes this week."""
    from . import brief, errands

    errands._subs_state(store.root)  # brief.coming goes on without it when it is broken
    today = travel.local(now, schedule.owner_zone(now)).date()
    return "a day that is coming" if any((c.when - today).days <= 7 or c.key.split(":")[-2:-1] == ["due"] or c.key.startswith(
        "return:") for c in brief.coming(store, today)) else ""


def _questions(store: Store, schedule: Schedule, now: datetime) -> str:
    from . import suggestions
    from .errand_runner import chat

    if any(suggestions.is_open(i, now) for i in suggestions._load(store, strict=True)):
        return "a question"
    return "an errand" if chat.running(store.root) else ""
