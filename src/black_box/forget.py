"""`!forget 10 minutes`: everything black-box took in during that time is gone, as if it hadn't happened.

Unlike `forget` in the chat (one filing, which the history still has), nothing of it is kept: the files, the git
history, the search index, the errands, the chat's own conversation and any backup made since. It can't be undone.

- What was filed in that time goes. What was changed goes back to how it was, line by line. What was deleted stays
  deleted: forgetting must never bring something back.
- What only says when things happened (mail, the day's records) loses the lines from that time.
- The history is cut at the last commit before it, and what is left now becomes one new commit.
- The stretch itself is remembered (`forgotten.py`), so tonight's diary doesn't collect it again.
- The data folder is first, and all of it or nothing: when a file in it can't be done, everything is put back. What is
  made from it or kept beside it comes after, each on its own, and what couldn't be done is said.

wrong-number runs this for `!forget` with Claude stopped, since a running Claude would still have the conversation
in its head and write it back.
"""

from __future__ import annotations

import csv
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import ahead, calendar, checks, forgotten, loose_ends, money, outbox, plans, said, texts
from .config import Config, config_dir
from .store import GIT_ID, NOTE_KINDS, REFILED, FilingError, Store, _readable, plural

ASKED_AT = "WRONG_NUMBER_ASKED_AT"  # when `!forget` was sent (seconds), from wrong-number
CHAT_FILES = "WRONG_NUMBER_FILES"  # the folder with the files sent in that chat
CONFIRM_OVER = timedelta(days=1)  # longer than this needs a "yes": "10 days" for "10 minutes" is one slip
STOP_WAIT = 60  # seconds a running errand has to stop
TICK_WAIT = 600  # and the minute timer to finish what it is doing (a mail check, a journal page)

# setup and settings, not memory
KEEP = ("AGENTS.md", ".gitignore", ".mcp.json", "schedule.json")
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45}
UNITS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "mins": 60, "minute": 60,
         "minutes": 60, "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600, "d": 86400, "day": 86400,
         "days": 86400, "w": 604800, "week": 604800, "weeks": 604800}
FILLER = {"the", "last", "past", "and", "of", "everything", "from", "in"}
HOW = "Say how long, such as `!forget 10 minutes`, `!forget 2 hours` or `!forget today`."
LEDGER = "receipts/receipts.csv"
BY_HAND = "Kept what changed by hand"
BULLET = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\[[ xX]\]\s*)?(?:\d{4}-\d{2}-\d{2}:\s)?")  # what a line starts with
LINKS = re.compile(r"\[\[[^\]]*\]\]")
DAY = re.compile(r"## \d{4}-\d{2}-\d{2}")
FIELD = re.compile(r"[a-z_]+: |# ")
JOURNAL = re.compile(r"journal/\d{4}/\d{2}/(\d{4}-\d{2}-\d{2})\.md")


def period(words: list[str], now: datetime) -> timedelta:
    """"10 minutes", "10m", "1h30", "2 hours and 5 min", "half an hour", "today". Raises FilingError, with how to say
    it, for anything else."""
    text = " ".join(words).casefold().strip(" .!")
    if text == "today":
        return now - now.replace(hour=0, minute=0, second=0, microsecond=0)
    text = re.sub(r"\bhalf an? ", "0.5 ", text)
    text = re.sub(r"(\d)h(\d+)$", r"\1h \2m", text)
    tokens = [t for t in re.findall(r"\d+(?:\.\d+)?|[a-z]+(?:-[a-z]+)*|\S", text) if t not in FILLER and t != ","]
    total, number = 0.0, None
    for token in tokens:
        if number is None and (token in NUMBERS or token[0].isdigit()):
            number = float(NUMBERS.get(token, 0) or token)
        elif token in UNITS and (number is not None or total == 0 and len(tokens) == 1):
            total += (1 if number is None else number) * UNITS[token]  # "the last hour"
            number = None
        else:
            raise FilingError(f"I didn't understand \"{' '.join(words)}\", so nothing was forgotten. {HOW}")
    if number is not None:
        raise FilingError(f"{number:g} what? Nothing was forgotten. {HOW}")
    if not total:
        raise FilingError(HOW)
    try:
        now - timedelta(seconds=total)
    except OverflowError:
        raise FilingError(f"That's longer than I've been here. Nothing was forgotten. {HOW}") from None
    return timedelta(seconds=total)


def when(at: datetime, now: datetime) -> str:
    return f"{at:%H:%M}" if at.date() == now.date() else f"{at:%H:%M} on {at:%a} {at.day} {at:%b}"


def changed_at(path: Path) -> datetime:
    """When the file last changed here. Not its modified time: a copied photo brings an old one along."""
    return datetime.fromtimestamp(path.lstat().st_ctime)


@dataclass
class Report:
    start: datetime
    until: datetime
    filings: int = 0
    reminders: int = 0
    emails: int = 0
    errands: int = 0
    chat: bool = False
    rewritten: list[date] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # what the owner should know went differently
    whole: bool = True  # False when something of it is still there

    def text(self) -> str:
        counts = [plural(n, word) for n, word in ((self.filings, "filing"), (self.reminders, "reminder"),
                                                  (self.emails, "email"), (self.errands, "errand")) if n]
        if self.chat:
            counts.append("what we said here")
        what = (", ".join(counts[:-1]) + " and " + counts[-1] if len(counts) > 1 else "".join(counts)) or \
            "nothing was filed then"
        head = "Forgotten: everything" if self.whole else "Forgotten, but not all of it: what came in"
        out = [f"{head} from {when(self.start, self.until)} to {when(self.until, self.until)} "
               f"({what}). This can't be undone."]
        if self.rewritten:
            out.append("I wrote the journal again without it for "
                       + ", ".join(f"{d.day} {d:%b}" for d in self.rewritten) + ".")
        out += self.notes
        left = "The messages stay on your phone until you delete them there"
        out.append(left + (", and the emails stay in Gmail." if self.emails else "."))
        return "\n".join(out)

    def then(self, what: str, step: Callable, *args) -> object:
        """Runs a step after the data folder's. One that fails doesn't hold up the others, and is said."""
        try:
            return step(*args)
        except Exception as exc:  # noqa: BLE001 - whatever it is, the rest still has to go
            self.whole = False
            self.notes.append(f"⚠️ Still there: {what} ({type(exc).__name__}: {exc}). Send it again for a slightly longer "
                              "time.")
            return None


def forget_period(store: Store, words: list[str], cfg: Config, now: datetime | None = None,
                  asked: datetime | None = None, home: Path | None = None, chat_files: Path | None = None) -> str:
    """Forgets from `words` before `asked` (when the owner sent it) up to now. Returns what to tell the owner."""
    live = now is None
    now = now or datetime.now()
    asked = min(asked or now, now)
    sure = bool(words) and words[-1].casefold().strip(".!") == "yes"
    words = words[:-1] if sure else words
    long = period(words, asked)
    start = asked - long
    if long > CONFIRM_OVER and not sure:
        return (f"That's everything since {when(start, now)}, and it can't be undone. Nothing is forgotten yet. "
                f"If you're sure, send `!forget {' '.join(words)} yes`.")
    if not _base(store, start):
        raise FilingError(f"I have no history from before {when(start, now)}, so that would be everything. Nothing "
                          "was forgotten: say a shorter time.")
    home = home or Path.home()
    with _tick_paused():
        report = Report(start, now)
        errands = _errands(store, report)  # first: one still running would file its result afterwards
        report.until = datetime.now() if live else now  # and whatever came in while they stopped
        with store.locked():
            forgotten.add(start, report.until)
            try:
                pages = _files(store, report)
            except BaseException:
                forgotten.take_back(start, report.until)
                raise
            report.then("the old versions in the folder's history", _prune, store, start)
        if errands:
            report.then("the errands", _delete, errands)
            report.then("where the errands' browser went", _browser)
        report.chat = bool(report.then("what we said here", _conversation, home / ".claude", store.root, start))
        if chat_files is not None:
            report.then("the files sent here", _sent_files, chat_files, start)
        report.then("when you came and went", _presence, start, report.until)
        report.then("what I posted", _posted, start)
        for what, part in (("what I said", said), ("calendar events", calendar), ("what I looked up ahead", ahead),
                           ("messages to people", texts), ("emails to send", outbox)):
            report.then(what, part.forget, start, _since)
        report.then("the search index", _index, store)
        _backups(store, cfg, report)
        report.then("the timeline or the journal", _journal, store, cfg, pages, report)
    return report.text()


@contextmanager
def _tick_paused():
    """Holds the minute timer's lock, so no mail check, reminder or journal page runs in the middle of this."""
    path = config_dir() / "tick.lock"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path, "a+") as fh:
        if os.name != "nt":
            import fcntl

            deadline = time.monotonic() + TICK_WAIT
            while True:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise FilingError("black-box has been busy for ten minutes (a mail check or the journal), so "
                                          "nothing was forgotten yet. Send it again in a while.") from None
                    time.sleep(0.5)
        yield


# errands

def _errands(store: Store, report: Report) -> list[Path]:
    """Stops the errands from then, and gives their folders."""
    from .errand_runner import RUN, STATUS, STEPS, STOP, chat, is_check, read_json

    root = store.root / "errands"
    mine = []
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        if not folder.is_dir():
            continue
        times = [(read_json(folder / RUN, {}) or {}).get("created"),
                 (read_json(folder / STATUS, {}) or {}).get("ended")]
        if (folder / STEPS).exists():
            times.append(datetime.fromtimestamp((folder / STEPS).stat().st_mtime).isoformat())
        if chat.is_running(folder) or any(_since(t, report.start) for t in times):
            mine.append(folder)
    pids = []
    for folder in mine:
        if chat.is_running(folder):
            (folder / STOP).write_text(datetime.now().isoformat(timespec="seconds") + "\n", encoding="utf-8")
            pids.append((read_json(folder / STATUS, {}) or {}).get("pid"))
    deadline = time.monotonic() + STOP_WAIT
    # until the process is gone: it says "done" before it has written its line in notes/errands.md
    while any(chat.is_running(f) for f in mine) or any(p and chat._alive(p) for p in pids):
        if time.monotonic() > deadline:
            raise FilingError("an errand is still stopping, so nothing was forgotten yet. Send it again in a minute.")
        time.sleep(0.5)
    report.errands = sum(not is_check(read_json(f / RUN, {}) or {}) for f in mine)
    return mine


def _delete(folders: list[Path]) -> None:
    for folder in folders:
        shutil.rmtree(folder)


def _browser() -> None:
    """Clears where the errands' browser went and what it typed; not the sign-ins."""
    from .errand_runner.runner import PROFILE, firefox_has

    profile = config_dir() / PROFILE
    if profile.is_dir() and not firefox_has(profile):
        for name in ("places.sqlite", "favicons.sqlite", "formhistory.sqlite"):
            for path in profile.glob(name + "*"):
                path.unlink(missing_ok=True)
        for name in ("cache2", "sessionstore-backups"):
            shutil.rmtree(profile / name, ignore_errors=True)
        (profile / "sessionstore.jsonlz4").unlink(missing_ok=True)


def _since(stamp, start: datetime) -> bool:
    """Whether an ISO time is in the forgotten stretch. One kept to the minute counts by its minute."""
    try:
        at = datetime.fromisoformat(str(stamp))
    except ValueError:
        return False
    if at.tzinfo is not None:
        at = at.astimezone().replace(tzinfo=None)
    return at >= (start.replace(second=0, microsecond=0) if len(str(stamp)) <= 16 else start.replace(microsecond=0))


def _lines(text: str) -> list[str]:
    """The lines of a file with one JSON object to a line, each with its end. splitlines() would also break them at the
    line separator (U+2028) that a page's title or a message can hold, and neither half is JSON."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


# the chat's own conversation

def _is_prompt(row: dict) -> bool:
    if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain") or row.get("isCompactSummary"):
        return False
    content = (row.get("message") or {}).get("content")
    return isinstance(content, str) or (isinstance(content, list) and not any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def cut_at(rows: list[dict], start: datetime) -> int | None:
    """The line of a transcript to cut it at, or None when it has nothing from the stretch. A turn that was under
    way at the start goes whole, so the conversation still ends on a finished answer and can carry on."""
    first = next((n for n, r in enumerate(rows) if r.get("timestamp") and _since(r["timestamp"], start)), None)
    if first is None:
        return None
    after = next((n for n in range(first, len(rows)) if _is_prompt(rows[n])), len(rows))
    cut = first
    if any(rows[n].get("type") in ("user", "assistant") for n in range(first, after)):
        cut = next((n for n in range(first - 1, -1, -1) if _is_prompt(rows[n])), 0)
    while cut and rows[cut - 1].get("type") == "queue-operation":  # it holds the prompt's text as well
        cut -= 1
    return cut


def _conversation(claude: Path, root: Path, start: datetime) -> bool:
    """Cuts the chat's transcripts (Claude sessions in the data folder, no other project's) at the start."""
    folder = claude / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root))
    cut_any = False
    for path in sorted(folder.glob("*.jsonl")) if folder.is_dir() else []:
        lines = _lines(path.read_text(encoding="utf-8", errors="replace"))
        rows = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            rows.append(row if isinstance(row, dict) else {})
        cut = cut_at(rows, start)
        if cut is not None:
            cut_any = True
            if any(_is_prompt(r) for r in rows[:cut]):
                tmp = path.with_name(path.name + ".tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.writelines(lines[:cut])
                os.replace(tmp, path)
            else:
                path.unlink()
        for extra in (folder / path.stem, claude / "file-history" / path.stem):  # long results, files it edited
            _sent_files(extra, start)
    _sent_files(folder / "memory", start)  # Claude's own notes: one it changed then goes whole, having no history
    return cut_any


def _sent_files(folder: Path, start: datetime) -> None:
    for path in sorted(folder.rglob("*")) if folder.is_dir() else []:
        if path.is_file() and not path.is_symlink() and changed_at(path) >= start:
            path.unlink()


# the data folder and its history

def _base(store: Store, start: datetime, ref: str = "HEAD") -> str:
    """The last commit from before the stretch, "" when there is none."""
    return store._git("rev-list", "-1", f"--before={start.astimezone().isoformat()}", ref, "--").stdout.strip()


def _show(store: Store, base: str, path: str) -> bytes:
    return store._git("cat-file", "blob", f"{base}:{path}", raw=True).stdout


def _write(store: Store, path: str, data: bytes) -> None:
    target = store.root / path
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def before(old: str, *since: str) -> str:
    """What is left of `old`, given each version of the file since: what was added goes, what was changed goes back, and
    what was deleted stays deleted. Followed version by version, a line that went in one filing isn't taken for the line
    that another filing put in its place."""
    first = old.splitlines(keepends=True)
    now: list[tuple[str, int | None]] = [(line, n) for n, line in enumerate(first)]  # and which line of old it is
    gone: dict[str, list[int]] = {}
    for text in since:
        step: list[tuple[str, int | None]] = [(line, None) for line in text.splitlines(keepends=True)]
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [line for line, _ in now], [line for line, _ in step],
                                                           autojunk=False).get_opcodes():
            free = list(range(j1, j2))
            for i in range(i1, i2):
                line, n = now[i]
                if tag == "equal":
                    j = j1 + i - i1
                else:
                    like = [(_ratio(line, step[j][0]), -j) for j in free if _alike(line, step[j][0])]
                    j = -max(like)[1] if like else None
                if j is None:
                    if n is not None:
                        gone.setdefault(line, []).append(n)
                    continue
                free.remove(j)
                step[j] = (step[j][0], n)
        for j, (line, n) in enumerate(step):
            if n is None and gone.get(line):  # it only moved, or was brought back
                step[j] = (line, gone[line].pop(0))
        now = step
    return "".join(first[n] for n in sorted(n for _, n in now if n is not None))


def _state_before(old: str, new: str) -> str:
    """The same for a file of settings or state: any line in the place of another is that one changed."""
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    return "".join("".join(a[i1:i2]) for tag, i1, i2, _, _ in difflib.SequenceMatcher(None, a, b, autojunk=False)
                   .get_opcodes() if tag in ("equal", "replace"))


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _alike(old: str, new: str) -> bool:
    """Whether a line is clearly another one changed: ticked off, corrected, added to, or with its link elsewhere."""
    if (top := FIELD.match(old)) and new.startswith(top[0]):
        return True  # a field at the top of a note, or its title
    if DAY.match(old) or DAY.match(new):
        return old == new
    a, b = (" ".join(LINKS.sub("", BULLET.sub("", line)).casefold().split()) for line in (old, new))
    if a == b:
        return bool(old.strip())
    if not a or not b:
        return False
    one, two = re.findall(r"\w+", a), re.findall(r"\w+", b)
    if min(len(one), len(two)) < 3 and (  # few words, or a language that doesn't part them
            _ratio(a, b) > 0.7 or re.search(rf"(?<![a-z]){re.escape(a)}(?![a-z])", b)):
        return True
    same = sum(m.size for m in difflib.SequenceMatcher(None, one, two, autojunk=False).get_matching_blocks())
    return bool(same) and (same == len(one) or same / (len(one) + len(two)) > 0.3)


@dataclass
class Past:
    """What became of each file since the last commit before the stretch, by its path then."""
    now_at: dict[str, str] = field(default_factory=dict)  # where one that moved is now, "" for one that was deleted
    blobs: dict[str, list[str]] = field(default_factory=dict)  # what git calls each version of it since
    new: set[str] = field(default_factory=set)  # paths where another file is now, made since or moved there


def _past(store: Store, base: str) -> Past:
    """Follows the files through each commit since. The end result alone doesn't tell a file that moved from one that was
    deleted and filed again, but the commits do: a move takes it away and puts it back in one."""
    past = Past()
    here: dict[str, str] = {}  # a path now -> the path it had then, "" for a new file
    gone: dict[str, tuple[str, str]] = {}  # the same for what was deleted, with its blob
    subject, changes = "", []

    def end() -> None:
        put = {path: new for status, _, new, path in changes if status == "A"}
        to = REFILED.fullmatch(subject)
        taken, moves = {to[2]} if to else set(), {}
        for status, blob, _, path in changes:
            if status != "D":
                continue
            was = here.pop(path, path)
            name = path.rpartition("/")[2]
            there = to[2] if to and path == to[1] and to[2] in put else next(
                (p for p, b in put.items() if b == blob and p not in taken), "") or next(  # or moved by hand and edited
                (p for p in put if p.endswith("/" + name) and p not in taken and p not in subject), "")
            taken.add(there)
            here[path] = ""
            if there:
                moves[there] = was
            else:
                gone[path] = (was, blob)
            if was:
                past.now_at[was] = there
        for status, _, blob, path in changes:
            if status == "A":
                was = moves.get(path, "")
                if path in gone and not was and (subject.startswith("Brought back ")
                                                 or subject == BY_HAND and gone[path][1] == blob):
                    was = gone.pop(path)[0]
                here[path] = was
                if was:
                    past.now_at[was] = path
            if status != "D" and (was := here.get(path, path)):
                past.blobs.setdefault(was, []).append(blob)

    tokens = iter(store._git("log", "--reverse", "--raw", "--no-renames", "--no-abbrev", "-z", "--format=>%s",
                             f"{base}..HEAD").stdout.split("\0"))
    for token in tokens:
        token = token.lstrip("\n")
        if token.startswith(">"):
            end()
            subject, changes = token[1:], []
        elif token.startswith(":"):
            _, _, old, new, status = token.split()
            changes.append((status[0], old, new, next(tokens)))
    end()
    past.new = {path for path, was in here.items() if was != path and (store.root / path).exists()}
    return past


def _files(store: Store, report: Report) -> list[date]:
    """Takes the stretch out of the data folder. Returns the days whose journal page went and has to be written again.
    When that fails halfway, everything in the folder is put back as it was."""
    base = _base(store, report.start)
    at = [""]  # the file it is busy with
    try:
        store.commit(BY_HAND)  # so the history has all of it, should this fail or be cut off
    except subprocess.CalledProcessError as exc:
        raise FilingError(f"git couldn't note how the data folder is now, so nothing was forgotten: "
                          f"{exc.stderr.strip()[-200:]}") from exc
    whole = store._git("rev-parse", "--short=12", "HEAD").stdout.strip()
    try:
        return _take_out(store, report, base, at)
    except BaseException as exc:
        try:
            _put_back(store, base)
        except (OSError, subprocess.CalledProcessError):
            raise FilingError(f"that stopped halfway at {_readable(at[0]) or 'the start'}, and I couldn't put the data "
                              "folder back. Nothing is lost, as its history still has everything. Run "
                              f"`git -C {store.root} checkout {whole} -- .` on the computer, then send it again") from exc
        if not isinstance(exc, Exception):
            raise
        what = f"{_readable(at[0])} couldn't be done" if at[0] else "it couldn't be done"
        raise FilingError(f"{what} ({type(exc).__name__}: {exc}), so nothing was forgotten: everything is as it was. "
                          "Send it again for a slightly longer time, and if it stops there again, look at that file on "
                          "the computer") from exc


def _put_back(store: Store, base: str) -> None:
    """The folder as in its last commit. Only what differs is written, so the other files keep the time they changed."""
    store._git("read-tree", "-m", "HEAD")
    store._git("checkout-index", "-q", "-a", "-f")
    old = store._git("diff", "--name-only", "--no-renames", "--diff-filter=D", "-z", base, "HEAD").stdout
    for path in filter(None, old.split("\0")):  # what had come back already
        (store.root / path).unlink(missing_ok=True)


def _take_out(store: Store, report: Report, base: str, at: list[str]) -> list[date]:
    start = report.start
    store._git("add", "-A")
    out = store._git("diff", "--cached", "--raw", "--no-renames", "--no-abbrev", "-z", base).stdout.split("\0")
    past = _past(store, base)
    changes = [(meta.split()[4][0], path) for meta, path in zip(out[::2], out[1::2])]
    changes += [("M", path) for path in sorted(past.new - {path for _, path in changes})]  # the same, but filed again
    changes += [("D", path) for path in sorted(past.new) if past.now_at.get(path)]  # what was there is elsewhere now
    changes.sort(key=lambda change: change[0] != "D")  # first, while what moved is still where it went
    pages: list[date] = []
    back: list[tuple[str, bytes]] = []
    for status, path in changes:
        at[0], file = path, store.root / path
        if path in KEEP or path.startswith(".claude/"):
            continue
        if status == "D":
            to = store.root / past.now_at.get(path, "")
            if to != store.root and to.exists() and changed_at(to) >= start:  # only moved since: back where it was
                back.append((path, _left(store, path, _show(store, base, path), past)))
            continue
        if changed_at(file) < start:
            continue  # edited by hand before the stretch, and only committed since
        was = _show(store, base, path) if status != "A" else None
        page = JOURNAL.fullmatch(path)
        if path == plans.FILE and plans.put_in_since(file.read_text(encoding="utf-8"), start, _since):
            report.notes.append("What went in your calendar then is still there: delete it in Google Calendar.")
        if path in ("reminders.json", "suggestions.json"):
            _items(store, path, was, report)
        elif path == checks.FILE:
            _write(store, path, checks.forgotten(file.read_bytes(), was, lambda t: _since(t, start)))
        elif path == money.FILE:
            data, gone = money.without(file.read_bytes(), was)
            report.filings += gone
            _write(store, path, data)
        elif path == plans.FILE and was is not None:
            _write(store, path, plans.forget(was.decode("utf-8"), file.read_text(encoding="utf-8")).encode("utf-8"))
        elif path.startswith(("mail/", "senses/")) and path.endswith(".jsonl"):
            _rows(store, path, was, report)
        elif path == loose_ends.FILE:
            _write(store, path, loose_ends.without(file.read_text(encoding="utf-8"), (was or b"").decode("utf-8"),
                                                   lambda t: _since(t, report.start)).encode("utf-8"))
        elif path == LEDGER and was is not None:
            _ledger(store, was, past)
        elif was is None or path in past.new:
            file.unlink()
            _tidy(store, file.parent)
            top = path.split("/")[0]
            if top in ("inbox", "receipts", "docs", *NOTE_KINDS) and file.suffix == ".md":
                report.filings += 1
            if page:
                day = date.fromisoformat(page[1])
                if datetime.combine(day, datetime.min.time()) < start and day < report.until.date():
                    pages.append(day)
        elif page or path in ("me.md", "hours.json", "bills.json", "mentions.json", "hints.json", "parcels.json",
                                 "subscriptions.json", "owed.json"):
            _write(store, path, was)
        else:
            _write(store, path, _left(store, path, was, past))
    at[0] = ""
    for path, data in back:  # after the deletions: the place it moved to is free again
        if not (store.root / path).exists():
            _write(store, path, data)
    _history(store, base)
    return sorted(pages)


def _left(store: Store, path: str, was: bytes, past: Past) -> bytes:
    """A file from before the stretch without what was added or changed in it since."""
    try:
        since = [store._git("cat-file", "blob", blob, raw=True).stdout.decode("utf-8")
                 for blob in past.blobs.get(path, [])]
        if path.endswith((".json", ".jsonl")) and since:
            return _state_before(was.decode("utf-8"), since[-1]).encode("utf-8")
        return before(was.decode("utf-8"), *since).encode("utf-8")
    except UnicodeDecodeError:  # a picture
        return was


def _ledger(store: Store, was: bytes, past: Past) -> None:
    """The receipts of before, as they were, less those deleted since. A row goes by its receipt, not by its place."""
    old: dict[str, list[dict]] = {}
    rows = list(csv.DictReader(io.StringIO(was.decode("utf-8"), newline="")))
    for row in rows:
        old.setdefault(row.get("file") or str(row), []).append(row)
    kept = []
    for row in store.ledger():
        file = row.get("file") or str(row)
        if old.get(file) and file not in past.new:
            kept.append(old[file].pop(0))
    if kept == rows:
        _write(store, LEDGER, was)  # to the letter
    else:
        store._write_ledger(kept)


def _tidy(store: Store, folder: Path) -> None:
    while folder != store.root and folder.parent != store.root:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _items(store: Store, path: str, was: bytes | None, report: Report) -> None:
    """Reminders and suggestions made in the stretch go. Others stay as they are now, so one that has gone off since
    doesn't go off again; a reminder reworded or moved since gets its old words and time back."""
    file = store.root / path
    items = json.loads(file.read_text(encoding="utf-8"))
    old = {i.get("id"): i for i in json.loads(was or b"[]") if isinstance(i, dict)}
    kept = []
    for item in items:
        if not isinstance(item, dict) or not _since(item.get("created"), report.start):
            mine = old.get(item.get("id")) if isinstance(item, dict) else None
            if mine and path == "reminders.json":
                item["text"] = mine.get("text", item.get("text"))
                if not item.get("done") and not item.get("repeat") and str(mine.get("when", "")) > \
                        report.until.isoformat():
                    item["when"] = mine["when"]
            if path == "reminders.json" and isinstance(item, dict):  # your words, kept with what they ticked off
                if _since(item.get("finished"), report.start):
                    item.pop("said", None)
                if isinstance(item.get("was"), dict) and _since(item["was"].get("at"), report.start):
                    item.pop("was")
            kept.append(item)
    if path == "reminders.json":
        report.reminders = len(items) - len(kept)
    _write(store, path, (json.dumps(kept, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def _rows(store: Store, path: str, was: bytes | None, report: Report) -> None:
    kept, gone, claude = [], 0, path.startswith("senses/claude/")
    old = {line.rstrip("\n") for line in _lines((was or b"").decode("utf-8", "surrogateescape"))}
    for line in _lines((store.root / path).read_bytes().decode("utf-8", "surrogateescape")):
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict):  # damaged: it doesn't say when it was, so it stays if it was there before
            if line.rstrip("\n") in old:
                kept.append(line)
            continue
        if _since(row.get("time"), report.start) or (claude and not _trim_session(row, report.start)):
            gone += 1
        else:
            kept.append(json.dumps(row, ensure_ascii=False) + "\n" if claude else line)
    if path.startswith("mail/"):
        report.emails += gone
    if kept:
        _write(store, path, "".join(kept).encode("utf-8", "surrogateescape"))
    else:
        (store.root / path).unlink()
        _tidy(store, (store.root / path).parent)


def _trim_session(row: dict, start: datetime) -> bool:
    """A Claude session that began before the stretch, without the prompts typed in it. False when none are left."""
    data = row.get("data") or {}
    times = data.get("times") or []
    n = sum(1 for t in times if not _since(t, start))
    if n == len(times):
        return True
    data.update(times=times[:n], prompts=n, later=(data.get("later") or [])[:max(0, n - 1)],
                until=start.isoformat(timespec="minutes"))
    return n > 0


def _history(store: Store, base: str) -> None:
    """One commit on top of `base` with the folder as it is now, in place of everything after `base`."""
    store._git("add", "-A")
    tree = store._git("write-tree").stdout.strip()
    head = base
    if tree != store._git("rev-parse", f"{base}^{{tree}}").stdout.strip():
        head = store._git(*GIT_ID, "commit-tree", tree, "-p", base, "-m", "Forgot a stretch of time").stdout.strip()
    store._git("update-ref", "HEAD", head)


def _prune(store: Store, start: datetime) -> None:
    """Deletes for good what is no longer in the history."""
    git = store.root / ".git"
    _other_refs(store, start)
    for name in ("ORIG_HEAD", "FETCH_HEAD", "COMMIT_EDITMSG"):
        (git / name).unlink(missing_ok=True)
    store._git("reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all")
    store._git("-c", "gc.bigPackThreshold=0", "gc", "--quiet", "--prune=now")


def _other_refs(store: Store, start: datetime) -> None:
    """What else in git still holds the stretch. A folder restored from a backup has the history as it was then under
    `origin`, which black-box never uses, so it goes. A branch made by hand goes back to before the stretch, and a tag or
    a stash from then goes."""
    current = store._git("symbolic-ref", "-q", "HEAD", check=False).stdout.strip()
    rows = store._git("for-each-ref", "--format=%(refname) %(objectname) %(creatordate:unix)").stdout.splitlines()
    for ref, tip, *made in (row.split(" ") for row in rows):
        keep = tip
        if ref.startswith("refs/remotes/"):
            keep = ""
        elif ref.startswith("refs/heads/"):
            keep = tip if ref == current else _base(store, start, ref)
        elif made and made[0] and int(made[0]) > start.timestamp():
            keep = ""
        if not keep:
            store._git("update-ref", "--no-deref", "-d", ref)
        elif keep != tip:
            store._git("update-ref", ref, keep)


# what is made from the files

def _posted(start: datetime) -> None:
    """Takes out what black-box posted, and the events left out of the calendar, in the stretch."""
    from . import calendar, posted, taps

    taps.forget()
    for name in (posted.FILE, calendar.SKIPPED):
        path = config_dir() / name
        try:
            lines = _lines(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        kept = []
        for line in lines:
            try:
                if not _since(json.loads(line).get("at"), start):
                    kept.append(line)
            except (ValueError, AttributeError):
                continue
        if len(kept) < len(lines):
            posted._write(path, "".join(kept))


def _presence(start: datetime, until: datetime) -> None:
    """Takes out when you came and went, keeping whether you are at the computer now."""
    from .presence import last_change, log_path, record

    path = log_path()
    try:
        lines = _lines(path.read_text(encoding="utf-8"))
    except OSError:
        return
    kept = []
    for line in lines:
        try:
            gone = _since(json.loads(line).get("time"), start)
        except (ValueError, AttributeError):
            gone = False
        if not gone:
            kept.append(line)
    if len(kept) == len(lines):
        return
    now = last_change(path)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.writelines(kept)
    os.replace(tmp, path)
    if now:
        record(now[0], until, path)


def _index(store: Store) -> None:
    from .embed import get_embedder
    from .index import DB_NAME, Index

    if not (store.root / DB_NAME).exists():
        return
    try:
        index = Index(store.root, get_embedder())
        try:
            index.update()
            index.db.execute("INSERT INTO docs(docs) VALUES ('optimize')")  # deleted words stay in it until then
            index.db.commit()
            index.db.execute("VACUUM")
            index.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            index.close()
    except Exception:  # noqa: BLE001 - it can always be made again, so it goes whole rather than keep what was forgotten
        for path in store.root.glob(DB_NAME + "*"):
            path.unlink(missing_ok=True)


def _backups(store: Store, cfg: Config, report: Report) -> None:
    """Deletes the backups made in that time; the next is made on its own night. The folder is left alone when there
    are none, as it may be on a computer that isn't to be woken."""
    from .backup import last

    made = last() if cfg.backup_dir else None
    if made is None or made < report.start.replace(microsecond=0):
        return
    folder = Path(cfg.backup_dir).expanduser()
    try:
        for path in [p for p in folder.iterdir() if (at := _stamp(p)) and at >= report.start.replace(microsecond=0)]:
            path.unlink()
    except OSError:
        report.notes.append(f"⚠️ A backup made in that time still has it: {folder} isn't there now. Delete the "
                            "newest file in it once it is.")


def _stamp(path: Path) -> datetime | None:
    try:
        return datetime.strptime(path.name, "black-box-%Y%m%d-%H%M%S.bundle.gpg")
    except ValueError:
        return None


def _journal(store: Store, cfg: Config, pages: list[date], report: Report) -> None:
    """Writes the pages that went again, from what is left of those days, and the timeline without them."""
    from .diarist import write_day
    from .timeline import write_timeline

    for day in pages:
        try:
            write_day(store, day, model=cfg.diary_model)
            report.rewritten.append(day)
        except Exception as exc:  # noqa: BLE001 - it is forgotten either way
            report.notes.append(f"⚠️ The journal page for {day.day} {day:%b} is gone and couldn't be written again "
                                f"({type(exc).__name__}).")
    if (store.root / "timeline.html").exists():
        write_timeline(store)


def from_command(store: Store, words: list[str], cfg: Config, env: dict[str, str]) -> str:
    """`black-box forget WORDS`. Refused to Claude itself: only the owner forgets, and the conversation Claude is in
    can't be cut from inside it."""
    asked = env.get(ASKED_AT)
    if not asked and env.get("CLAUDECODE"):
        raise FilingError("only the owner can do this, by sending it themselves in the black-box chat, such as "
                          "!forget 10 minutes")
    files = env.get(CHAT_FILES)
    text = forget_period(store, words, cfg, asked=datetime.fromtimestamp(float(asked)) if asked else None,
                         chat_files=Path(files) if files else None)
    if not asked and text.startswith("Forgotten"):
        text += ("\nIf the black-box chat is open, restart it (`wrong-number restart --chat black-box`): a running "
                 "Claude still has the conversation in mind.")
    return text
