"""Emails from the owner's own Gmail address, each one only after their yes to exactly what is sent.

Reading mail (mail.py) stays read-only; this is the one place that sends any. It reads strangers' mail all day, and an email
can't be taken back, so what matters is enforced here and not left to the chat's Claude:

- The address, the account, the subject and the whole text are posted in the chat by this code, and what goes out on the yes
  is what was kept with that question, not something said later. An email that can't be shown whole isn't asked about.
- An answer goes to the address in the email it answers, read from Gmail again, never to one Claude gives. What is odd about
  it is said in the question: answers that go to another address than the email came from, someone never written to.
- The yes is a tap under that message, or needs a message from the owner that came after it. An email is one person at a time.
- Whether it went is never guessed: when the connection breaks halfway, Sent Mail is looked at before anything is tried again.

Gmail puts what is sent in Sent Mail and in the thread by itself. ``outbox.json`` in the config folder has which questions were
sent and when, without a word of them.
"""

from __future__ import annotations

import email.policy
import email.utils
import json
import logging
import os
import re
import smtplib
import ssl
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from . import mail
from .config import config_dir, write_whole
from .posted import SAID_ALL
from .redact import redact
from .store import FilingError, Store

log = logging.getLogger(__name__)

ACTION = "send_email"
STATE = "outbox.json"
HOST = "smtp.gmail.com"
PORT = 465
TIMEOUT = 30
LONGEST = 3000  # characters: it has to be read whole on a phone before the yes
SUBJECT = 200
ASK_FOR = timedelta(hours=12)  # how long the question stays open
KEEP = timedelta(days=8)
# only plain letters: an address with a look-alike letter from another alphabet can't be told apart by eye
PLAIN_ADDRESS = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._%+'-]{0,62}[A-Za-z0-9_+-])?@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
MARKDOWN = re.compile(r"([\\`*\[\]|]|(?<![^\W_])_|_(?![^\W_]))")  # not the _ inside a word or an address
LINE_START = re.compile(r"(?m)^([#>+-]|\d+(?=[.)]))")
UNESCAPED = re.compile(r"(?m)^(?=[=~])|(?<=<)")  # Markdown has no escape for these: something invisible before or after them
tapped: ContextVar[bool] = ContextVar("tapped", default=False)  # the yes is a tap of the owner's (taps.py)


class NotSent(FilingError):
    """Why an email didn't go, in words the owner can be shown as they are."""


# what is remembered

def _state() -> dict:
    try:
        found = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    sent = found.get("sent")
    return {"sent": {k: v for k, v in sent.items() if isinstance(v, dict)} if isinstance(sent, dict) else {},
            "wanted": str(found.get("wanted") or "")}


@contextmanager
def _changing() -> Iterator[dict]:
    """One at a time: a tap and a typed yes to the same question must not both send it."""
    folder = config_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(folder / "outbox.lock", "a+") as fh:
        if os.name != "nt":
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX)
        yield _state()


def _save(state: dict) -> None:
    write_whole(config_dir() / STATE, json.dumps(state, indent=1) + "\n")


def _time(value: object) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return datetime.min


def wanted(now: datetime | None = None) -> None:
    """The owner tapped yes on "Chase it?": the email for that may be asked about without a message from them."""
    with _changing() as state:
        state["wanted"] = (now or datetime.now()).isoformat()
        _save(state)


def forget(start: datetime, since: Callable[[object, datetime], bool]) -> None:
    """Part of `!forget`. What was sent stays in Gmail."""
    if not (config_dir() / STATE).exists():
        return
    with _changing() as state:
        state["sent"] = {k: v for k, v in state["sent"].items() if not since(v.get("at"), start)}
        if since(state["wanted"], start):
            state["wanted"] = ""
        _save(state)


# the email

def _body(text: str) -> str:
    """The text as it goes out, which is also how it is shown: nothing invisible in it, no indents, one blank line at most."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    lines = [" ".join(mail.CONTROL.sub("", line).split()) for line in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not text:
        raise FilingError("say what the email says")
    if len(text) > LONGEST:
        raise FilingError(f"that is too long to check on a phone: {LONGEST} characters at most, this is {len(text)}")
    _no_secrets(text)
    return text


def _no_secrets(text: str) -> None:
    if redact(text) != text:
        raise FilingError("that looks like it has a password, code or key in it, and those are never sent")


def _address(text: str) -> str:
    text = str(text or "").strip()
    if not PLAIN_ADDRESS.fullmatch(text) or ".." in text or len(text) > 250:
        raise FilingError(f"{mail.clean_line(text, 80)!r} isn't an address an email can go to: give one plain address "
                          "(search_gmail finds the ones they have mail from)")
    if mail.NO_REPLY.search(text):
        raise FilingError(f"nobody reads what is sent to {text}: look for another address or their website")
    return text


def _person(name: str, address: str) -> str:
    """The name to show with an address. It is the sender's own choice, so not one that passes for another address."""
    name = mail.clean_line(name, 60)
    return "" if "@" in name or name.casefold() == address.casefold() else name


def _account(which: str, accounts: list[mail.Account]) -> mail.Account:
    which = which.strip().casefold()
    fits = [a for a in accounts if not which or which in (a.address.casefold(), a.short.casefold())]
    if not accounts:
        raise FilingError("no Gmail account is set up, so give them the text to send themselves")
    if len(fits) != 1:
        raise FilingError("say from which account: " + ", ".join(f"{a.short} ({a.address})" for a in accounts))
    return fits[0]


def _people(headers, name: str) -> list[tuple[str, str]]:
    return [(n, a) for n, a in email.utils.getaddresses([mail._header(headers, name)]) if "@" in a]


def _answering(root: Path, mail_id: str, to: str, connect) -> tuple[mail.Account, dict, list[str]]:
    """The account, what the email needs to be an answer to that one, and what the owner should know before saying yes."""
    address, raw = mail.original(root, mail_id, connect)
    accounts = mail.load_accounts()
    account = next(a for a in accounts if a.address == address)
    if raw is None:
        raise FilingError("that email isn't in the mailbox any more (deleted?), so it can't be answered")
    headers, own = mail._parse(raw), {a.address.casefold() for a in accounts}
    name, sender = mail._sender(headers)
    notes = []
    if sender.casefold() in own:  # the owner's own email: a follow-up goes to who that was for
        whom = _people(headers, "To")
        if len(whom) != 1 and not to:
            raise FilingError("that email is the owner's own, to several people: say with `to` which one it is for")
        name, sender = whom[0] if len(whom) == 1 else ("", to)
    else:
        back = _people(headers, "Reply-To")
        if len(back) == 1 and back[0][1].casefold() != sender.casefold():
            notes.append(f"⚠️ They wrote from {sender}, but answers go to the address above.")
            name, sender = back[0][0] or name, back[0][1]
    if to and to.strip().casefold() != sender.casefold():
        notes = [f"⚠️ This isn't the address that email came from ({mail.clean_line(sender, 100)})."]
        name, sender = "", to
    to = _address(sender)
    first = [a for _, a in _people(headers, "To")]
    everyone = {a.casefold() for h in ("To", "Cc") for _, a in _people(headers, h)}
    if len(first) == 1 and not everyone & own and mail._sender(headers)[1].casefold() not in own:
        # it came by way of another address: the owner's own, forwarded here, or a list
        notes.append(f"They wrote to {mail.clean_line(first[0], 100)}, and this goes from {account.address}.")
        everyone.discard(first[0].casefold())
    rest = everyone - own - {to.casefold()}
    if rest:
        notes.append(f"Only to them: {'one other person' if len(rest) == 1 else f'{len(rest)} others'} on that email "
                     "won't get it.")
    subject = mail.clean_line(mail._header(headers, "Subject"), SUBJECT)
    ids = mail.MESSAGE_ID.findall(mail._header(headers, "Message-ID"))[:1]
    earlier = mail.MESSAGE_ID.findall(f"{mail._header(headers, 'References')} {mail._header(headers, 'In-Reply-To')}")
    return account, {"to": to, "name": _person(name, to),
                     "subject": subject if re.match(r"(?i)(?:re|sv|aw|antw)\s*:", subject) else f"Re: {subject}".strip(),
                     "reply_to": ids[0] if ids else "",
                     "references": [i for i in dict.fromkeys(earlier) if i not in ids][-15:] + ids}, notes


def _from_sent(account: mail.Account, to: str, connect) -> tuple[str, bool]:
    """From Sent Mail: the owner's name as they send it, and whether they ever wrote to this address."""
    imap = mail._open(account, connect)
    try:
        if not _sent_box(imap):
            return "", True
        known = bool(imap.search("TO", f'"{to}"'))
        newest = imap.search("ALL")[-3:]
        for _, raw in reversed(imap.fetch(newest, "(UID INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM)])") if newest else []):
            name, address = mail._sender(mail._parse(raw))
            if name and address.casefold() == account.address:
                return mail.clean_line(name, 60), known
        return "", known
    finally:
        imap.logout()


def _sent_box(imap: mail.ReadOnly) -> bool:
    for box in mail.SENT_BOXES:
        try:
            imap.examine(box)
            return True
        except mail.MailError:
            continue
    return False


def shown(text: str) -> str:
    """The text so that the chat shows it as it is sent: stars, dashes and numbers stay what they are."""
    text = LINE_START.sub(lambda m: m[1] + "\\" if m[1].isdigit() else "\\" + m[1], MARKDOWN.sub(r"\\\1", text))
    return UNESCAPED.sub("\u2060", text)


def _question(data: dict, notes: list[str]) -> str:
    who = f"{data['name']}, {data['to']}" if data["name"] else data["to"]
    return "\n".join([shown(f"✉️ Email to {who}"), shown(f"From: {data['from']}"), shown(f"Subject: {data['subject']}"),
                      *(shown(n) for n in notes), "", shown(data["text"]), "", "Send it? (yes / no)"])


def ask(store: Store, text: str, send: Callable[[str], bool], mail_id: str = "", to: str = "", subject: str = "",
        account: str = "", now: datetime | None = None, connect=None) -> str:
    """Posts the email with the question. Nothing is sent here. Returns what to tell the chat."""
    from . import suggestions, texts

    now = now or datetime.now()
    if not now - texts.ASKED_WITHIN <= _time(_state()["wanted"]) <= now:
        texts._asked(now)
    text = _body(text)
    try:
        if mail_id.strip():
            box, data, notes = _answering(store.root, mail_id, to, connect)
            name, _ = _from_sent(box, data["to"], connect)
        else:
            box, notes = _account(account, mail.load_accounts()), []
            data = {"to": _address(to), "name": "", "subject": mail.clean_line(subject, SUBJECT), "reply_to": "",
                    "references": []}
            if not data["subject"]:
                raise FilingError("give it a subject")
            _no_secrets(data["subject"])
            name, known = _from_sent(box, data["to"], connect)
            if not known:
                notes = [f"⚠️ You've never written to this address from {box.address}."]
    except mail.MailError as exc:
        raise FilingError(f"nothing was sent, as Gmail couldn't be looked at: {exc}. Say so in a line") from None
    data |= {"from": box.address, "from_name": name, "text": text, "asked": now.isoformat(),
             # made now and kept, so a second try is the same email. Without this computer's name in it
             "message_id": f"<{uuid.uuid4().hex}@{box.address.split('@')[1]}>"}
    suggestions.close_about(store, lambda i: i.get("action") == ACTION and (i.get("data") or {}).get("to") == data["to"], now)
    item = suggestions.add(store, ACTION, _question(data, notes), data, f"email|{uuid.uuid4().hex}", now=now,
                           expires=now + ASK_FOR, source="chat", whole=True)
    if item is None or not suggestions.push_new(store, send, now, only=item["id"]):
        if item:
            suggestions.withdraw(store, item["id"])
        raise FilingError("the question couldn't be posted here, so nothing was sent")
    return (f"Not sent yet: the whole email to {data['to']} was just posted here with the question. "
            f"{SAID_ALL} Their yes is answer_suggestion with id {item['id']}; if they want it changed, call this again with "
            "the new text.")


# sending

class _Whole(email.policy.EmailPolicy):
    """Python encodes an ID too long for one line (Outlook's are) into something that no mail program knows as that email, so
    the answer would be outside the thread. IDs go out as they are, one to a line."""

    def fold(self, name: str, value: str) -> str:
        if name.casefold() in ("message-id", "in-reply-to", "references"):
            return f"{name}: " + f"{self.linesep} ".join(str(value).split()) + self.linesep
        return super().fold(name, value)

    def fold_binary(self, name: str, value: str) -> bytes:
        if name.casefold() in ("message-id", "in-reply-to", "references"):
            return self.fold(name, value).encode("ascii", "surrogateescape")
        return super().fold_binary(name, value)


def _message(data: dict, now: datetime) -> EmailMessage:
    msg = EmailMessage(policy=_Whole(linesep="\r\n"))
    msg["From"] = email.utils.formataddr((data["from_name"], data["from"]))
    msg["To"] = email.utils.formataddr((data["name"], data["to"]))
    msg["Subject"] = data["subject"]
    msg["Date"] = email.utils.format_datetime(now.astimezone())
    msg["Message-ID"] = data["message_id"]
    if data["reply_to"]:
        msg["In-Reply-To"] = data["reply_to"]
        msg["References"] = " ".join(data["references"])
    msg.set_content(data["text"] + "\n")
    return msg


def gmail(account: mail.Account) -> smtplib.SMTP_SSL:
    """A real connection to Gmail's outgoing server. It isn't told this computer's name, which would be in the email."""
    return smtplib.SMTP_SSL(HOST, PORT, local_hostname="localhost", timeout=TIMEOUT, context=ssl.create_default_context())


# Gmail answered no: it surely didn't go
REFUSED = (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError, smtplib.SMTPHeloError,
           smtplib.SMTPNotSupportedError)


def _hand_over(account: mail.Account, msg: EmailMessage, server) -> bool:
    """Gives it to Gmail. True: it went. False: the connection broke, so it may have. Raises NotSent when it surely didn't."""
    try:
        smtp = (server or gmail)(account)
    except (OSError, smtplib.SMTPException) as exc:
        raise NotSent(f"Not sent: Gmail couldn't be reached ({type(exc).__name__}).") from None
    try:
        try:
            smtp.login(account.address, account.password)
        except smtplib.SMTPAuthenticationError:
            raise NotSent(f"Not sent: Google refused the app password of {account.address}.") from None
        except (OSError, smtplib.SMTPException) as exc:
            raise NotSent(f"Not sent: Gmail didn't let me in ({type(exc).__name__}).") from None
        try:
            smtp.send_message(msg)
            return True
        except smtplib.SMTPRecipientsRefused:
            raise NotSent("Not sent: Gmail says that address doesn't exist or can't get mail.") from None
        except REFUSED as exc:
            raise NotSent(f"Not sent: Gmail refused it (code {getattr(exc, 'smtp_code', 'unknown')}).") from None
        except (OSError, smtplib.SMTPException) as exc:
            log.warning("the connection broke while an email was going out: %s", type(exc).__name__)
            return False
    finally:
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            pass


def _in_sent(account: mail.Account, message_id: str, connect) -> bool:
    imap = mail._open(account, connect)
    try:
        if not _sent_box(imap):
            raise mail.MailError("Sent Mail couldn't be opened")
        return bool(imap.search("HEADER", "Message-ID", f'"{message_id}"'))
    finally:
        imap.logout()


UNSURE = "I can't tell whether that email went out: the connection broke. Look in Sent before trying again."


def deliver(sid: str, data: dict, now: datetime, server=None, connect=None) -> None:
    """Sends it once, whatever happens in between. Raises NotSent."""
    account = next((a for a in mail.load_accounts() if a.address == data["from"]), None)
    if account is None:
        raise NotSent(f"Not sent: {data['from']} isn't one of the mail accounts any more.")

    def there() -> bool:
        try:
            return _in_sent(account, data["message_id"], connect)
        except mail.MailError:
            raise NotSent(UNSURE) from None

    with _changing() as state:
        sent = state["sent"] = {k: v for k, v in state["sent"].items() if now - _time(v.get("at")) < KEEP}
        was = (sent.get(sid) or {}).get("how")
        if was == "sent":
            return
        if was != "trying" or not there():
            sent[sid] = {"at": now.isoformat(), "how": "trying"}
            _save(state)
            try:
                gone = _hand_over(account, _message(data, now), server)
            except NotSent:
                del sent[sid]
                _save(state)
                raise
            if not gone and not there():
                raise NotSent(UNSURE)
        sent[sid] = {"at": now.isoformat(), "how": "sent"}
        _save(state)


def _yes(store: Store, item: dict, now: datetime, have_calendar: bool) -> dict:
    from . import said

    data = item["data"]
    if not tapped.get() and not any(_time(m["at"]) > _time(data["asked"]) for m in said._read()["heard"]):
        raise FilingError("nothing was sent: the owner hasn't written since the email was posted here, and only their own yes "
                          "sends it. Wait for it")
    deliver(item["id"], data, now)
    return {"done": f"Sent to {data['name'] or data['to']}."}


def register() -> None:
    from . import suggestions

    suggestions.register(ACTION, _yes)


register()
