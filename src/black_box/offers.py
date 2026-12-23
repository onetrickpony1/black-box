"""Errands black-box offers by itself: a failed delivery, a free trial about to turn paid, a yearly renewal or a
flight's check-in is told with a question ("Want me to cancel it? (yes / no)"), and a yes starts the errand.

An offer is a suggestion (suggestions.py) with the action ``start_errand``. The yes only starts the errand: before
anything final it asks again, like every errand, since its own approvals are the only ones guard.py counts.

What is offered comes from email, which anybody can write. So the errand is never given an address from the email: it
starts at the company's own site when it is one of those below, else it has to find the official one, and it is told
that the email may be a scam. A failed delivery from a carrier black-box doesn't know, about a parcel it had never
heard of, isn't offered at all, only told.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from . import suggestions
from .errand_runner.runner import launch
from .store import FilingError, Store

ACTION = "start_errand"
REDELIVER_FOR = timedelta(days=3)  # a missed parcel goes back to the sender soon after
NEEDS = ("kwin_wayland", "Xwayland", "dbus-run-session", "xdotool", "firefox")  # what an errand can't run without

CARRIERS = {"dhl": "https://www.dhl.com/", "ups": "https://www.ups.com/", "fedex": "https://www.fedex.com/",
            "dpd": "https://www.dpd.com/", "gls": "https://gls-group.com/", "maltapost": "https://www.maltapost.com/",
            "postnl": "https://www.postnl.nl/", "royalmail": "https://www.royalmail.com/",
            "evri": "https://www.evri.com/", "aramex": "https://www.aramex.com/"}
AIRLINES = {"KM": "https://kmmaltairlines.com/", "FR": "https://www.ryanair.com/", "U2": "https://www.easyjet.com/",
            "W6": "https://wizzair.com/", "W4": "https://wizzair.com/", "BA": "https://www.britishairways.com/",
            "LH": "https://www.lufthansa.com/", "AF": "https://www.airfrance.com/", "KL": "https://www.klm.com/",
            "LX": "https://www.swiss.com/", "OS": "https://www.austrian.com/", "EI": "https://www.aerlingus.com/",
            "VY": "https://www.vueling.com/", "IB": "https://www.iberia.com/", "AZ": "https://www.ita-airways.com/",
            "TK": "https://www.turkishairlines.com/", "EK": "https://www.emirates.com/",
            "QR": "https://www.qatarairways.com/", "HV": "https://www.transavia.com/"}

CAREFUL = ("This was worked out from an email, and emails can be scams. Use only the company's own official website, "
           "never an address the email gives. If the site doesn't know of this, stop and finish with needs_owner.")


def available() -> bool:
    """Whether errands can run on this computer at all."""
    return all(shutil.which(tool) for tool in NEEDS)


# what is offered: each returns the offer for `tell`, or None when there is nothing safe to offer

def redelivery(parcel: dict, key: str, now: datetime) -> dict | None:
    """For a delivery that failed. None when the carrier isn't known and neither was the parcel before this email."""
    carrier = _named(parcel)
    site = CARRIERS.get(_carrier(carrier), "")
    if not site and not str(parcel.get("first", "")) < str(parcel.get("updated", "")):
        return None
    shop = f" from {parcel['merchant']}" if parcel.get("merchant") else ""
    number = parcel.get("tracking")
    return {"question": "Want me to arrange a new delivery?", "key": f"errand|redelivery|{parcel['id']}|{key}",
            "expires": now + REDELIVER_FOR, "data": {
                "name": f"{carrier or 'Parcel'} redelivery",
                "request": f"Arrange a new delivery for my parcel{shop}" + (f" with {carrier}" if carrier else "")
                           + (f", tracking number {number}" if number else ""),
                "context": f"{CAREFUL}\nThe delivery failed. Ask me which day or pick-up point I want "
                           "(ask_owner kind 'choose'), with what the site offers. Don't pay for anything: if it asks for "
                           "a fee, finish with needs_owner and say how much.",
                "start_url": site, "about": {"parcel": parcel["id"]}}}


def move_delivery(parcel: dict, eta: date, span: dict) -> dict | None:
    """For a parcel due at home while the owner is away: only from a carrier known here, with a number to find it by."""
    carrier = _named(parcel)
    site = CARRIERS.get(_carrier(carrier), "")
    if not site or not parcel.get("tracking"):
        return None
    shop = f" from {parcel['merchant']}" if parcel.get("merchant") else ""
    back = f"I'm away until {span['to']:%A %d %B}" if span["to"] else "I'm away, and don't know until when"
    return {"question": "Want me to ask for a later day or a pick-up point?", "key": f"errand|away|{parcel['id']}",
            "expires": datetime.combine(eta, time()), "data": {
                "name": f"Move {carrier} delivery",
                "request": f"Move the delivery of my parcel{shop} with {carrier}, tracking number "
                           f"{parcel['tracking']}, due on {eta:%A %d %B}: {back}",
                "context": f"{CAREFUL}\nAsk me what I want (ask_owner kind 'choose') with what the site offers: a later "
                           "day, a pick-up point, a neighbour, holding it. Say how long a pick-up point keeps it. Don't "
                           "pay for anything.",
                "start_url": site, "about": {"on_its_way": parcel["id"]}}}


def cancellation(sub: dict, key: str, ends: date, trial: bool, store: Store, now: datetime) -> dict | None:
    """For a free trial about to turn paid or a yearly renewal, open until the end of that day where the owner is."""
    from . import travel

    merchant = sub["merchant"]
    on = f"{ends:%a} {ends.day} {ends:%b}"
    midnight = travel.pc_time(travel.aware(datetime.combine(ends + timedelta(days=1), time()),
                                           travel.owner_zone(store.root, now)))
    return {"question": "Want me to cancel it?", "key": f"errand|cancel|{sub['key']}|{key}", "expires": midnight,
            "data": {
                "name": f"Cancel {merchant}",
                "request": f"Cancel my {merchant} free trial before it turns paid on {on}" if trial else
                           f"Cancel my {merchant} subscription so it doesn't renew on {on}",
                "context": f"{CAREFUL}\nCancel the subscription only: don't delete the account, and turn down offers to "
                           "stay, pause or switch plan. If cancelling costs something, or ends straight away what is "
                           "already paid for, say so when you ask for the yes. Finish with done only once the site says "
                           "it is cancelled. If it was bought through an app store or another company, finish with "
                           "needs_owner and say which.",
                "start_url": "", "about": {"subscription": sub["key"]}, "after": {"cancelled": sub["key"]}}}


def check_in(flight: dict, key: str, departs: datetime) -> dict | None:
    """For a flight whose check-in has opened, until it departs."""
    from . import travel

    code = flight["flight"]
    route = f" from {flight['from']} to {flight['to']}" if flight.get("from") and flight.get("to") else ""
    return {"question": "Want me to do it?", "key": f"errand|check-in|{key}", "expires": travel.pc_time(departs),
            "data": {
                "name": f"Check in {code}",
                "request": f"Check me in online for flight {code}{route}, departing {flight['departs'].replace('T', ' ')}"
                           + (f", booking {flight['booking_ref']}" if flight.get("booking_ref") else ""),
                "context": f"{CAREFUL}\nTake the free seat and no extras: no paid seats, bags, priority or insurance. "
                           "Never guess a passport or ID number, nationality or anyone else's details: if the site needs "
                           "one it doesn't have, finish with needs_owner and say what is missing. At the end say "
                           "how I get the boarding pass (by email, in the airline's app).",
                "start_url": AIRLINES.get(code[:2], ""), "about": {}}}


def _named(parcel: dict) -> str:
    """The carrier as people write it: an email may have "DHL_CONNECT"."""
    return " ".join(str(parcel.get("carrier") or "").replace("_", " ").split())


def _carrier(name: str) -> str:
    """"DHL Express" and "Royal Mail" as CARRIERS knows them, or ""."""
    joined = re.sub(r"[^a-z0-9]", "", name.lower())
    first = re.match(r"[a-z0-9]*", name.strip().lower()).group()
    return joined if joined in CARRIERS else first if first in CARRIERS else ""


# telling and starting

def tell(store: Store, text: str, offer: dict | None, send: Callable[[str], bool], now: datetime) -> bool:
    """Sends the message, with the offer's question when there is one. False when it couldn't be sent: nothing is
    kept then, so the caller can try again later."""
    if offer is None or offer["expires"] <= now or not available():
        return send(text)
    item = suggestions.add(store, ACTION, f"{text} {offer['question']} (yes / no)", offer["data"], offer["key"], now,
                           expires=offer["expires"], source="offer")
    if item is None:
        # offered before (the note that it was told was lost), or it runs out this very minute
        return suggestions.known(store, offer["key"]) or send(text)
    if suggestions.push_new(store, send, now, only=item["id"]):
        return True
    suggestions.withdraw(store, item["id"])
    return False


def _over(store: Store, about: dict) -> str:
    """Why the errand isn't needed any more, or "". A yes can come days after the question."""
    from . import errands

    if about.get("parcel"):
        status = errands.parcel_status(store, about["parcel"])
        if status != "failed":
            return "that parcel is " + (f"now {errands.WORDS.get(status, status)}" if status else "off the list")
    if about.get("on_its_way"):
        status = errands.parcel_status(store, about["on_its_way"])
        if status in ("", "delivered", "out_for_delivery"):
            return "that parcel is " + (errands.WORDS[status] if status else "off the list")
    if about.get("subscription") and not errands.subscribed(store, about["subscription"]):
        return "that subscription is off the list already"
    return ""


def _start(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    from .errand_runner import chat

    data = item.get("data") or {}
    over = _over(store, data.get("about") or {})
    if over:
        return {"done": f"Nothing was started: {over}. Tell the owner so in one line."}
    try:
        started = chat.start(store, data.get("request", ""), data.get("context", ""), data.get("start_url", ""),
                             launcher=launch, now=now, name=data.get("name", ""), after=data.get("after"))
    except chat.ErrandError as exc:  # three are running: the offer stays open
        raise FilingError(str(exc)) from None
    return {"errand": started["name"], "say": started["say"]}


suggestions.register(ACTION, _start)
