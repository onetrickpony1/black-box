"""Lists (shopping, to do, films to see): one line for each thing, ticked off where it stands.

A list is a note in ``lists/`` with ``- [ ] milk`` and ``- [x] eggs`` lines. Lists from before this were notes that only
ever grew ("milk" on one day, "~~milk~~ (got it)" on the next), so whatever is there is read, and the next change writes
it back with each thing once. Text that isn't an item stays, below the list. git has every earlier version.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .redact import redact
from .store import FilingError, Store, front_matter, read_front_matter, slug, slugs_before

ITEM = re.compile(r"^\s*(?P<bullet>[-*+]\s+|\d+[.)]\s+)?(?P<box>\[[ xX]\]\s*)?(?P<text>.*\S)\s*$")
STRUCK = re.compile(r"^~~(.+?)~~\s*(.*)$")
AFTER = re.compile(r"\s*\((?:got it|got|done|bought|have it|ticked off|\d{4}-\d{2}-\d{2})\)$", re.I)
MARKS = re.compile(r"^[!-/:-@\[-`{-~\s]+$")  # "---", "[ ]": layout, not a thing
DATED = re.compile(r"^##\s+\d{4}-\d{2}-\d{2}\s*$")
SMALL = {"the", "a", "an", "some", "my", "to", "of", "and", "that", "buy", "get"}
# one list, whatever they call it today
SAME = ({"shopping", "groceries", "grocery", "supermarket"}, {"todo", "task", "thingstodo"},
        {"film", "movie", "filmstosee", "moviestosee", "filmstowatch", "moviestowatch", "towatch"})
ALL = {"all", "everything", "all of it", "the lot"}


class Item:
    def __init__(self, text: str, done: bool = False):
        self.text, self.done = text, done

    @property
    def key(self) -> str:
        """What makes two of them the same thing. Of an emoji on its own that is itself, however it is to be drawn."""
        return " ".join(re.findall(r"\w+", self.text.casefold())) or " ".join(self.text.replace("\ufe0f", "").split())

    @property
    def telling(self) -> set[str]:
        found = set(self.key.split())
        return found - SMALL or found


def _tight(name: str) -> str:
    """"To-do list", "todos" and "to do" are one list."""
    return re.sub(r"lists?$", "", slug(name).replace("-", "")).rstrip("s") or slug(name)


def _paths(store: Store) -> list[Path]:
    return sorted((store.root / "lists").glob("*.md"))


def _find(store: Store, name: str) -> Path | None:
    want = _tight(name)
    there = {_tight(p.stem): p for p in _paths(store)}
    for path in _paths(store):  # one whose name was cut at its accents goes by its title
        title = _read(path)[1]
        if path.stem in slugs_before(title):
            there.setdefault(_tight(title), path)
    alike = {_tight(n) for group in SAME if want in {_tight(n) for n in group} for n in group}
    return there.get(want) or next((p for key, p in there.items() if key in alike), None)


def _holding(store: Store, wanted: list[str]) -> Path | None:
    """The only list that has something they say they got, for "got the milk" with no list named."""
    found = []
    for path in _paths(store):
        _, title, items, _ = _read(path)
        for text in wanted:
            try:
                left = [i for i in items if not i.done]
                if " ".join(text.casefold().split()) not in ALL and _pick(left, text, title):
                    found.append(path)
                    break
            except FilingError:
                continue
    return found[0] if len(found) == 1 else None


def _read(path: Path) -> tuple[dict, str, list[Item], list[str]]:
    """The note's fields, its title, its items (each once) and the lines that aren't items."""
    fields, body = read_front_matter(path.read_text(encoding="utf-8", errors="replace"))
    title, items, rest = str(fields.get("title") or path.stem.replace("-", " ")), [], []
    for line in body.splitlines():
        if not line.strip() or DATED.match(line) or line.startswith("# "):
            continue
        m = ITEM.match(line)
        plain = not m or not (m["bullet"] or m["box"] or m["text"].startswith("~~"))
        if m and not m["box"] and MARKS.match(m["text"]):
            continue
        # the links below a note are a line without a bullet. An item may have one in it
        if not m or line.startswith("#") or (plain and ("[[" in line or len(line) > 80 or line.rstrip().endswith("."))):
            rest.append(line.rstrip())
            continue
        done, text = (m["box"] or "").strip().casefold() == "[x]", m["text"]
        if struck := STRUCK.match(text):
            done, text = True, f"{struck[1]} {struck[2]}".strip()
        text = AFTER.sub("", text) if done else text
        pieces = [p.strip() for p in text.split(",")]
        for piece in pieces if plain and len(pieces) > 1 and all(0 < len(p.split()) < 5 for p in pieces) else [text]:
            _merge(items, Item(piece, done))
    return fields, title, items, rest


def _merge(items: list[Item], new: Item) -> bool:
    """Adds an item, or changes the one that is there. What is written later counts: "Book dentist", then
    "[x] Book dentist: Fri 15 Jan" is one thing, done. False when nothing changed."""
    if not new.key:
        return False
    for item in items:
        if item.key == new.key or (new.done and new.key.startswith(item.key + " ")):
            changed = item.done != new.done
            item.done = new.done
            item.text = new.text if len(new.text) > len(item.text) else item.text
            return changed
    items.append(new)
    return True


def _write(path: Path, fields: dict, title: str, items: list[Item], rest: list[str]) -> None:
    lines = [f"- [{'x' if i.done else ' '}] {i.text}" for i in sorted(items, key=lambda i: i.done)]
    path.write_text(front_matter(fields) + f"# {title}\n\n" + "\n".join(lines) + "\n"
                    + ("\n" + "\n".join(rest) + "\n" if rest else ""), encoding="utf-8")


def _pick(items: list[Item], wanted: str, title: str) -> list[Item]:
    """The items the owner means: all, the one with that name, or the only one that fits ("milk" for "oat milk 2 l")."""
    if " ".join(wanted.casefold().split()) in ALL:
        return list(items)
    ask = Item(wanted)
    exact = [i for i in items if i.key == ask.key]
    fits = exact or [i for i in items if ask.telling <= i.telling or i.telling <= ask.telling]
    if len(fits) == 1:
        return fits
    if fits:
        raise FilingError(f"\"{wanted}\" could be any of these, ask which: " + "; ".join(i.text for i in fits))
    there = "; ".join(i.text for i in items) or "nothing left"
    raise FilingError(f"\"{wanted}\" isn't on {title}, which has: {there}")


def change(store: Store, name: str, add: list[str] | None = None, done: list[str] | None = None,
           remove: list[str] | None = None) -> str:
    """Adds, ticks off and takes out. What can't be found is said after what is left on the list, and doesn't hold up the
    rest ("got the milk, eggs and bread", with no bread on it)."""
    with store.locked():
        path = _find(store, name) if name.strip() else None
        if path is None and (done or remove):
            path = _holding(store, [*(done or []), *(remove or [])])
        if path is None and not name.strip():
            names = _titles(store)
            if add or len(names) != 1:
                raise FilingError("say which list" + (f". There is: {', '.join(names)}" if names else
                                                      ", as there is none yet"))
            path = _paths(store)[0]
        if path is None:
            if done or remove or not add:
                raise FilingError(f"there is no {name} list" + (f". There is: {', '.join(names)}"
                                                                if (names := _titles(store)) else ", nor any other"))
            title = redact(" ".join(name.split()))
            path = store.root / "lists" / f"{slug(title)}.md"
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fields: dict = {"title": title, "kind": "lists", "created": date.today().isoformat()}
            items: list[Item] = []
            rest: list[str] = []
        else:
            fields, title, items, rest = _read(path)
        missed: list[str] = []
        ticked, out = [], []
        for text in done or []:
            open_ones = [i for i in items if not i.done]
            if Item(text).key in {i.key for i in items if i.done} - {i.key for i in open_ones}:
                ticked.append(text)
                continue  # ticked off already
            try:
                for item in _pick(open_ones, text, title):
                    item.done = True
                ticked.append(text)
            except FilingError as exc:
                missed.append(str(exc))
        for text in remove or []:
            try:
                gone = _pick(items, text, title)
                items = [i for i in items if i not in gone]
                out.append(text)
            except FilingError as exc:
                missed.append(str(exc))
        if missed and not (ticked or out or add):
            raise FilingError(". ".join(missed))
        for text in add or []:
            _merge(items, Item(redact(" ".join(text.split()))))
        if add or done or remove:
            _write(path, fields, title, items, rest)
            what = "; ".join(f"{word} {', '.join(texts)}" for word, texts in (
                ("added", add), ("ticked off", ticked), ("took out", out)) if texts)
            store.commit(f"{title}: {redact(what)[:80]}")
    # one that isn't there says what is: that is said already
    short = [m.split(", which has: ")[0] for m in missed]
    return _said(title, items) + (f". Not done: {'; '.join(short)}" if short else "")


def _said(title: str, items: list[Item]) -> str:
    left = [i.text for i in items if not i.done]
    return f"{title}: " + ("; ".join(left) if left else "nothing left on it")


def note(store: Store, title: str, body: str, links: list[str] | None = None, when: str | None = None) -> str:
    """Something for a list that came as a note: filed, and written with each thing once."""
    with store.locked():
        found = _find(store, title)
        filed = store.file_note("lists", found.stem if found else title, body, links, when)
        path = store.root / filed.path
        fields, name, items, rest = _read(path)
        _write(path, fields, name, items, rest)
        store.commit(f"{name}: one line for each thing")
    return _said(name, items)


def _titles(store: Store) -> list[str]:
    return [_read(p)[1] for p in sorted((store.root / "lists").glob("*.md"))]


def show(store: Store, name: str = "") -> str:
    """What is left on a list, or on every list."""
    if name.strip():
        return change(store, name)
    lines = [_said(title, items) for _, title, items, _ in
             (_read(p) for p in sorted((store.root / "lists").glob("*.md")))]
    return "\n".join(lines) or "There are no lists yet"
