"""Who owes whom: what someone owes the owner for a part of a receipt, or the owner owes them, and what was paid back.

Every item and every payment is a line of its own in ``owed.json`` in the data folder, in whole cents, plus when they owe
the owner and minus when the owner owes them. A sum is always those lines added up here, never by the chat, and never
over two currencies. When a person's lines in a currency come to nothing, they are done and a new tally begins; they stay
in the file, since what others paid of a receipt isn't the owner's own spending (`own`, for money.py and the digest).

It is never brought up by itself except in the brief on a day the owner sees them (people.py), at most once a week while
nothing changes, and nobody is ever written to. An email from a payment company settles it only when the name and the exact
amount fit; anything less leaves it open without a word. Each change keeps how things stood before, for "undo that".
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import mentions
from .store import FilingError, Store, parse_date

FILE = "owed.json"
MOST = 10**9  # cents
SAME = timedelta(minutes=10)  # the same words again this soon are the same debt
UNDO = 40  # changes that can be taken back
MAIL_DAYS = 8  # how far back payment emails are looked at
SAY_AGAIN = timedelta(days=7)  # someone seen every day isn't a reason to say it every day
PAID_NEWS = timedelta(days=30)  # how long a payment read from an email is still told when they are seen
TOLD_FIRST = timedelta(days=1)  # an email about a payment comes this soon after the owner said it was made
REFILED = timedelta(hours=2)  # a receipt filed again this shortly before the old one went takes its place
NAMES = 2  # things named in the brief

# only these say that money came: anybody can write "Nina sent you 20 euros"
PAYERS = frozenset("paypal.com paypal.co.uk paypal.nl paypal.de paypal.it paypal.fr paypal.es revolut.com wise.com "
                   "transferwise.com bunq.com tikkie.me n26.com monzo.com venmo.com cash.app".split())
NOT_PAID = re.compile(r"(?i)\b(?:request\w*|asks?|asked|asking|wants?|pending|waiting|cancel\w*|fail\w*|declin\w*|refund\w*|"
                      r"return\w*|remind\w*|if|will|could|expir\w*|unclaimed|claim|accept|on hold|not|never|hasn't|"
                      r"didn't|scheduled|invoice)\b")
SUM = re.compile(r"(?:(€|£|\$|\b[A-Z]{3}\b)\s?(\d[\d.,]*\d|\d)|(\d[\d.,]*\d|\d)\s?(€|£|\$|[A-Z]{3}\b))")


# the file

def _state(store: Store) -> dict:
    from .errands import _load

    state = _load(store.root / FILE, {})
    for key in ("entries", "undo", "used"):
        if not isinstance(state.get(key), list):
            state[key] = []
    if any(not _well_formed(e) for e in state["entries"]):  # a sum without one of its lines would be wrong
        raise FilingError(f"{FILE} has an entry that can't be read. Fix or remove it; black-box won't overwrite the file.")
    return state


def _well_formed(e: object) -> bool:
    return isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("id", "who", "currency", "day")) \
        and isinstance(e.get("cents"), int) and not isinstance(e["cents"], bool)


def _read(store: Store) -> dict:
    """The state for the brief and for spending: a broken file reads as nothing owed."""
    try:
        return _state(store)
    except FilingError:
        return {"entries": [], "undo": [], "used": []}


def _keep(store: Store, state: dict, message: str) -> None:
    from .errands import _save

    state["undo"] = state["undo"][-UNDO:]
    state["used"] = state["used"][-200:]
    _save(store.root / FILE, state)
    store.commit(message)


def _today(store: Store, now: datetime) -> date:
    from . import travel

    return travel.local(now, travel.owner_zone(store.root, now)).date()


# money and names

def cents(amount: object) -> int:
    try:
        found = int((Decimal(str(amount)) * 100).quantize(Decimal(1), ROUND_HALF_UP))
    except (InvalidOperation, ValueError, OverflowError):
        raise FilingError(f"an amount must be a number, not {amount!r}") from None
    if not 0 < found < MOST:
        raise FilingError("the amount must be more than nothing")
    return found


def plain(n: int) -> str:
    return f"{abs(n) // 100}.{abs(n) % 100:02d}"


def money(n: int, currency: str) -> str:
    return f"{currency} {plain(n)}"


def _currency(text: str) -> str:
    from .mail import CURRENCIES

    found = CURRENCIES.get(text.strip(), text.strip()).upper()
    if found and not re.fullmatch(r"[A-Z]{3}", found):
        raise FilingError("currency is three letters, such as EUR")
    return found


def _join(parts: list[str]) -> str:
    return "" if not parts else ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]


def _on(day: str | date, today: date) -> str:
    d = date.fromisoformat(str(day)[:10])
    return f"{d.day} {d:%b}" + (f" {d.year}" if abs((today - d).days) > 300 else "")


def _slug(name: str, people: list) -> str:
    """What a person is known by, however they are called: "Nina", "nina borg" and her other names are one."""
    from . import people as persons
    from .store import slug

    found = persons.find(None, name, people)
    return found.path.stem if found else slug(name)


def _people(store: Store) -> list:
    from . import people

    return people.load(store)


def _named(name: str, people: list, entries: list[dict]) -> str:
    """The name to keep someone under. Two people it may be: refused, as money must never land on the wrong one."""
    from . import people as persons
    from .mail import clean_line
    from .redact import redact

    name = clean_line(redact(name), 40).strip(" .,")
    if not name or name.casefold() in ("me", "i", "myself", "owner", "the owner"):
        raise FilingError("say who it is with: the other person's name")
    if found := persons.find(None, name, people):
        return found.title
    if had := next((e["who"] for e in entries if e["who"].casefold() == name.casefold()), None):
        return had
    several = [p.title for p in people if any(persons._pattern(name).search(n) for n in p.names)]
    if len(several) > 1:
        raise FilingError(f"{name} can be {' or '.join(several)}: ask the owner which, in one short line")
    return name


# standing

def _open(entries: list[dict]) -> list[dict]:
    return [e for e in entries if not e.get("done")]


def _groups(entries: list[dict], people: list) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for e in _open(entries):
        out.setdefault(_slug(e["who"], people), []).append(e)
    return out


def _balances(entries: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in entries:
        out[e["currency"]] = out.get(e["currency"], 0) + e["cents"]
    return {c: n for c, n in sorted(out.items()) if n}


def _sums(balances: dict[str, int], sign: int) -> str:
    return _join([money(n, c) for c, n in balances.items() if n * sign > 0])


def _what(e: dict) -> str:
    return e.get("what") or "something"


def _line(who: str, entries: list[dict], currency: str, today: date) -> str:
    """"Nina owes you EUR 19.50: cinema 12.00 (3 Jan), bread and cheese 7.50 (5 Jan)."""
    mine = sorted((e for e in entries if e["currency"] == currency), key=lambda e: (bool(e.get("paid")), e["day"]))
    net = sum(e["cents"] for e in mine)
    sign = 1 if net > 0 else -1
    head = f"{who} owes you {money(net, currency)}" if net > 0 else f"You owe {who} {money(net, currency)}"
    if len(mine) == 1:
        [e] = mine
        return head + (f" for {e['what']}" if e.get("what") else "") + f" ({_on(e['day'], today)})."
    more, less = [], []
    for e in mine:
        other = e["cents"] * sign < 0
        if e.get("paid"):
            said = f"{plain(e['cents'])} {who if e['cents'] < 0 else 'you'} paid on {_on(e['day'], today)}"
        elif other:
            said = f"{plain(e['cents'])} {'you owe' if sign > 0 else who + ' owes'} for {_what(e)} ({_on(e['day'], today)})"
        else:
            said = f"{_what(e)} {plain(e['cents'])} ({_on(e['day'], today)})"
        (less if other else more).append(said)
    return f"{head}: {', '.join(more)}" + (f", less {', less '.join(less)}" if less else "") + "."


def _standing(who: str, entries: list[dict], today: date) -> str:
    return " ".join(_line(who, entries, c, today) for c in _balances(entries))


def _pick(entries: list[dict], who: str, people: list) -> tuple[str, list[dict]]:
    """The person meant, by name or as the only one there is, and what is open with them."""
    groups = _groups(entries, people)
    if who.strip():
        name = _named(who, people, entries)
        return name, groups.get(_slug(name, people), [])
    if len(groups) == 1:
        [mine] = groups.values()
        return mine[-1]["who"], mine
    raise FilingError("nobody owes the owner anything, and they owe nobody" if not groups else
                      "say who: there is " + _join([g[-1]["who"] for g in groups.values()]))


def standing(store: Store, who: str = "", now: datetime | None = None) -> str:
    """For "what does Nina owe me?": the sum, and what it is made of."""
    today, state, people = _today(store, now or datetime.now()), _state(store), _people(store)
    groups = _groups(state["entries"], people)
    if not who.strip():
        lines = [_standing(g[-1]["who"], g, today) + _one_payment(state["entries"], g[-1]["who"], people, today)
                 for g in groups.values()]
        return "\n".join(lines) or "Nobody owes you anything, and you owe nobody, as far as you told me."
    name, mine = _pick(state["entries"], who, people)
    if mine:
        return _standing(name, mine, today) + _one_payment(state["entries"], name, people, today)
    return f"Nothing is open between you and {name}." + _last_paid(state["entries"], name, people, today)


def _one_payment(entries: list[dict], name: str, people: list, today: date) -> str:
    """While something is open: which email was taken for a payment the owner had told of, as it may have been another."""
    key = _slug(name, people)
    return "".join(
        f" An email from {e['confirmed_by']} about {money(e['cents'], e['currency'])} was taken for the payment you told me of "
        f"on {_on(e['at'], today)}." for e in entries if e.get("confirmed") and _slug(e["who"], people) == key
        and today - date.fromisoformat(e["at"][:10]) <= PAID_NEWS)


def _last_paid(entries: list[dict], name: str, people: list, today: date) -> str:
    key = _slug(name, people)
    over = [e for e in entries if e.get("done") and e.get("paid") and _slug(e["who"], people) == key]
    if not over:
        return ""
    last = max(over, key=lambda e: (e["done"], e.get("at", "")))
    how = f", by an email from {last['mail_from']}" if last.get("mail_from") else ""
    return f" {name if last['cents'] < 0 else 'You'} paid {money(last['cents'], last['currency'])} on " \
           f"{_on(last['day'], today)}{how}."


# changing

def _before(state: dict, names: list[str], people: list, now: datetime, email: str = "") -> None:
    """Keeps how things stood with these people, for undo. email: the one that makes the change, when the owner doesn't."""
    batch = uuid.uuid4().hex[:6]
    for name in names:
        key = _slug(name, people)
        state["undo"].append({"batch": batch, "who": name, "at": now.isoformat(timespec="seconds"),
                              **({"mail": email} if email else {}), "entries": [dict(e) for e in state["entries"] if _slug(e["who"], people) == key]})


def _close(store: Store, state: dict, people: list, today: date) -> None:
    """What has come to nothing is done, and may be brought up again when something new is owed."""
    for mine in _groups(state["entries"], people).values():
        for currency in {e["currency"] for e in mine}:
            same = [e for e in mine if e["currency"] == currency]
            if not sum(e["cents"] for e in same):
                for e in same:
                    e["done"] = today.isoformat()
    still = {f"owed:{key}" for key in _groups(state["entries"], people)}
    if over := [k for k in mentions.read(store)["left_out"] if k.startswith("owed:") and k not in still]:
        silent = mentions._state(store)
        for key in over:
            silent["left_out"].pop(key)
        mentions._save(store, silent, "Settled, so no longer left out")


def _entry(who: str, n: int, currency: str, what: str, day: date, now: datetime, **more) -> dict:
    return {"id": uuid.uuid4().hex[:6], "who": who, "cents": n, "currency": currency, "what": what, "day": day.isoformat(),
            "at": now.isoformat(timespec="seconds"), "done": "", **{k: v for k, v in more.items() if v}}


def _sidecar(file: str) -> str:
    from .mailreceipts import _sidecar as note

    return note(file)


def _row(store: Store, receipt: str) -> dict:
    want = _sidecar(receipt.strip())
    row = next((r for r in store.ledger() if _sidecar(r.get("file", "")) == want), None)
    if row is None:
        raise FilingError(f"no receipt at {receipt!r}: file it first with file_receipt, and give the path it returns")
    return row


def _room(state: dict, receipt: str, total: int, new: int, without: tuple[str, ...] = ()) -> None:
    """What people owe of a receipt never comes to more than the receipt."""
    others = sum(e["cents"] for e in state["entries"] if e.get("receipt") == receipt and e["cents"] > 0
                 and not e.get("paid") and e["id"] not in without)
    if others + new > total:
        raise FilingError(f"that comes to more than the receipt, which is {plain(total)}"
                          + (f", of which {plain(others)} is owed already" if others else ""))


def _said(what: str) -> str:
    from .mail import clean_line
    from .redact import redact

    text = clean_line(redact(re.sub(r"[()]", "", what)), 60)
    return re.sub(r"(?i)^(?:for )?(?:the |my |our )?", "", text).rstrip(" .")


def add(store: Store, people: list[str], amount: float | None = None, receipt: str = "", total: float | None = None,
        what: str = "", i_owe: bool = False, ways: int = 0, whole: bool = False, currency: str = "", day: str = "",
        now: datetime | None = None) -> str:
    """Notes what each of these people owes the owner (or with i_owe, what the owner owes them). amount is one person's
    share; without it, the receipt or the total is split evenly with the owner, who bears an odd cent. Returns what to say."""
    now = now or datetime.now()
    today = _today(store, now)
    currency = _currency(currency)
    with store.locked():
        state, known = _state(store), _people(store)
        names = list({_slug(n, known): n for n in (_named(p, known, state["entries"]) for p in people)}.values())
        if not names:
            raise FilingError("say who it is with")
        when, file, whole_sum = parse_date(day) if day else today, "", 0
        if receipt.strip():
            row = _row(store, receipt)
            file, whole_sum = _sidecar(row["file"]), cents(row["total"])
            if currency and currency != row["currency"]:
                raise FilingError(f"that receipt is in {row['currency']}: give the share in {row['currency']}")
            currency, when = row["currency"], when if day else parse_date(row["date"])
            what = what or row["merchant"]
        elif total is not None:
            whole_sum = cents(total)
        currency = currency or "EUR"
        if amount is not None:
            share = cents(amount)
        elif not whole_sum:
            raise FilingError("say how much it is, or give the receipt it is a part of")
        elif i_owe and len(names) > 1:
            raise FilingError("name only the one who paid, with ways for how many people share it")
        else:
            share = whole_sum // (len(names) if whole else max(ways, len(names) + 1))
        if share < 1:
            raise FilingError("that is less than a cent each")
        sign, what = -1 if i_owe else 1, _said(what)
        replaced = []
        for name in names:
            for e in state["entries"]:
                if _slug(e["who"], known) != _slug(name, known) or e.get("paid"):
                    continue
                if file and e.get("receipt") == file and e["cents"] * sign > 0:
                    if e.get("done"):
                        raise FilingError(f"what {name} owed for that receipt is settled already")
                    replaced.append(e)  # said again, or put right: never twice
                elif not file and not e.get("done") and e["cents"] == share * sign and e["currency"] == currency \
                        and e.get("what", "").casefold() == what.casefold() \
                        and now - datetime.fromisoformat(e["at"]) < SAME:
                    return f"Noted already: {_line(e['who'], [e], currency, today)}"
        if file and whole_sum:
            if i_owe and share > whole_sum:
                raise FilingError(f"that is more than the receipt, which is {plain(whole_sum)}")
            if not i_owe:
                _room(state, file, whole_sum, share * len(names), tuple(e["id"] for e in replaced))
        elif total is not None and share * len(names) > whole_sum:
            raise FilingError("that comes to more than the whole of it")
        _before(state, names, known, now)
        state["entries"] = [e for e in state["entries"] if not any(e is r for r in replaced)]
        split = 0 if whole or amount is not None else max(ways, len(names) + 1)
        new = [_entry(n, share * sign, currency, what, when, now, receipt=file, ways=split) for n in names]
        state["entries"] += new
        _close(store, state, known, today)
        _keep(store, state, f"Owed: {', '.join(names)}")
        groups = _groups(state["entries"], known)
    about = f" for {what}" if what else ""
    if i_owe:
        said = f"You owe {_join(names)} {money(share, currency)}{' each' if len(names) > 1 else ''}{about}."
    else:
        said = f"{_join(names)} {'owes' if len(names) == 1 else 'owe'} you {money(share, currency)}" \
               f"{' each' if len(names) > 1 else ''}{about}."
    for name in names:
        mine = groups.get(_slug(name, known), [])
        net = _balances(mine).get(currency, 0)
        if net == share * sign:
            continue
        said += f" That makes you and {name} even." if not net else \
            f" {name + ': ' if len(names) > 1 else ''}{money(net, currency)} in all." if net * sign > 0 else \
            f" With what was open, {_owing(name, net, currency)}."
    return said


def _owing(name: str, net: int, currency: str) -> str:
    return f"{name} owes you {money(net, currency)}" if net > 0 else f"you owe {name} {money(net, currency)}"


def _item(mine: list[dict], words: str) -> dict:
    """The open item that a few words mean, or the only one."""
    from .said import telling
    from .said import words as split

    items = [e for e in mine if not e.get("paid")]
    if not items:
        raise FilingError("nothing is open there")
    if words.strip():
        want = telling(words) or split(words)
        have = [(len(want & split(f"{e.get('what', '')} {plain(e['cents'])}")), e) for e in items]
        most = max(n for n, _ in have)
        items = [e for n, e in have if n == most] if most else []
    if len(items) == 1:
        return items[0]
    raise FilingError(("more than one fits: " if items else f"nothing open fits {words!r}. There is: ") + ", ".join(
        f"{_what(e)} {plain(e['cents'])}" for e in (items or [e for e in mine if not e.get("paid")])))


def paid(store: Store, who: str = "", amount: float | None = None, currency: str = "", i_paid: bool | None = None,
         item: str = "", day: str = "", now: datetime | None = None) -> str:
    """"She paid", "Luke gave me 10", "I paid Luke back": all of what is open, or a part of it. Returns what to say."""
    now = now or datetime.now()
    today, currency = _today(store, now), _currency(currency)
    with store.locked():
        state, known = _state(store), _people(store)
        name, mine = _pick(state["entries"], who, known)
        balances = _balances(mine)
        if not balances:
            last = _last_paid(state["entries"], name, known, today)
            return f"Settled already.{last}" if last else f"Nothing was open between you and {name}."
        ways = {n > 0 for n in balances.values()}
        if i_paid is None:
            if len(ways) > 1:
                raise FilingError(f"it goes both ways: {_standing(name, mine, today)} Say who paid (i_paid)")
            i_paid = not ways.pop()
        due = {c: n for c, n in balances.items() if (n < 0) is i_paid}
        if not due:
            raise FilingError(f"it is the other way round: {_standing(name, mine, today)} If the owner lent or gave money, "
                              "that is add_debt")
        if item.strip():
            one = _item([e for e in mine if (e["cents"] < 0) is i_paid], item)
            amount, currency = amount if amount is not None else abs(one["cents"]) / 100, one["currency"]
        if currency and currency not in due:
            raise FilingError(f"what is open is in {_join(list(due))}, and currencies are never turned into each other: ask "
                              f"how much of the {_join(list(due))} that settles")
        if amount is not None and not currency:
            if len(due) > 1:
                raise FilingError(f"ask in which currency: {_sums(due, -1 if i_paid else 1)} is open")
            [currency] = due
        sums = {currency: cents(amount)} if amount is not None else {
            c: abs(n) for c, n in due.items() if currency in ("", c)}
        when = parse_date(day) if day else today
        _before(state, [name], known, now)
        for c, n in sums.items():
            state["entries"].append(_entry(name, n if i_paid else -n, c, "", when, now, paid=True))
        _close(store, state, known, today)
        _keep(store, state, f"Paid back: {name}")
        left = _groups(state["entries"], known).get(_slug(name, known), [])
    if not left:
        return f"Settled with {name}: {_join([money(n, c) for c, n in sums.items()])}."
    payer = "You" if i_paid else name
    after = _balances(left)
    [(c, n)] = sums.items() if len(sums) == 1 else [("", 0)]
    if c and after.get(c, 0) and (after[c] < 0) is not i_paid:
        return f"{payer} paid {money(n, c)}, {money(after[c], c)} more than was open, so {_owing(name, after[c], c)}."
    said = f"{payer} paid {_join([money(n, c) for c, n in sums.items()])}."
    if c and after.get(c):
        return f"{said[:-1]}, so {money(after[c], c)} is left."
    return f"{said} Still open: {_standing(name, left, today)}"


def change(store: Store, who: str = "", item: str = "", amount: float | None = None, what: str = "", drop: bool = False,
           now: datetime | None = None) -> str:
    """Puts one item right, or takes it off. drop with item "everything" lets go of all that is still open."""
    now = now or datetime.now()
    today = _today(store, now)
    if amount is None and not what.strip() and not drop:
        raise FilingError("give the right amount, what it is for, or drop=true")
    with store.locked():
        state, known = _state(store), _people(store)
        name, mine = _pick(state["entries"], who, known)
        if not mine:
            raise FilingError(f"nothing is open between the owner and {name}. What was settled comes back with undo=true")
        _before(state, [name], known, now)
        if drop and re.fullmatch(r"(?i)\s*(?:everything|all(?: of it)?|it all)\s*", item):
            _let_go(state, mine)
        else:
            one = _item(mine, item)
            if drop:
                state["entries"].remove(one)
            if amount is not None and not drop:
                n = cents(amount)
                if one.get("receipt") and (row := _receipt(store, one["receipt"])):
                    if one["cents"] > 0:
                        _room(state, one["receipt"], cents(row["total"]), n, (one["id"],))
                    elif n > cents(row["total"]):
                        raise FilingError(f"that is more than the receipt, which is {row['total']}")
                one["cents"] = n if one["cents"] > 0 else -n
                one.pop("ways", None)
            if what.strip():
                one["what"] = _said(what)
        _close(store, state, known, today)
        _keep(store, state, f"Put right what is owed: {name}")
        left = _groups(state["entries"], known).get(_slug(name, known), [])
    return _standing(name, left, today) if left else f"Nothing is open between you and {name} now."


def _receipt(store: Store, file: str) -> dict | None:
    return next((r for r in store.ledger() if _sidecar(r.get("file", "")) == file), None)


def _let_go(state: dict, mine: list[dict]) -> None:
    """What is still open is given away: the newest items shrink until what was paid covers the rest, so a receipt's own
    share is right again."""
    for currency, net in _balances(mine).items():
        for e in [e for e in mine[::-1] if e["currency"] == currency and not e.get("paid") and e["cents"] * net > 0]:
            off = min(abs(net), abs(e["cents"]))
            e["cents"] -= off if net > 0 else -off
            net -= off if net > 0 else -off
            if not e["cents"]:
                state["entries"].remove(e)
            if not net:
                break


def _by_email(state: dict, step: dict) -> str:
    """The email that made this change, or "" when the owner did."""
    return step.get("mail") or next((e["mail"] for e in state["entries"] if e.get("mail") and e.get("at") == step["at"]
                                     and e["who"] == step["who"]), "")  # one from before the step said so


def _paid_since(store: Store, state: dict, step: dict, people: list, today: date) -> list[dict]:
    """Puts back what emails settled with this person after a step that was just taken back, there and in the later steps:
    those payments were made all the same."""
    key = _slug(step["who"], people)
    mine = [e for e in state["entries"] if _slug(e["who"], people) == key]
    others = [e for e in state["entries"] if _slug(e["who"], people) != key]
    state["entries"], kept = others + step["entries"], []
    for later in state["undo"][state["undo"].index(step) + 1:]:
        email = _by_email({"entries": mine}, later) if _slug(later["who"], people) == key else ""
        if not email:
            continue
        later["entries"] = [dict(e) for e in state["entries"] if _slug(e["who"], people) == key]
        for e in [e for e in mine if e.get("mail") == email]:
            state["entries"].append({**e, "done": ""})
            kept.append(e)
        _close(store, state, people, today)
    return kept


def undo(store: Store, who: str = "", now: datetime | None = None) -> str:
    """Takes back the owner's last change, or the last one with this person, which may be a payment an email told of."""
    now = now or datetime.now()
    today = _today(store, now)
    with store.locked():
        state, known = _state(store), _people(store)
        if who.strip():
            key = _slug(_named(who, known, state["entries"]), known)
            back = [u for u in state["undo"] if _slug(u["who"], known) == key][-1:]
        else:
            own = [u for u in state["undo"] if not _by_email(state, u)]
            back = [u for u in own if u["batch"] == own[-1]["batch"]]
            if not own and state["undo"]:
                raise FilingError(f"the last change came from an email about {state['undo'][-1]['who']}, not from the owner: to "
                                  "take that back, say who it is with")
        if not back:
            raise FilingError("there is nothing to undo")
        lines = []
        for u in back:
            kept = _paid_since(store, state, u, known, today)
            state["undo"].remove(u)
            mine = _groups(state["entries"], known).get(_slug(u["who"], known), [])
            lines.append(_standing(u["who"], mine, today) if mine else f"Nothing is open between you and {u['who']}.")
            lines += [f"That counts the {money(e['cents'], e['currency'])} {u['who'] if e['cents'] < 0 else 'you'} paid on "
                      f"{_on(e['day'], today)}, by an email from {e['mail_from']}." for e in kept]
        _keep(store, state, "Took back a change in what is owed")
    return "Undone. " + " ".join(lines)


# the owner's own part of a receipt

def shares(store: Store) -> dict[str, int]:
    """For each receipt that others have a part in: the owner's own part of it in cents; below nothing, what to take off
    the total instead."""
    owed: dict[str, int] = {}
    mine: dict[str, int] = {}
    for e in _read(store)["entries"]:
        if not (file := e.get("receipt")):
            continue
        if e.get("paid"):
            mine[file] = 0  # money sent to settle a share that its own receipt counts already
        elif e["cents"] < 0:
            mine[file] = mine.get(file, 0) - e["cents"]  # someone else paid: the owner's part is what they owe
        else:
            owed[file] = owed.get(file, 0) - e["cents"]
    return {**owed, **mine}


def own(row: dict, parts: dict[str, int]) -> float:
    """What a ledger row cost the owner themselves."""
    try:
        total = float(row.get("total") or 0)
    except ValueError:
        return 0.0
    part = parts.get(_sidecar(row.get("file") or ""))
    if part is None or total <= 0:
        return total
    whole = round(total * 100)
    return (max(0, whole + part) if part < 0 else min(whole, part)) / 100


def before_forgetting(store: Store, path: str) -> dict | None:
    """The receipt about to be deleted, when somebody owes a part of it."""
    file = _sidecar(path)
    return _receipt(store, file) if any(e.get("receipt") == file for e in _read(store)["entries"]) else None


def after_forgetting(store: Store, old: dict, now: datetime | None = None) -> str:
    """A receipt that was filed again to put it right takes the old one's place, and an even split is worked out again.
    Returns what to tell the chat."""
    from .mailreceipts import _alike

    now = now or datetime.now()
    today, file = _today(store, now), _sidecar(old["file"])
    with store.locked():
        state, known = _state(store), _people(store)
        mine = [e for e in state["entries"] if e.get("receipt") == file]
        new = next((r for r in reversed(store.ledger()) if (
            _alike(r.get("merchant", ""), old.get("merchant", "")) or r.get("total") == old.get("total"))
            and (at := store.filed_at(_sidecar(r["file"]))) and now - at < REFILED), None)
        names = list(dict.fromkeys(e["who"] for e in mine))
        if new is None:  # the link stays, so undoing it puts all as it was
            return f"[What is owed for it stays: {_join(names)}. fix_debt takes that off if they meant that too]"
        _before(state, names, known, now)
        for e in mine:
            if e.get("ways") and not e.get("done") and new["currency"] == e["currency"]:
                n = cents(new["total"]) // e["ways"]
                e["cents"] = n if e["cents"] > 0 else -n
            e["receipt"] = _sidecar(new["file"])
        _close(store, state, known, today)
        _keep(store, state, "A receipt was put right, and what is owed for it")
        groups = _groups(state["entries"], known)
    return "[For the new receipt: " + " ".join(
        _standing(n, g, today) for n in names if (g := groups.get(_slug(n, known)))) + "]"


# when they are seen

def strangers(store: Store, people: list) -> list:
    """The ones there is money with who have no note, so the brief knows them too."""
    from . import people as persons

    out: dict[str, object] = {}
    for e in _read(store)["entries"]:
        if (not e.get("done") or e.get("mail")) and persons.find(None, e["who"], people) is None:
            key = _slug(e["who"], people)
            out[key] = persons.Person(store.root / "people" / f"{key}.md", e["who"])
    return list(out.values())


def seen(store: Store, person, people: list, today: date) -> tuple[str, dict]:
    """For the brief on a day the owner sees someone: "owes you EUR 19.50 (cinema, bread and cheese)", or that they paid
    when only an email said so, and what to note once it has gone out. "" when there is nothing, when the owner asked not to
    hear it, or when it was said this week and nothing has changed."""
    key = f"owed:{person.path.stem}"
    entries = [e for e in _read(store)["entries"] if _slug(e["who"], people) == person.path.stem]
    said = mentions.read(store)
    if not entries or key in said["left_out"]:
        return "", {}
    mine = _open(entries)
    bits = []
    for sign, words in ((1, "owes you"), (-1, "you owe them")):
        if sums := _sums(_balances(mine), sign):
            things = list(dict.fromkeys(e["what"] for e in mine if e["cents"] * sign > 0 and e.get("what")))
            more = f" and {len(things) - NAMES} more" if len(things) > NAMES else ""
            bits.append(f"{words} {sums}" + (f" ({', '.join(things[:NAMES])}{more})" if things else ""))
    for e in entries:
        if e.get("mail") and not e.get("told") and e["cents"] < 0 and today - date.fromisoformat(e["day"]) <= PAID_NEWS:
            bits.append(f"paid you back {money(e['cents'], e['currency'])} on {_on(e['day'], today)}")
    text = "; ".join(bits)
    before = said["said"].get(key) or {}
    try:
        lately = timedelta(0) < today - date.fromisoformat(str(before.get("on"))) < SAY_AGAIN
    except ValueError:
        lately = False
    if not text or before.get("text") == text and lately:
        return "", {}
    return text, {key: {"text": text}}


def told(store: Store, said: dict, today: date) -> None:
    """The brief went out with these."""
    mentions.note(store, said, None, datetime.combine(today, datetime.min.time()))
    with store.locked():
        state, known = _state(store), _people(store)
        for e in state["entries"]:
            if e.get("mail") and not e.get("told") and f"owed:{_slug(e['who'], known)}" in said:
                e["told"] = True
        _keep(store, state, "Told you what was paid back")


IN_BRIEF = re.compile(r"(?:owes you|you owe them|paid you back) [A-Z]{3} \d+\.\d\d(?:(?:, | and )[A-Z]{3} \d+\.\d\d)*"
                      r"(?: \([^)]*\))?(?: on \d+ [A-Z][a-z]{2})?(?:; )?")


def things(store: Store, others: dict[str, str]) -> dict[str, str]:
    """For mentions.py: what can be left out, with the brief's lines about seeing someone without their money part, so
    "stop telling me what Nina owes" never silences the rest about Nina."""
    out = {}
    for key, text in others.items():
        if key.startswith("line:") and text.startswith("You're seeing "):
            text = IN_BRIEF.sub("", text)
            if text.rstrip(" .").endswith(" today:"):
                continue
        out[key] = text
    known = _people(store)
    for key, mine in _groups(_read(store)["entries"], known).items():
        balances = _balances(mine)
        who = mine[-1]["who"]
        out[f"owed:{key}"] = f"the money {who} owes you" if any(n > 0 for n in balances.values()) else \
            f"the money you owe {who}"
    return out


# a payment that an email tells of

def check(store: Store, now: datetime) -> list[str]:
    """From the minute tick, after the mail: settles what an email from a payment company clearly pays. Says nothing."""
    from . import loose_ends, mail

    if not _open(_read(store)["entries"]):
        return []
    done, same = [], False
    with store.locked():
        state, known = _state(store), _people(store)
        for r in mail.recent(store.root, now, MAIL_DAYS):
            if r["id"] in state["used"] or r.get("forged") or r.get("backfill") \
                    or loose_ends.domain(str(r.get("from", "")).rpartition("@")[2]) not in PAYERS:
                continue
            if (found := _pays(r, _groups(state["entries"], known), known)) is None:
                continue
            name, n, currency, settled = found
            if said := _told_of(r, state["entries"], name, n, currency, known):
                said.update(confirmed=r["id"], confirmed_by=mail.sender(r))
                state["used"].append(r["id"])
                same = True
                continue
            _before(state, [name], known, now, r["id"])
            day = date.fromisoformat(str(r["time"])[:10])
            # money sent to settle a share is no spending of its own when that share's receipt is filed
            file = next((str(row.get("file") or "") for row in _filed_mail(store) if row.get("key") == r.get("msgid")), "") \
                if n < 0 and all(e.get("receipt") for e in settled) else ""
            state["entries"].append(_entry(name, -n, currency, "", day, now, paid=True, mail=r["id"],
                                           mail_from=mail.sender(r), receipt=_sidecar(file)))
            state["used"].append(r["id"])
            _close(store, state, known, _today(store, now))
            done.append(f"settled with {name}")
        if done or same:
            _keep(store, state, "A payment came by email" if done else "An email about a payment you told of")
    return done


def _told_of(r: dict, entries: list[dict], name: str, n: int, currency: str, people: list) -> dict | None:
    """The payment the owner told of shortly before this email about it. One payment takes one email."""
    key, at = _slug(name, people), datetime.fromisoformat(str(r["time"])[:19])
    return next((e for e in entries if e.get("paid") and not e.get("mail") and not e.get("confirmed")
                 and e["cents"] == -n and e["currency"] == currency and _slug(e["who"], people) == key
                 and timedelta(0) <= at - datetime.fromisoformat(e["at"]) <= TOLD_FIRST
                 and at.date() - date.fromisoformat(e["day"]) <= TOLD_FIRST), None)


def _filed_mail(store: Store) -> list[dict]:
    from .mailreceipts import entries

    return [r for r in entries(store.root) if r.get("state") == "filed"]


def _amounts(text: str) -> set[tuple[int, str]]:
    from .mail import CURRENCIES, plain_number

    out = set()
    for before, a, b, after in SUM.findall(text):
        try:
            out.add((cents(plain_number(a or b)), CURRENCIES.get(before or after, before or after)))
        except FilingError:
            continue
    return out


def _pays(r: dict, groups: dict[str, list[dict]], people: list) -> tuple[str, int, str, list[dict]] | None:
    """Whom an email says money came from (or went to), how much, and what that settles: only for one person, by name, and
    only when the amount is exactly what is open in that currency, or exactly one item with nothing paid of it yet."""
    texts = [str(r.get(k) or "") for k in ("subject", "summary")]
    amounts = _amounts("\n".join(texts))
    if len(amounts) != 1 or any(NOT_PAID.search(t) for t in texts):
        return None
    [(n, currency)] = amounts
    fits = []
    for mine in groups.values():
        who = mine[-1]["who"]
        p = next((p for p in people if p.title == who), None)
        names = "|".join(re.escape(x) for x in (p.names if p else [who]))
        came = rf"(?i)(?<!\w)(?:{names})(?!\w).{{0,30}}\b(?:sent|paid|transferred)\b.{{0,5}}\byou\b|" \
               rf"\b(?:you(?:'ve| have)?(?: just)? (?:received|got)|payment|money|transfer)\b.{{0,60}}\bfrom\b.{{0,5}}(?<!\w)(?:{names})(?!\w)"
        went = rf"(?i)\byou(?:'ve| have)?(?: just)? (?:sent|paid|transferred)\b.{{0,40}}(?<!\w)(?:{names})(?!\w)"
        for sign, pattern in ((1, came), (-1, went)):
            if any(re.search(pattern, t) for t in texts):
                fits.append((who, sign, [e for e in mine if e["currency"] == currency]))
    if len(fits) != 1:
        return None
    [(who, sign, mine)] = fits
    before = [e for e in mine if e["at"] < str(r.get("time"))]
    if sum(e["cents"] for e in mine) == n * sign:
        settled = mine
    else:
        one = [e for e in mine if not e.get("paid") and e["cents"] == n * sign]
        settled = one if len(one) == 1 and not any(e.get("paid") for e in mine) else []
    if not settled or any(e not in before for e in settled):  # it came before this was owed: it is about something else
        return None
    return who, n * sign, currency, settled
