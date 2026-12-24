"""Where an errand talks to the owner: the black-box chat for a real errand, a file for the bench and tests.

A question goes out as a suggestion ("... (yes / no)"), under a picture of the page, so the owner answers it the way they answer every other one,
and `answer_suggestion` in the chat passes a yes on (the "errand" action below). A no, a choice or anything else
comes through `errand_answer`, or shows as the suggestion being declined.
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import ANSWER, QUESTION, codes, read_json, write_json

ON_IT = "Reply with only \"On it.\" What comes next arrives here by itself."
CAPTION_CHARS = 900  # longer text goes as a message after the picture, not cut


def headed(name: str, text: str) -> str:
    """"Lampuka: booked for 20:00", without the name when the text starts with it already."""
    name = " ".join(str(name or "").split())
    return f"{name}: {text}" if name and not re.match(re.escape(name) + r"(?!\w)", text, re.IGNORECASE) else text


class Channel:
    hands_off = False  # whether the owner can sign in or solve a captcha in the errand's browser right now
    label = ""  # the errand's name, heading what it sends

    def post(self, text: str) -> bool:
        raise NotImplementedError

    def post_image(self, path: Path, caption: str) -> bool:
        raise NotImplementedError

    def post_unkept(self, text: str) -> bool:
        """A message with a secret in it (a login's link): it is noted nowhere on this side, not even in the process list."""
        return False

    def say(self, text: str, image: Path | None) -> bool:
        """A message, under a picture when there is one."""
        return self.post_image(image, text) if image else self.post(text)

    def offer(self, text: str, question: str, data: dict, key: str, image: Path | None, expires: datetime) -> bool:
        """A message that ends with a question whose yes starts an errand (next_step.py)."""
        return self.say(f"{text} {question} (yes / no)", image)

    def ask(self, folder: Path, n: int, text: str, choices: list[str], image: Path | None,
            expires: datetime, link: str = "") -> str:
        """Puts the question to the owner; returns the suggestion's id ("" when there is none). link is the live
        view, for something only the owner may do (a captcha, a sign-in)."""
        raise NotImplementedError

    def answer_state(self, sid: str) -> str:
        """"open", "accepted", "declined" or "gone" (expired or dropped)."""
        return "open"

    def close(self, sid: str) -> None:
        """The question is over (answered, timed out or stopped): a later yes in the chat mustn't land on it."""


class FileChannel(Channel):
    """Writes what would go to the chat into outbox.jsonl in the errand's folder. The bench harness and tests read
    it, and answer by writing answer.json."""

    def __init__(self, folder: Path, hands_off: bool = False):
        self.folder = Path(folder)
        self.hands_off = hands_off

    def _out(self, **item) -> bool:
        item["t"] = datetime.now().isoformat(timespec="seconds")
        with open(self.folder / "outbox.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
        return True

    def post(self, text: str) -> bool:
        return self._out(kind="text", text=text)

    def post_image(self, path: Path, caption: str) -> bool:
        return self._out(kind="image", path=str(path), text=caption)

    def post_unkept(self, text: str) -> bool:
        return self._out(kind="text", text="(a message that isn't kept)")

    def ask(self, folder, n, text, choices, image, expires, link="") -> str:
        self._out(kind="question", n=n, text=text, choices=choices, image=str(image or ""), link=link)
        return ""


class LiveChannel(Channel):
    """The black-box chat in wrong-number, and suggestions in the data folder."""

    def __init__(self, data: Path, chat: str = "", command: str = "", send=None):
        from ..schedule import CHAT, wrong_number_sender

        self.data = Path(data)
        self.chat = chat or CHAT
        self.exe = command or shutil.which("wrong-number") or str(Path.home() / ".local" / "bin" / "wrong-number")
        self._send = send or wrong_number_sender(self.chat, self.exe)

    def post(self, text: str) -> bool:
        return self._send(text)

    def post_image(self, path: Path, caption: str) -> bool:
        """The picture with the text as its caption; text too long for a caption follows the picture whole. Noted like
        any other message (post does that itself), so the chat's Claude is shown it too."""
        from .. import posted, taps
        from ..schedule import CHAT

        short = len(caption) <= CAPTION_CHARS
        if short and self.chat == CHAT and taps.post(self.exe, caption, path):
            posted.record(caption)
            return True
        try:
            result = subprocess.run([self.exe, "send", str(path), "--chat", self.chat]
                                    + (["--caption", caption] if short else []),
                                    capture_output=True, text=True, check=False, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return self.post(caption)
        if result.returncode != 0 or not short:
            return self.post(caption)
        if self.chat == CHAT:
            posted.record(caption)
        return True

    def post_unkept(self, text: str) -> bool:
        try:
            return subprocess.run([self.exe, "notify", "--chat", self.chat], input=text, capture_output=True, text=True, check=False,
                                  timeout=60).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def offer(self, text, question, data, key, image, expires) -> bool:
        from .. import suggestions
        from ..store import Store
        from .next_step import ACTION

        store, key = Store(self.data), key.casefold()
        suggestions.add(store, ACTION, f"{text} {question} (yes / no)", data, key, expires=expires, source="errand")
        mine = next((i for i in suggestions._load(store) if i["key"] == key), None)
        if mine is None or not suggestions.is_open(mine, datetime.now()):
            return self.say(text, image)
        return bool(mine.get("pushed") or suggestions.push_new(store, lambda t: self.say(t, image), only=mine["id"]))

    def ask(self, folder, n, text, choices, image, expires, link="") -> str:
        from .. import suggestions
        from ..store import Store

        store = Store(self.data)
        if link:  # nothing to say yes to: the link, and Done on its page
            self.post(f"🧭 {text}\n👉 <{link}>\nThen tap Done there. It opens with Tailscale on, until "
                      f"{self._clock(expires)}.")
            return ""
        options = " / ".join([*choices, "no"]) if choices else "yes / no"
        text = f"🧭 {text} I'll wait until {self._clock(expires)}."
        if choices or (read_json(Path(folder) / QUESTION) or {}).get("kind") not in ("info", codes.KIND, "scan"):
            text += f" ({options})"  # "Which size do you take?" isn't answered by a yes
        item = suggestions.add(store, "errand", text,
                               {"folder": str(folder), "n": n, "choices": choices},
                               key=f"errand|{Path(folder).name}|{n}", expires=expires, source="errand")
        if item is None:
            self.say(text, image)
            return ""
        try:
            suggestions.push_new(store, lambda t: self.say(t, image), only=item["id"])
        except Exception:
            with contextlib.suppress(Exception):  # nobody will wait for it, so it isn't sent later either
                self.close(item["id"])
            raise
        return item["id"]

    def _clock(self, when: datetime) -> str:
        """A time on the owner's clock, where they are."""
        from .. import travel

        return f"{travel.local(when, travel.owner_zone(self.data)):%H:%M}"

    def answer_state(self, sid: str) -> str:
        from .. import suggestions
        from ..store import Store

        for item in suggestions._load(Store(self.data)):
            if item["id"] == sid:
                if item.get("state") == "accepted":
                    return "accepted"
                if item.get("state") == "declined":
                    return "declined"
                return "open" if suggestions.is_open(item, datetime.now()) else "gone"
        return "gone"

    def close(self, sid: str) -> None:
        from .. import suggestions
        from ..store import Store

        if sid:
            suggestions.settle(Store(self.data), sid, "closed")


# the chat side: answer_suggestion's yes

def still_waits(question: dict, answer: str) -> str:
    """What to say to a bare yes or 👍 where it answers nothing, so the errand goes on waiting, or "". A question for a code
    needs the code, and a QR code is watched on the page itself."""
    from .session import plain_yes

    if question.get("kind") not in (codes.KIND, "scan") or not plain_yes(answer):
        return ""
    return ("Not passed on, and the errand still waits: it needs the code itself. When they send it, call errand_answer with it."
            if question["kind"] == codes.KIND else
            "Not passed on, and the errand still waits: it sees by itself when the code is scanned. If they say that it is done, "
            "or that it doesn't work, call errand_answer with that.")


def _errand_yes(store, item: dict, now: datetime, have_calendar: bool) -> dict:
    data = item.get("data") or {}
    folder = Path(str(data.get("folder", "")))
    from .chat import is_running

    question = read_json(folder / QUESTION) or {}
    if not (folder / "run.json").exists() or not is_running(folder) or question.get("n") != data.get("n"):
        return {"done": "Nothing was done: that question had closed. When the errand has ended because nobody answered, "
                        "call follow_up_errand now to take it up again: it asks once more before its last step. Else "
                        "see errand_status."}
    if waits := still_waits(question, "yes"):
        return {"done": waits}
    write_json(folder / ANSWER, {"n": data.get("n"), "answer": "yes", "at": now.isoformat(timespec="seconds")})
    return {"done": "The errand has the yes and carries on.", "say": ON_IT}


def register() -> None:
    from .. import suggestions

    if "errand" not in suggestions.ACTIONS:
        suggestions.register("errand", _errand_yes)


register()


def wait_answer(folder: Path, n: int, channel: Channel, sid: str, stop_file: Path, limit: float,
                sleep=time.sleep, clock=time.monotonic, more=None, watch=None) -> str:
    """The owner's answer to question n: their words, "no" when they said no or let it lapse, "" when it timed out,
    or "stop" when they stopped the errand. more says, when the time is up, how many seconds to go on for (the owner is
    in the middle of it). watch is called each second and says whether there is nothing left to wait for."""
    end = clock() + limit
    while clock() < end or (extra := more() if more else 0):
        if clock() >= end:
            end = clock() + extra
        if stop_file.exists():
            return "stop"
        got = read_json(folder / ANSWER) or {}
        if got.get("n") == n and str(got.get("answer", "")).strip():
            return str(got["answer"]).strip()
        if sid:
            state = channel.answer_state(sid)
            if state == "declined":
                return "no"
            if state == "gone":
                return ""
        if watch and watch():
            return ""
        sleep(1.0)
    return ""


EXPIRES = timedelta(hours=2)
