#!/usr/bin/env python3
"""Stops the owner's real life from getting into this public repo.

black-box is mended with real cases at hand, and a real case is easily copied into a test. This compares what is about to
be committed with the data folder and the config folder on this computer, and refuses what matches: phrases of five words,
names, addresses, numbers, a shop with its amount, and the times and titles in the calendar and the trips.

    scripts/privacy_check.py --staged       what is about to be committed (the hook in .githooks does this)
    scripts/privacy_check.py --all          every file in the repo
    scripts/privacy_check.py --text FILE    a commit message or an issue ("-": what is piped in)
    ... --allow                             these matches are fine: don't stop for them again

Words of your own to look for go in private-words.txt in the config folder, one to a line. What was allowed is in
private-allowed.txt beside it. Neither belongs in the repo. On a computer without a data folder there is nothing to
compare with, and it passes. It finds copies, not retellings: read what you commit all the same.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

RUN = 5  # words in a row that make a phrase
BIGGEST = 4_000_000  # bytes of one file
SKIP = ("uv.lock", "LICENSE")
# what the owner or someone else wrote. Not the journal, the errands or the suggestions: black-box words those itself
FROM = ("inbox", "mail", "docs", "people", "places", "things", "projects", "notes", "lists", "receipts", "facts.md", "me.md",
        "rules.md", "reminders.json", "loose-ends.json", "plans.json", "hours.json", "owed.json", "bills.json", "parcels.json",
        "subscriptions.json")
NOT = ("wishes-for-black-box.md", "errands.md")
KIN = set("aunt boss brother cousin dad daughter doctor family father friend grandad grandma grandpa landlord mother mum "
          "nanna nannu partner sister son uncle wife husband the and for".split())
WORDS = re.compile(r"[\w€$%'’]+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\w)\+\d[\d ]{7,}\d")
NUMBER = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{7,}\b|\b\d{6,}\b")
MOMENT = re.compile(r"\b20\d\d-\d\d-\d\dT\d\d:\d\d")
HARMLESS = re.compile(r"(?i)example\.|\.example\b|\.test\b|noreply|no-reply|^\+?[\d ]*0{4}|^1?0+$")


def _folder(name: str, default: str) -> Path:
    return Path(os.environ.get(name) or default).expanduser()


def _config() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    return _folder("BLACK_BOX_HOME", str(base / "black-box"))


def _lines(path: Path) -> list[str]:
    try:
        return [x.strip() for x in path.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
    except OSError:
        return []


def _said(value) -> list[str]:
    """The texts in a JSON value. Its keys are black-box's own words."""
    if isinstance(value, dict):
        return [t for v in value.values() for t in _said(v)]
    if isinstance(value, list):
        return [t for v in value for t in _said(v)]
    return [value] if isinstance(value, str) else []


def _texts(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".json":
        return _said(json.loads(text))
    if path.suffix == ".jsonl":
        return [t for line in text.splitlines() if line.strip() for t in _said(json.loads(line))]
    if path.suffix == ".csv":
        return [cell for row in csv.reader(io.StringIO(text)) for cell in row]
    return text.splitlines()


def _phrases(text: str) -> set[str]:
    words = WORDS.findall(text.lower())
    runs = (words[i:i + RUN] for i in range(len(words) - RUN + 1))
    return {" ".join(run) for run in runs if sum(len(w) > 4 and w.isalpha() for w in run) >= 2}


class Private:
    """What is on this computer and nobody else's business."""

    def __init__(self, box: Path, config: Path):
        self.phrases: set[str] = set()
        self.exact: set[str] = set()  # addresses, numbers, moments, titles
        self.names: set[str] = {w.lower() for w in _lines(config / "private-words.txt")}
        self.paid: set[tuple[str, str]] = set()
        for name in FROM:
            top = box / name
            for path in [top] if top.is_file() else sorted(top.rglob("*")) if top.is_dir() else []:
                if path.suffix in (".md", ".json", ".jsonl", ".csv", ".txt") and path.name not in NOT:
                    self._read(path)
        for path in (box / "people").glob("*.md"):
            self.names |= {w for w in re.findall(r"[^\W\d_]{4,}", path.stem.lower()) if w not in KIN}
        self._ledger(box / "receipts" / "receipts.csv")
        for path in [config / "trips.json", config / "errand.toml", config / "mail.toml",
                     *sorted((config / "calendar-cache").glob("*.json"))]:
            self._calendar(path)
        user = Path.home().name
        if len(user) > 3 and user not in ("root", "runner", "user"):
            self.names.add(user.lower())
        self.exact = {x for x in self.exact if not HARMLESS.search(x)}

    def __bool__(self) -> bool:
        return bool(self.phrases or self.exact or self.names)

    def _read(self, path: Path) -> None:
        try:
            if path.stat().st_size > BIGGEST:
                return
            texts = _texts(path)
        except (OSError, ValueError):
            return
        for text in texts:
            self.phrases |= _phrases(text)
            self._numbers(text)

    def _numbers(self, text: str) -> None:
        for kind in (EMAIL, PHONE, NUMBER):
            self.exact |= {m.group().rstrip(".") for m in kind.finditer(text) if not MOMENT.match(m.group())
                           and not re.fullmatch(r"20\d\d-?\d\d-?\d\d.*", m.group())}

    def _ledger(self, path: Path) -> None:
        try:
            rows = list(csv.DictReader(path.open(encoding="utf-8")))
        except (OSError, ValueError):
            return
        for row in rows:
            shop = (WORDS.findall((row.get("merchant") or "").lower()) or [""])[0]
            try:
                total = f"{abs(float(row.get('total') or 0)):.2f}"
            except ValueError:
                continue
            if len(shop) > 2 and total != "0.00":
                self.paid.add((shop, total))

    def _calendar(self, path: Path) -> None:
        try:
            if path.suffix == ".toml":
                import tomllib

                for text in _said(tomllib.loads(path.read_text(encoding="utf-8"))):
                    self._numbers(text)
                    if path.name == "errand.toml" and len(text) > 7:
                        self.exact.add(text)
                return
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ImportError):
            return

        def walk(value) -> None:
            if isinstance(value, list):
                for v in value:
                    walk(v)
            elif isinstance(value, dict):
                if "holiday" not in str(value.get("calendar", "")).lower():
                    title = str(value.get("title") or "")
                    if len(title.split()) > 2 or re.search(r"\w/\w", title):
                        self.exact.add(title)
                    if len(str(value.get("where") or "")) > 6:
                        self.exact.add(str(value["where"]))
                if path.name == "trips.json" or value.get("kind") == "journey":
                    for key in ("start", "end"):
                        self.exact |= set(MOMENT.findall(str(value.get(key) or "")))
                for v in value.values():
                    walk(v)
        walk(data)

    def found(self, line: str) -> list[str]:
        low = line.lower()
        out = [f'"{p}"' for p in sorted(_phrases(line) & self.phrases)[:2]]
        out += [x for x in self.exact if x in line and re.search(rf"(?<![\w]){re.escape(x)}(?![\w])", line)]
        out += [n for n in self.names if n in low and re.search(rf"(?<![^\W_]){re.escape(n)}", low)]
        amounts = {f"{float(a.replace(',', '.')):.2f}" for a in re.findall(r"(?<![\d.,])\d{1,5}[.,]\d{1,2}(?![\d.,]\d)", line)}
        words = set(WORDS.findall(low))
        out += [f"{shop} {total}" for shop, total in self.paid if total in amounts and shop in words]
        return out


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout


def _staged() -> list[tuple[str, int, str]]:
    out, name, n = [], "", 0
    for line in _git("diff", "--cached", "--unified=0", "--no-color", "--no-ext-diff").splitlines():
        if line.startswith("+++ "):
            name = line[6:]
        elif line.startswith("@@"):
            n = int(re.search(r"\+(\d+)", line)[1])
        elif line.startswith("+"):
            out.append((name, n, line[1:]))
            n += 1
    return out


def _all() -> list[tuple[str, int, str]]:
    out = []
    for name in _git("ls-files").splitlines():
        try:
            out += [(name, n, x) for n, x in enumerate(Path(name).read_text(encoding="utf-8").splitlines(), 1)]
        except (OSError, UnicodeDecodeError):
            continue
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compares this repo with the private data on this computer.")
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--staged", action="store_true")
    what.add_argument("--all", action="store_true")
    what.add_argument("--text", metavar="FILE")
    ap.add_argument("--allow", action="store_true")
    args = ap.parse_args(argv)
    config = _config()
    private = Private(_folder("BLACK_BOX_DATA", "~/BlackBox"), config)
    if not private:
        print("privacy check: no data folder here, so nothing to compare with")
        return 0
    if args.text:
        text = sys.stdin.read() if args.text == "-" else Path(args.text).read_text(encoding="utf-8")
        lines = [("text", n, x) for n, x in enumerate(text.splitlines(), 1)]
    else:
        lines = [x for x in (_staged() if args.staged else _all()) if x[0] not in SKIP]
    allowed = set(_lines(config / "private-allowed.txt"))
    hits = [(name, n, [f for f in private.found(line) if f not in allowed]) for name, n, line in lines]
    hits = [h for h in hits if h[2]]
    if args.allow and hits:
        with open(config / "private-allowed.txt", "a", encoding="utf-8") as fh:
            fh.write("".join(f"{x}\n" for x in sorted({f for h in hits for f in h[2]})))
        print(f"privacy check: allowed {len(hits)} lines from now on")
        return 0
    for name, n, found in hits:
        print(f"{name}:{n}: {'; '.join(found)}", file=sys.stderr)
    if hits:
        print(f"\nprivacy check: {len(hits)} lines match your own data. Use invented names, amounts, dates and words. If they are "
              "harmless, run it again with --allow.", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
