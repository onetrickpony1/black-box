"""A QR code that a page shows for an app of the owner's: it goes to them in the chat, large and by itself, and the page is
watched until it moves on.

Such a code runs out, and the page mostly notices by itself that it was scanned. So the picture goes at once, a new one when
the page shows another code (NEW times at most), and the errand carries on without an answer once the code is gone. The
browser stays on the page all the while: nothing is clicked or loaded again.

The code opens a login, so its picture isn't kept: the file goes once it is sent, and a screenshot it can be seen on goes at the
next step. `forget` takes out what is left when Claude has ended.
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import QUESTION, STATE, codes, qr, read_json

log = logging.getLogger(__name__)

KIND = "scan"  # of ask_owner
FILE = "scan.png"
WAIT = 15 * 60  # seconds the question waits: a page can keep one code this long
NEW = 4  # new codes sent after the first one, for one question
MOST = 12  # pictures of codes in one errand
EVERY = 2  # seconds between two looks at the page
GONE = 3  # looks without it before the code counts as gone: a page can blink
BEFORE = 12  # screenshots from before the question that are looked through for the code

ON = "I carry on by myself once the page does."
PHOTOS = "On this phone only: save it to Photos and press and hold the code, which some apps allow."
HOW = f"Scan it with the app from another screen. {PHOTOS} {ON}"
LINKED = f"The link for this phone comes next; the picture is for scanning from another screen. {ON}"  # instead of HOW, with a link
WHERE = "Not asked: give x and y too, the middle of the QR code on the screenshot."
NOT_THERE = ("Not asked yet: no whole QR code can be read at ({}, {}). Scroll until all of it shows, take a screenshot and ask again with "
             "its middle as x and y. If it is another kind of code, ask again just the same: the whole screen is sent then.")
CAPTCHA = "Not asked: that is a human check. Use kind 'captcha'."
ENOUGH = ("Not asked: this errand has sent the owner enough codes. Call finish with outcome 'needs_owner' and say that the login "
          "wasn't finished.")
OVER = {
    "gone": ("The code is gone from the page: it was scanned, or it ran out. Look at the screenshot. If the page went on, carry on. If it "
             "waits for them to confirm in their app, stay on it: wait, and don't load it again. If it says that the code ran "
             "out, get a new one with the page's own button and ask again with kind 'scan'."),
    "often": (f"The page has shown {NEW + 1} codes, and none was scanned. Ask with kind 'info' whether they are ready to scan one, and only "
              "then show the next with kind 'scan'.")}
NO_YES = " None of this is a yes to a final step."


def heard(said: str, no: bool) -> str:
    """What to do with an answer to a code that was shown."""
    if no:
        return (f"The owner answered: {said}. If scanning didn't work, look whether the page has another way in (a button that opens "
                "the app on this device, a code to type) and tell them about it. If there is none, call finish with outcome "
                "'needs_owner'. If they don't want this errand at all, with 'declined'." + NO_YES)
    return (f"The owner answered: {said}. If that means it is scanned, stay on this page, wait and take a screenshot: it goes on by "
            "itself. Don't load it again. If they say it didn't work, look whether the page has another way in and tell them about it."
            + NO_YES)


class Shown:
    """One code that was sent to the owner, and the page it is on."""

    def __init__(self, folder: Path, desktop, code: qr.Code | None, host_of, send):
        """host_of: the page's site, by its address. send(path, code): sends a new code's picture; whether it went."""
        self.file, self.desktop, self.code = Path(folder) / FILE, desktop, code
        self.host_of, self.send = host_of, send
        self.address = desktop.url()
        self.sent, self.missing, self.calls = 0, 0, 0
        self.next: tuple[str, ...] = ()
        self.over = ""  # why the wait ended by itself: a key of OVER

    def save(self) -> Path:
        """The picture for the owner: the code drawn large, or the whole screen when it can't be read."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        (self.code.picture() if self.code else self.desktop.picture()).save(self.file, "PNG")
        return self.file

    def done(self) -> None:
        self.file.unlink(missing_ok=True)

    def look(self) -> bool:
        """For wait_answer, about once a second: whether there is nothing left to wait for."""
        self.calls += 1
        if self.calls % EVERY:
            return False
        try:
            self.over = self._look()
        except Exception as exc:  # noqa: BLE001 - the page may be loading: look again
            log.warning("couldn't look at the code on the page: %s", type(exc).__name__)
        return bool(self.over)

    def _look(self) -> str:
        now = self.desktop.url()
        if now and (self.host_of(now) != self.host_of(self.address) or not self.code and now != self.address):
            return "gone"
        if not self.code:
            return ""
        image = self.desktop.picture()
        found = qr.find(image, *self.code.middle) or qr.anywhere(image, self.code.rows)
        if not found:
            self.missing += 1
            return "gone" if self.missing >= GONE else ""
        self.missing = 0
        if found.rows == self.code.rows:
            self.code = found  # it may have moved
            return ""
        if found.rows != self.next:  # seen twice, so not one that is still being drawn
            self.next = found.rows
            return ""
        if self.sent >= NEW:
            return "often"
        self.sent += 1
        old, self.code = self.code, found
        try:
            if not self.send(self.save(), found):
                self.code = old  # it is tried again at a next look
        finally:
            self.done()
        return ""


def shows(path: Path) -> bool:
    """Whether a QR code can be seen on a screenshot."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            return qr.shows(image)
    except (OSError, ValueError):
        return False


def drop(folder: Path, last: int = BEFORE) -> None:
    """Deletes the newest screenshots that show a code."""
    for shot in sorted((Path(folder) / "shots").glob("*.jpg"))[-last:]:
        if shows(shot):
            shot.unlink(missing_ok=True)


def was_shown(folder: Path) -> bool:
    return bool((read_json(Path(folder) / STATE) or {}).get(KIND)) or (read_json(Path(folder) / QUESTION) or {}).get("kind") == KIND


def forget(folder: Path) -> None:
    """Takes the pictures of a code out of an errand's folder, those in Claude's own stream included, once nothing writes there
    any more. An errand that showed none is left as it is."""
    folder = Path(folder)
    if not was_shown(folder):
        return
    (folder / FILE).unlink(missing_ok=True)
    drop(folder)
    if lines := codes._read(folder / "claude.jsonl"):
        codes._rewrite(folder / "claude.jsonl", [codes._wiped(line, []) for line in lines])
