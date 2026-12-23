"""The data folder: where everything is filed, and how.

Claude decides what a thing is. This module decides where it goes, what it is called and what the
ledger row looks like, so the folder stays consistent however many months it has been filled.

Rules kept here:
- ``inbox/`` is never rewritten. Everything filed elsewhere can link back to what arrived.
- Nothing is ever overwritten: a name that is taken gets ``-2``, ``-3`` and so on.
- Every change is one git commit, so any filing can be undone.
- Files and folders are readable by you only.
- Text goes through the redactor first, so a password typed into a message is never stored.
"""

from __future__ import annotations

import csv
import filecmp
import functools
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from importlib import resources
from pathlib import Path

from .redact import redact

NOTE_KINDS = ("notes", "people", "things", "places", "projects", "lists")
DOC_KINDS = ("bills", "id", "insurance", "contracts", "medical", "travel", "work", "other")
FOLDERS = ("inbox", "journal", "receipts", "docs", "senses") + NOTE_KINDS
LEDGER_FIELDS = ("date", "merchant", "total", "currency", "vat", "category", "warranty_until", "file", "note",
                 "return_by")
LINK = re.compile(r"\[\[(\w+)/([^\]|#]+)([^\]]*)\]\]")  # [[people/elena]], or [[people/elena|her]]
REFILED = re.compile(r"Refiled (.+) as (.+)")  # what `refile` calls its commit
EMOJI_STYLE = re.compile("[\ufe00-\ufe0f]")  # says how to draw the character before it: no part of a word
NAME_BYTES = 200  # the longest name of a kept file
SAME_WORDS = timedelta(minutes=10)  # the same message kept again this soon is the same message
GIT_ID = ("-c", "user.name=black-box", "-c", "user.email=black-box@localhost")
# The owner's own git settings are for their own repos: here an ignore file would leave filings out of the history (and so
# out of `!forget` and the backups), and a signing key, a hook or changed line ends would make a filing fail or differ
GIT_PLAIN = tuple(arg for setting in (
    "core.excludesFile=", "core.attributesFile=", "core.hooksPath=/dev/null", "core.autocrlf=false", "core.safecrlf=false",
    "core.fsmonitor=false", "commit.gpgsign=false", "log.showSignature=false", "color.ui=false") for arg in ("-c", setting))


class FilingError(ValueError):
    """A filing was refused: the message says why, in words Claude can pass on."""


@dataclass
class Filed:
    path: str  # relative to the data folder
    summary: str


def slug(text: str, limit: int = 60) -> str:
    """A file name from a title: lowercase words joined by hyphens. Letters of any language are kept (ħ, ż), with the
    accents and vowel signs that are a character of their own."""
    kept = ""
    for char in unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold()):
        mark = unicodedata.category(char) in ("Mn", "Mc") and not EMOJI_STYLE.match(char)
        kept += char if char.isalnum() or (mark and kept[-1:].strip()) else " "
    return "-".join(kept.split())[:limit].strip("-") or "untitled"


def slugs_before(text: str, limit: int = 60) -> set[str]:
    """The other file names the same title could get when such marks still cut a word in two: "e-lodie", "ह-न-द"."""
    ways = {text, *(unicodedata.normalize(form, text) for form in ("NFC", "NFD"))}
    cut = {"-".join(re.findall(r"\w+", t.casefold().replace("_", " ")))[:limit].strip("-") for t in ways}
    return cut - {slug(text, limit), ""}


def parse_date(value: str | date | None, what: str = "date") -> date:
    if value is None or value == "":
        return date.today()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise FilingError(f"{what} must be YYYY-MM-DD, not {value!r}") from None


def plural(n: int, word: str, many: str = "") -> str:
    """"1 commit", "2 commits": the count with the word in the right number. `many` for an irregular plural."""
    return f"{n} {word if n == 1 else many or word + 's'}"


def day_words(day: date, today: date | None = None) -> str:
    """"Thu 31 Dec", with the year when it is far enough off to be needed."""
    far = abs((day - (today or date.today())).days) > 300
    return f"{day:%a} {day.day} {day:%b}" + (f" {day.year}" if far else "")


def front_matter(fields: dict[str, object]) -> str:
    lines = ["---"]
    for key, value in fields.items():
        if value is None or value == "" or value == []:
            continue
        lines.append(f"{key}: {json.dumps(value, ensure_ascii=False, default=str)}")
    return "\n".join(lines + ["---", ""])


def read_front_matter(text: str) -> tuple[dict[str, object], str]:
    """The fields and the body. Values written by front_matter are JSON; anything else is kept as text."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, text
    fields: dict[str, object] = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if not sep or not key.strip():
            continue
        value = value.strip()
        try:
            fields[key.strip()] = json.loads(value)
        except ValueError:
            fields[key.strip()] = value.strip("\"'")
    body = text[end + 4:]
    return fields, body.lstrip("\n")


def _atomic(method):
    """The whole filing (writing its files and committing them) holds the data folder's lock, so two filings at
    once each get their own commit."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self.locked():
            return method(self, *args, **kwargs)
    return run


class Store:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()  # relative paths would end up in .mcp.json and timers
        self._held = threading.local()

    @contextmanager
    def locked(self, wait: float | None = None):
        """Hold the data folder's lock (in .git), across processes and threads. Re-entrant within a thread. With wait,
        a lock that isn't free within that many seconds raises FilingError instead."""
        depth = getattr(self._held, "depth", 0)
        if depth or not (self.root / ".git").is_dir():
            self._held.depth = depth + 1
            try:
                yield
            finally:
                self._held.depth = depth
            return
        with _commit_lock(self.root / ".git" / "black-box.lock", wait):
            self._held.depth = 1
            try:
                yield
            finally:
                self._held.depth = 0

    # setting up

    def init(self) -> list[str]:
        """Create the folder, its skeleton and its git repo. Never touches a file that is already there, and makes the
        folder yours alone to open. Returns what was created."""
        os.umask(0o077)
        made: list[str] = []
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with suppress(OSError):  # a Windows disk under WSL has no such modes
            self.root.chmod(0o700)
        for name in FOLDERS:
            folder = self.root / name
            if not folder.exists():
                folder.mkdir(mode=0o700, parents=True)
                (folder / ".keep").touch()
                made.append(name + "/")
        template = resources.files("black_box") / "template"
        for rel in ("AGENTS.md", "rules.md", "facts.md", ".gitignore", ".claude/settings.json"):
            target = self.root / rel
            if not target.exists():
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target.write_text((template / rel).read_text(encoding="utf-8"), encoding="utf-8")
                made.append(rel)
        if ".claude/settings.json" in made:
            from . import posted

            posted.install(self.root)
        ignore = self.root / ".gitignore"
        wanted = (template / ".gitignore").read_text(encoding="utf-8").splitlines()
        have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
        missing = [line for line in wanted if line and line not in have]
        if missing and ".gitignore" not in made:  # an older data folder: add the caches black-box makes now
            ignore.write_text("\n".join(have + missing) + "\n", encoding="utf-8")
            made.append(".gitignore (updated)")
        mcp = self.root / ".mcp.json"
        if not mcp.exists():
            # The Python that runs black-box now, so the server starts the same way from a service with a short PATH
            server = {"command": sys.executable, "args": ["-m", "black_box", "--data", str(self.root), "mcp"]}
            server["alwaysLoad"] = True  # its tools are there from the start: no looking them up at each new topic
            mcp.write_text(json.dumps({"mcpServers": {"black-box": server}}, indent=2) + "\n", encoding="utf-8")
            made.append(".mcp.json")
        if not (self.root / ".git").exists():
            self._git("init", "-q", "-b", "main", "--template=")
            made.append(".git")
        if made:
            self.commit("Set up black-box" if ".git" in made else "Updated black-box's setup: " + ", ".join(made))
        return made

    # filing

    @_atomic
    def keep(self, paths: list[str] | None = None, text: str = "", when: datetime | None = None) -> list[Filed]:
        """Copy what arrived into inbox/, untouched, under the date and time it arrived."""
        when = when or datetime.now()
        folder = self.root / "inbox" / f"{when:%Y}" / f"{when:%m}" / f"{when:%d}"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = f"{when:%H%M%S}"
        kept: list[Filed] = []
        if text.strip():
            target = self._free(folder / f"{stamp}-message.md")
            target.write_text(front_matter({"date": when.isoformat(timespec="seconds"), "kind": "message"})
                              + redact(text.strip()) + "\n", encoding="utf-8")
            kept.append(Filed(self.rel(target), "message"))
        for raw in paths or []:
            source = self.source(raw)
            if not source.is_file():
                raise FilingError(f"no file at {raw}")
            target = self._free(folder / f"{stamp}-{_safe_name(source.name)}")
            _copy(source, target)
            kept.append(Filed(self.rel(target), _readable(source.name)))
        if not kept:
            raise FilingError("nothing to keep: give text, files or both")
        self.commit(f"Kept {plural(len(kept), 'item')} in the inbox")
        return kept

    def keep_once(self, paths: list[str] | None = None, text: str = "", when: datetime | None = None,
                  wait: float | None = None) -> list[Filed]:
        """keep, for what may have been kept already: the hook keeps a photo as it arrives, and the chat may ask for it
        again. The same file or the same words from the last day aren't kept twice."""
        when = when or datetime.now()
        with self.locked(wait):
            had = {raw: self._kept(raw, when) for raw in paths or []}
            new = [raw for raw in paths or [] if not had[raw]]
            said = self._kept_text(text, when) if text.strip() else None
            kept = self.keep(new, "" if said else text, when) if new or (text.strip() and not said) or not had else []
        return [f for f in (said, *had.values()) if f] + kept

    def _recent_inbox(self, when: datetime) -> list[Path]:
        folders = [self.root / "inbox" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" for day in (when, when - timedelta(1))]
        return [p for folder in folders if folder.is_dir() for p in sorted(folder.iterdir())]

    def _kept(self, raw: str, when: datetime) -> Filed | None:
        source = self.source(raw)
        if not source.is_file():
            return None  # keep says so
        if source.resolve().is_relative_to(self.root / "inbox"):
            return Filed(self.rel(source.resolve()), _readable(source.name))
        names = {_safe_name(source.name), _plain_name(source.name)[-120:]}  # and as names were cut before
        for path in self._recent_inbox(when):
            if path.name[7:] in names and filecmp.cmp(path, source, shallow=False):
                return Filed(self.rel(path), _readable(source.name))
        return None

    def _kept_text(self, text: str, when: datetime) -> Filed | None:
        for path in self._recent_inbox(when):
            if re.fullmatch(r"\d{6}-message(-\d+)?\.md", path.name):
                fields, body = read_front_matter(path.read_text(encoding="utf-8", errors="replace"))
                try:
                    at = datetime.fromisoformat(str(fields.get("date")))
                except ValueError:
                    continue
                if body.strip() == redact(text.strip()) and abs(when - at) < SAME_WORDS:
                    return Filed(self.rel(path), "message")
        return None

    def source(self, path: str) -> Path:
        """A file to file, by its own path or by the one it has in the data folder ("inbox/...")."""
        given = Path(path).expanduser()
        return given if given.is_absolute() else self.root / given if (self.root / given).is_file() else given

    def note(self, kind: str, title: str) -> Path:
        """Where the note called `title` is, or would be. One that got its file name when accents of their own still cut
        a word is found under that name, if it is the same title's: two words could get one such name."""
        path = self.root / kind / f"{slug(title)}.md"
        if not path.exists():
            for name in sorted(slugs_before(title)):
                old = path.with_name(f"{name}.md")
                if old.is_file():
                    fields, _ = read_front_matter(old.read_text(encoding="utf-8", errors="replace"))
                    if slug(str(fields.get("title") or title)) == slug(title):
                        return old
        return path

    @_atomic
    def file_note(self, kind: str, title: str, body: str, links: list[str] | None = None,
                  when: str | None = None) -> Filed:
        """Add to the note called `title` in `kind`, under a heading for the day. Creates the note if needed."""
        if kind not in NOTE_KINDS:
            raise FilingError(f"kind must be one of {', '.join(NOTE_KINDS)}, not {kind!r}")
        if not title.strip() or not body.strip():
            raise FilingError("a note needs a title and a body")
        title = redact(title)
        day = parse_date(when)
        target = self.note(kind, title)
        section = f"## {day.isoformat()}\n\n{redact(body.strip())}\n" + _links(links)
        if target.exists():
            old = target.read_text(encoding="utf-8")
            target.write_text(old.rstrip("\n") + "\n\n" + section, encoding="utf-8")
            verb = "Added to"
        else:
            target.write_text(front_matter({"title": title.strip(), "kind": kind, "created": day.isoformat()})
                              + f"# {title.strip()}\n\n" + section, encoding="utf-8")
            verb = "Started"
        self.commit(f"{verb} {kind}/{target.name}")
        return Filed(self.rel(target), f"{verb} {kind}/{target.stem}")

    @_atomic
    def file_receipt(self, image: str, merchant: str, when: str, total: float | str, currency: str = "EUR",
                     category: str = "", vat: float | str | None = None, warranty_until: str = "",
                     note: str = "", return_by: str = "") -> Filed:
        """File a receipt's picture or PDF under receipts/YEAR/MONTH, with a note beside it and a ledger row. With no
        image (cash, "12.50 at the barber") the note is all there is."""
        day = parse_date(when)
        amount = _money(total, "total")
        tax = _money(vat, "vat") if vat not in (None, "") else None
        warranty = parse_date(warranty_until, "warranty_until").isoformat() if warranty_until else ""
        back = parse_date(return_by, "return_by").isoformat() if return_by else ""
        if not merchant.strip():
            raise FilingError("a receipt needs the merchant")
        note, merchant = redact(note), redact(merchant)
        source = self.source(image) if image.strip() else None
        if source and not source.is_file():
            raise FilingError(f"no file at {image}")
        folder = self.root / "receipts" / f"{day:%Y}" / f"{day:%m}"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        target, sidecar = self._free_pair(folder, f"{day.isoformat()}-{slug(merchant, 40)}-{amount:.2f}",
                                          _suffix(source) if source else ".file")
        if source:
            _copy(source, target)
        else:
            target = sidecar
        fields = {"kind": "receipt", "date": day.isoformat(), "merchant": merchant.strip(), "total": amount,
                  "currency": currency.upper(), "vat": tax, "category": category.strip().casefold(),
                  "warranty_until": warranty, "return_by": back}
        sidecar.write_text(front_matter(fields) + f"# {merchant.strip()}, {currency.upper()} {amount:.2f}\n\n"
                           + (f"![[{target.name}]]\n" if source else "Told in the chat, without a receipt.\n")
                           + (f"\n{note.strip()}\n" if note.strip() else ""), encoding="utf-8")
        self._ledger_row({"date": day.isoformat(), "merchant": merchant.strip(), "total": f"{amount:.2f}",
                          "currency": currency.upper(), "vat": "" if tax is None else f"{tax:.2f}",
                          "category": fields["category"], "warranty_until": warranty, "file": self.rel(target),
                          "note": note.strip(), "return_by": back})
        summary = f"{merchant.strip()}, {currency.upper()} {amount:.2f}" + (f", {fields['category']}" if category else "")
        self.commit(f"Filed receipt: {summary}")
        return Filed(self.rel(sidecar), summary)

    @_atomic
    def attach(self, note: str, path: str) -> Filed:
        """Put another file beside a filed receipt (an invoice that came later), linked from its note."""
        target = self._filed(note)
        source = self.source(path)
        if target.suffix != ".md" or not source.is_file():
            raise FilingError(f"can't put {path} beside {note}")
        beside = target.with_name(target.stem + _suffix(source))
        if beside.exists():
            raise FilingError(f"{self.rel(beside)} is there already")
        _copy(source, beside)
        target.write_text(target.read_text(encoding="utf-8").rstrip("\n") + f"\n\n![[{beside.name}]]\n",
                          encoding="utf-8")
        self.commit(f"Added {beside.name} to its receipt")
        return Filed(self.rel(target), f"Added {beside.name}")

    @_atomic
    def file_doc(self, path: str, kind: str, title: str, due: str = "", expires: str = "", note: str = "") -> Filed:
        """File a document (a bill, an ID card, a policy) under docs/KIND, with its due or expiry date."""
        if kind not in DOC_KINDS:
            raise FilingError(f"kind must be one of {', '.join(DOC_KINDS)}, not {kind!r}")
        source = self.source(path)
        if not source.is_file():
            raise FilingError(f"no file at {path}")
        if not title.strip():
            raise FilingError("a document needs a title")
        title, note = redact(title), redact(note)
        fields = {"kind": f"doc/{kind}", "title": title.strip(), "date": date.today().isoformat(),
                  "due": parse_date(due, "due").isoformat() if due else "",
                  "expires": parse_date(expires, "expires").isoformat() if expires else ""}
        folder = self.root / "docs" / kind
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        target, sidecar = self._free_pair(folder, f"{date.today().isoformat()}-{slug(title, 50)}", _suffix(source))
        _copy(source, target)
        sidecar.write_text(front_matter(fields) + f"# {title.strip()}\n\n![[{target.name}]]\n"
                           + (f"\n{note.strip()}\n" if note.strip() else ""), encoding="utf-8")
        self.commit(f"Filed document: docs/{kind}/{target.name}")
        return Filed(self.rel(sidecar), f"{title.strip()} in docs/{kind}")

    def same_doc(self, path: str) -> tuple[Path, dict[str, object]] | None:
        """The note of a document filed before from this very file, with its fields."""
        source = self.source(path)
        for note in sorted((self.root / "docs").rglob("*.md")) if source.is_file() else []:
            if any(filecmp.cmp(source, file, shallow=False) for file in self._attachments(note)):
                return note, read_front_matter(note.read_text(encoding="utf-8", errors="replace"))[0]
        return None

    @_atomic
    def remember(self, fact: str, about: str = "", when: str | None = None) -> Filed:
        """Add a dated fact to facts.md. With `about` ("people/elena"), the fact goes in that note too."""
        if not fact.strip():
            raise FilingError("nothing to remember")
        day = parse_date(when)
        kind, _, title = about.partition("/")
        if about and (kind not in NOTE_KINDS or not title.strip()):
            raise FilingError(f"about must look like people/NAME (one of {', '.join(NOTE_KINDS)})")
        title = redact(title)
        about = f"{kind}/{title}" if about else ""
        fact = redact(fact.strip())
        line = f"- {day.isoformat()}: {fact}" + (f" ([[{about}]])" if about else "") + "\n"
        facts = self.root / "facts.md"
        old = facts.read_text(encoding="utf-8") if facts.exists() else "# Facts\n\n"
        facts.write_text(old.rstrip("\n") + "\n" + line, encoding="utf-8")
        if about:
            self.file_note(kind, title.replace("-", " "), fact, when=day.isoformat())  # commits both
        else:
            self.commit("Remembered a fact")
        return Filed("facts.md", fact.strip())

    # corrections

    @_atomic
    def refile(self, path: str, kind: str, title: str = "") -> Filed:
        """Move a note to another kind (notes → things), or a document to another docs kind, optionally renamed."""
        title = redact(title)
        source = self._filed(path)
        top = source.relative_to(self.root).parts[0]
        if top == "receipts":
            raise FilingError("a receipt stays in receipts: change its category with recategorise")
        if top == "docs":
            if kind not in DOC_KINDS:
                raise FilingError(f"a document's kind is one of {', '.join(DOC_KINDS)}")
            folder = self.root / "docs" / kind
        else:
            if kind not in NOTE_KINDS:
                raise FilingError(f"a note's kind is one of {', '.join(NOTE_KINDS)}")
            folder = self.root / kind
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        stem = slug(title) if title.strip() and top != "docs" else source.stem
        if folder.resolve() == source.parent.resolve() and stem == source.stem:
            return Filed(self.rel(source), f"Already in {self.rel(source)}")
        attachments = self._attachments(source)  # a document's file moves with its note, under the same name
        if attachments:
            new_file, target = self._free_pair(folder, stem, attachments[0].suffix)
            moved = [(source, target), (attachments[0], new_file)]
            moved += [(other, self._free(folder / f"{target.stem}{other.suffix}")) for other in attachments[1:]]
        else:
            target = self._free(folder / f"{stem}{source.suffix}")
            moved = [(source, target)]
        self._relink(moved)
        for a, b in moved:
            a.rename(b)
        if target.suffix == ".md":
            if title.strip() and top != "docs":
                self._set_fields(target, {"title": title.strip(), "kind": kind})
            else:
                self._set_fields(target, {"kind": f"doc/{kind}" if top == "docs" else kind})
            text = target.read_text(encoding="utf-8")
            for a, b in moved[1:]:  # the note's link to its file follows the file
                text = text.replace(f"![[{a.name}]]", f"![[{b.name}]]")
            target.write_text(text, encoding="utf-8")
        self.commit(f"Refiled {self.rel(source)} as {self.rel(target)}")
        return Filed(self.rel(target), f"Moved to {self.rel(target)}")

    def _relink(self, moved: list[tuple[Path, Path]]) -> None:
        """Links to files about to move say where they will be, in facts.md and in every note: `forget` goes by them."""
        places = [(old, b) for a, b in moved for old in (a, *self._once_at(a))]

        def link(m: re.Match) -> str:
            for old, new in places:
                if old.suffix == ".md" and self._is_at(m[1], m[2], old):
                    return f"[[{self.rel(new).removesuffix('.md')}{m[3]}]]"
                if old.suffix != ".md" and f"{m[1]}/{m[2]}" == self.rel(old):
                    return f"[[{self.rel(new)}{m[3]}]]"
            return m[0]

        notes = [p for top in (*NOTE_KINDS, "docs", "receipts") for p in sorted((self.root / top).rglob("*.md"))]
        for path in (self.root / "facts.md", *notes):
            try:
                text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if (new := LINK.sub(link, text)) != text:
                path.write_bytes(new.encode("utf-8"))

    def _once_at(self, note: Path) -> list[Path]:
        """Where a note was before it moved here, unless something else is there now. Links written before `refile`
        changed them still say so."""
        at, out = self.rel(note), []
        for subject in self._git("log", "--format=%s", "--grep=^Refiled ", check=False).stdout.split("\n"):
            if (m := REFILED.fullmatch(subject)) and m[2] == at:
                at = m[1]
                if not (self.root / at).exists():
                    out.append(self.root / at)
        return out

    @_atomic
    def recategorise(self, path: str, category: str) -> Filed:
        """Change a receipt's category, in its note and in the ledger."""
        note = self._filed(path)
        if note.relative_to(self.root).parts[0] != "receipts" or note.suffix != ".md":
            raise FilingError("recategorise takes a receipt's .md note under receipts/")
        category = category.strip().casefold()
        if not category:
            raise FilingError("give the new category")
        self._set_fields(note, {"category": category})
        files = {self.rel(a) for a in (note, *self._attachments(note))}
        rows = self.ledger()
        for row in rows:
            if row.get("file") in files:
                row["category"] = category
        self._write_ledger(rows)
        self.commit(f"Receipt {note.stem} is now {category}")
        return Filed(self.rel(note), f"Now {category}")

    @_atomic
    def forget(self, path: str, words: str = "") -> Filed:
        """Delete a filed note, with its attached file and ledger row, and what facts.md says of it. With words, only
        the lines that have them, in a note or in facts.md. inbox/ is never touched, and git history keeps everything,
        so this can be undone."""
        if words.strip():
            return self._forget_lines(self.root / "facts.md" if path == "facts.md" else self._filed(path), words)
        note = self._filed(path)
        gone = [note, *self._attachments(note)]
        names = {self.rel(p) for p in gone}
        rows = self.ledger()
        kept = [r for r in rows if r.get("file") not in names]
        if len(kept) != len(rows):
            self._write_ledger(kept)
        facts = self.root / "facts.md"
        if facts.exists():  # remember(about=...) puts a fact in both
            old, places = facts.read_text(encoding="utf-8"), [note, *self._once_at(note)]
            left = "".join(line for line in old.splitlines(keepends=True)
                           if not any(self._links_to(line, place) for place in places))
            if left != old:
                facts.write_text(left, encoding="utf-8")
        for p in gone:
            p.unlink()
        self.commit(f"Forgot {self.rel(note)}")
        return Filed(self.rel(note), f"Deleted {', '.join(sorted(names))}")

    def _links_to(self, line: str, note: Path) -> bool:
        return any(self._is_at(kind, name, note) for kind, name, _ in LINK.findall(line))

    def _is_at(self, kind: str, name: str, note: Path) -> bool:
        """Whether a link to KIND/NAME means this note: by its title or by its file name."""
        name = name.strip().removesuffix(".md")
        return self.root / kind / f"{name}.md" == note or (
            kind == note.parent.name and note in (note.with_name(f"{slug(name)}.md"), self.note(kind, name)))

    def _forget_lines(self, note: Path, words: str) -> Filed:
        if note.suffix != ".md" or not note.is_file():
            raise FilingError(f"no note at {note.name}")
        want, facts = " ".join(words.casefold().split()), self.root / "facts.md"
        gone = _drop_lines(note, lambda line: want in line)
        if not gone:
            raise FilingError(f"no line in {self.rel(note)} has those words: look at how it is written there")
        # remember(about=...) puts a fact in facts.md and in a note: it goes from both
        if note == facts:
            for line in gone:
                fact = re.sub(r"\s*\(\[\[[^\]]*\]\]\)\s*$", "", line.partition(": ")[2])
                fact = " ".join(fact.casefold().split())
                for kind, name, _ in LINK.findall(line):
                    other = self.note(kind, name)
                    if kind in NOTE_KINDS and fact and other.is_file():
                        _drop_lines(other, lambda text, fact=fact: text == fact)
        elif facts.is_file():
            places = [note, *self._once_at(note)]
            _drop_lines(facts, lambda line: want in line and any(self._links_to(line, place) for place in places))
        self.commit(f"Forgot a line in {self.rel(note)}")
        return Filed(self.rel(note), f"Deleted {plural(len(gone), 'line')}")

    @_atomic
    def unforget(self, path: str) -> Filed:
        """Brings back what the last `forget` of this path deleted, from the history."""
        log = self._git("log", "-1000", "--format=%H %s", check=False).stdout.splitlines()
        note = str(Path(path).with_suffix(".md"))  # a receipt may be called by its picture
        subjects = {f"Forgot {p}" for p in (path, note)} | {f"Forgot a line in {path}"}
        commit = next((line.split(" ", 1)[0] for line in log if line.partition(" ")[2] in subjects), "")
        if not commit:
            raise FilingError(f"nothing was deleted from {path} that can be brought back")
        self.commit("Kept what changed by hand")
        if self._git(*GIT_ID, "revert", "--no-commit", commit, check=False).returncode:
            self._git("revert", "--abort", check=False)
            raise FilingError(f"{path} was changed since, so it can't be brought back by itself: file it again")
        if self._git("diff", "--cached", "--quiet", check=False).returncode == 0:
            self._git("revert", "--quit", check=False)
            raise FilingError(f"{path} is back already")
        self.commit(f"Brought back {path}")
        return Filed(path, f"Brought back {path}")

    def filed_at(self, path: str, words: str = "") -> datetime | None:
        """When a note, or the words in it, came in."""
        look = ["-i", "-S", words] if words.strip() else ["--diff-filter=A"]
        found = self._git("log", "--format=%ct", *look, "--", path, check=False).stdout.split()
        return datetime.fromtimestamp(int(found[-1])) if found else None

    @_atomic
    def add_rule(self, rule: str) -> Filed:
        rule = redact(" ".join(rule.split()))
        if not rule:
            raise FilingError("give the rule")
        path = self.root / "rules.md"
        old = path.read_text(encoding="utf-8") if path.exists() else "# Filing rules\n"
        path.write_text(old.rstrip("\n") + f"\n- {rule} ({date.today().isoformat()})\n", encoding="utf-8")
        self.commit(f"Rule: {rule[:60]}")
        return Filed("rules.md", rule)

    def drop_rule(self, words: str, name: str = "rules.md") -> str:
        """Take one rule out of rules.md (or mail_rules.md): the one line that contains these words."""
        words = " ".join(words.split()).casefold()
        if not words:
            raise FilingError("give words from the rule")

        def look(name: str) -> tuple[Path, list[str], list[int]]:
            path = self.root / name
            lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            rules = [n for n, line in enumerate(lines) if line.startswith("- ")]
            return path, lines, [n for n in rules if words in lines[n].casefold()] or [
                n for n in rules if set(words.split()) <= set(re.findall(r"\w+", lines[n].casefold()))]

        with self.locked():
            path, lines, hits = look(name)
            if not hits:  # the owner doesn't know that there are two kinds
                other = look("rules.md" if name == "mail_rules.md" else "mail_rules.md")
                if not other[2]:
                    rules = [line[2:] for line in lines + other[1] if line.startswith("- ")]
                    raise FilingError("no rule has those words. The rules: " + ("; ".join(rules) or "none"))
                path, lines, hits = other
            if len(hits) > 1:
                raise FilingError("more than one rule has those words, say which: "
                                  + "; ".join(lines[n][2:] for n in hits))
            rule = lines.pop(hits[0])[2:]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.commit(f"Dropped rule: {rule[:60]}")
        return rule

    def correct_profile(self, correction: str) -> str:
        """Add one line under "## Corrections" in me.md, which the weekly profile update keeps word for word."""
        line = redact(" ".join(correction.split()))
        if not line:
            raise FilingError("give the correction")
        with self.locked():
            path = self.root / "me.md"
            text = path.read_text(encoding="utf-8") if path.exists() else "# About you\n"
            if not re.search(r"^## Corrections\s*$", text, re.MULTILINE):
                text = text.rstrip("\n") + "\n\n## Corrections\n"
            path.write_text(text.rstrip("\n") + f"\n- {line} ({date.today().isoformat()})\n", encoding="utf-8")
            self.commit(f"Profile correction: {line[:60]}")
        return line

    def _filed(self, path: str) -> Path:
        """A file in the data folder that may be changed: not in inbox/, senses/ or outside the folder."""
        target = (self.root / path).resolve()
        try:
            rel = target.relative_to(self.root.resolve())
        except ValueError:
            raise FilingError(f"{path} is outside the data folder") from None
        if not rel.parts or rel.parts[0] in ("inbox", "senses", ".git", ".claude") or len(rel.parts) < 2:
            raise FilingError(f"{path} can't be changed: only filed notes can (not inbox/, senses/ or setup files)")
        if not target.is_file():
            raise FilingError(f"no file at {path}")
        if target.name == "receipts.csv" or target.suffix == ".json":
            raise FilingError(f"{path} is black-box's own record and can't be changed this way")
        # the ledger names the picture: its note is what is changed, and the picture goes with it
        note = target.with_suffix(".md")
        return note if target.suffix != ".md" and note.is_file() else target

    def _attachments(self, note: Path) -> list[Path]:
        """The picture or document a .md note sits beside (same name, other extension)."""
        if note.suffix != ".md":
            return []
        return sorted(p for p in note.parent.glob(f"{note.stem}.*") if p != note and p.suffix != ".md")

    def _set_fields(self, path: Path, changes: dict[str, object]) -> None:
        fields, body = read_front_matter(path.read_text(encoding="utf-8"))
        fields.update(changes)
        path.write_text(front_matter(fields) + body, encoding="utf-8")

    def _write_ledger(self, rows: list[dict[str, str]]) -> None:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=LEDGER_FIELDS, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        (self.root / "receipts" / "receipts.csv").write_text(buf.getvalue(), encoding="utf-8")

    def ledger(self) -> list[dict[str, str]]:
        path = self.root / "receipts" / "receipts.csv"
        if not path.exists():
            return []
        with path.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    # helpers

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def commit(self, message: str) -> None:
        """Commit everything that changed. Doing nothing when nothing changed is fine. The chat, the minute timer
        and the diary can all commit at once, so each waits its turn on a lock in .git."""
        if not (self.root / ".git").exists():
            return
        with self.locked():
            git = self.root / ".git"
            for lock in (git / "index.lock", git / "HEAD.lock", *(git / "refs" / "heads").glob("*.lock")):
                _clear_stale_git_lock(lock)
            self._git("add", "-A")
            if self._git("diff", "--cached", "--quiet", check=False).returncode == 0:
                return
            self._git(*GIT_ID, "commit", "-q", "-m", message)

    def _git(self, *args: str, check: bool = True, raw: bool = False) -> subprocess.CompletedProcess:
        """What git says comes as text, with a file name that isn't UTF-8 written as Python does itself, or with raw as
        bytes."""
        done = subprocess.run(["git", *GIT_PLAIN, *args], cwd=self.root, capture_output=True, umask=0o077, check=False)
        if not raw:
            done.stdout = done.stdout.decode("utf-8", "surrogateescape")
            done.stderr = done.stderr.decode("utf-8", "replace")
        if check:
            done.check_returncode()
        return done

    def _ledger_row(self, row: dict[str, str]) -> None:
        path = self.root / "receipts" / "receipts.csv"
        new = not path.exists()
        if not new and path.read_text(encoding="utf-8").partition("\n")[0].find("return_by") < 0:
            self._write_ledger(self.ledger())  # from before there was a return_by
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=LEDGER_FIELDS, lineterminator="\n")
        if new:
            writer.writeheader()
        writer.writerow(row)
        with path.open("a", encoding="utf-8", newline="") as fh:
            fh.write(buf.getvalue())

    @staticmethod
    def _free_pair(folder: Path, stem: str, suffix: str) -> tuple[Path, Path]:
        """A file and the note beside it (same name, .md), both free: -2, -3... until neither is taken."""
        n = 1
        while True:
            name = stem if n == 1 else f"{stem}-{n}"
            pair = (folder / f"{name}{suffix}", folder / f"{name}.md")
            if not pair[0].exists() and not pair[1].exists():
                return pair
            n += 1

    @staticmethod
    def _free(path: Path) -> Path:
        """`path`, or the same name with -2, -3... when it is taken. Nothing is overwritten."""
        if not path.exists():
            return path
        n = 2
        while True:
            candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
            if not candidate.exists():
                return candidate
            n += 1


STALE_GIT_LOCK = 3600  # seconds: no git command here takes that long, even a commit message being typed


def _clear_stale_git_lock(path: Path) -> None:
    """A power cut or a killed git leaves .git/index.lock behind, and every commit after it fails. One from before
    the computer started, or over an hour old, belongs to no running git: it goes. A fresh one is left alone (you
    may be committing by hand)."""
    try:
        made = path.stat().st_mtime
    except OSError:
        return
    if made < _boot_time() or time.time() - made > STALE_GIT_LOCK:
        try:
            path.unlink()
            print(f"removed a stale {path}", file=sys.stderr)
        except OSError:
            pass


def _boot_time() -> float:
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0.0


class _commit_lock:
    def __init__(self, path: Path, wait: float | None = None):
        self.path, self.wait = path, wait

    def _try(self) -> None:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __enter__(self):
        self.fh = self.path.open("a+")
        if os.name != "nt" and self.wait is None:
            import fcntl

            fcntl.flock(self.fh, fcntl.LOCK_EX)  # waits for the other commit to finish
            return self
        end = None if self.wait is None else time.monotonic() + self.wait
        while True:
            try:
                self._try()
                return self
            except OSError:
                if end is not None and time.monotonic() > end:
                    self.fh.close()
                    raise FilingError("the data folder is busy") from None
                time.sleep(0.1)

    def __exit__(self, *exc):
        self.fh.close()  # closing releases the lock
        return False


def _drop_lines(note: Path, fits: Callable[[str], bool]) -> list[str]:
    """Takes the lines that fit out of a note's text (never its fields or headings). Returns them. `fits` is given a line
    in small letters with single spaces."""
    head, body = "", note.read_text(encoding="utf-8")
    if body.startswith("---\n") and (end := body.find("\n---", 4)) > 0:
        head, body = body[:end + 5], body[end + 5:]
    left, gone = [], []
    for line in body.splitlines(keepends=True):
        out = not line.startswith("#") and line.strip() and fits(" ".join(line.casefold().split()))
        (gone if out else left).append(line)
    if gone:
        # without the heading of a day with nothing left
        text = re.sub(r"^## \d{4}-\d{2}-\d{2}\n\s*(?=^## |\Z)", "", "".join(left), flags=re.M)
        note.write_text(head + text.rstrip("\n") + "\n", encoding="utf-8")
    return gone


def _copy(source: Path, target: Path) -> None:
    """With the times it had, but readable by you only, whoever could read the original."""
    shutil.copy2(source, target)
    target.chmod(0o600)


def _suffix(path: Path) -> str:
    """The file's extension, lowercased. A file without one gets .file, so a name ending in an amount (12.50)
    never has that read as its extension."""
    suffix = path.suffix.lower()
    return suffix if suffix and suffix != ".md" and re.fullmatch(r"\.[a-z0-9]{1,8}", suffix) else ".file"


def _readable(name: str) -> str:
    """The name without the bytes in it that aren't UTF-8 (out of an old zip file, say): not every program can take them."""
    return re.sub(r"[\ud800-\udfff]", "_", name)


def _safe_name(name: str) -> str:
    """A name that any file system takes. One that is too long is cut before its extension, with room left for the time
    in front and a "-2": what counts is bytes, 255 at most, and a letter can take four."""
    name = _plain_name(_readable(name))
    if len(name.encode()) > NAME_BYTES:
        ending = Path(name).suffix
        ending = ending if len(ending.encode()) <= 20 else ""  # "1. A long sentence": no extension
        stem = name.removesuffix(ending).encode()[:NAME_BYTES - len(ending.encode())]
        name = stem.decode("utf-8", "ignore").rstrip(" .") + ending
    return name or "file"


def _plain_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f\[\]]', "_", name).strip(" .")


def _money(value: float | str | None, what: str) -> float:
    try:
        return round(float(str(value).replace(",", ".").strip().lstrip("€$£")), 2)
    except (TypeError, ValueError):
        raise FilingError(f"{what} must be a number, not {value!r}") from None


def _links(links: list[str] | None) -> str:
    links = [link for link in (links or []) if link.strip()]
    return ("\n" + " · ".join(f"[[{link.strip()}]]" for link in links) + "\n") if links else ""
