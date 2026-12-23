"""The live view's password: made when it is first needed, typed once on each phone.

The link's token is good for one question, but anyone the link reaches could use it. The password is what a passed-on
link doesn't have. It is kept in the config folder, readable by the owner only, and never written to a log or a message:
``black-box errand password`` shows it. A phone that gave it gets a cookie made from it, so a new password signs every
phone out.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path

from ..config import config_dir, write_whole

NAME = "view-password"
COOKIE = "black-box-view"
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike
DAYS = 180  # how long a phone stays signed in
TRIES = 5  # wrong ones in a row, and then a wait
WAIT = 60.0  # seconds, twice as long each time


def path() -> Path:
    return config_dir() / NAME


def _bare(text: str) -> str:
    return re.sub(r"[\s-]+", "", text).casefold()


def password(new: bool = False) -> str:
    """The password, made now when there is none. new: another one, which signs every phone out."""
    if not new:
        try:
            kept = path().read_text(encoding="utf-8").strip()
            if len(_bare(kept)) >= 12:
                return kept
        except OSError:
            pass
    made = "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(4))
    path().parent.mkdir(parents=True, exist_ok=True)
    if new:
        write_whole(path(), made + "\n")
        return made
    try:  # two errands at once make one password: the first file there counts
        with os.fdopen(os.open(path(), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
            fh.write(made + "\n")
        return made
    except FileExistsError:
        time.sleep(0.1)
        kept = path().read_text(encoding="utf-8").strip()
        return kept if len(_bare(kept)) >= 12 else password(new=True)


def _mark() -> str:
    return hmac.new(_bare(password()).encode(), b"black-box live view", hashlib.sha256).hexdigest()


def cookie() -> str:
    """The Set-Cookie line for a phone that gave the password."""
    return f"{COOKIE}={_mark()}; Path=/; Max-Age={DAYS * 86400}; HttpOnly; SameSite=Lax"


def known(header: str | None) -> bool:
    """Whether a request's Cookie header is from a phone that gave it. Split by hand: cookies of other pages on this
    computer come along, and one that isn't well formed makes SimpleCookie drop them all."""
    pairs = (part.strip().partition("=") for part in (header or "").split(";"))
    return any(name == COOKIE and hmac.compare_digest(value.encode("utf-8", "replace"), _mark().encode()) for name, _, value in pairs)


class Door:
    """Checks what is typed, and makes a guesser wait."""

    def __init__(self):
        self.wrong, self.shut_until, self.wait = 0, 0.0, WAIT

    def shut(self) -> bool:
        return time.monotonic() < self.shut_until

    def opens(self, typed: str) -> bool:
        if self.shut():
            return False
        if hmac.compare_digest(_bare(typed).encode(), _bare(password()).encode()):
            self.wrong = 0
            return True
        self.wrong += 1
        if self.wrong >= TRIES:
            self.wrong, self.shut_until, self.wait = 0, time.monotonic() + self.wait, self.wait * 2
        return False
