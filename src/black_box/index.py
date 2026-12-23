"""The search index: SQLite full-text search over every note in the data folder, plus local embeddings so
notes are found by meaning too.

The index is a cache. It is built from the files, can be deleted at any time, and is never committed.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
from datetime import date, datetime
from pathlib import Path

from . import embed
from .redact import redact, text_of
from .store import _readable, read_front_matter

log = logging.getLogger(__name__)
INDEXED = (".md", ".txt")
SMALL_WORDS = set("a an and are at been by did do does for from had has have how i in is it its me my of on or our that the "
                  "their there they this to was we were what when where which who whose why with you your".split())
SENSES_INDEXED = {"browser", "shell", "claude", "git", "files", "calendar", "plex", "photos"}
SKIP_FILES = {"AGENTS.md", "rules.md", "mail_rules.md", "CLAUDE.md"}  # instructions for Claude, not things you filed
DB_NAME = ".index.db"
READ = "2"  # how a file is read into the index. Another number, and the files are read again, once
SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, kind TEXT, day TEXT, title TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(path UNINDEXED, title, body,
    tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS vectors(path TEXT, chunk INT, text TEXT, vec BLOB);
CREATE INDEX IF NOT EXISTS vectors_path ON vectors(path);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""
DATE_IN_PATH = re.compile(r"(\d{4})[/-](\d{2})[/-](\d{2})")


def open_cache(path: Path, schema: str) -> sqlite3.Connection:
    """A database that only holds what can be read again (this index, the drive's catalogue). One damaged by a power cut
    is started afresh: otherwise the chat would have no tools at all until somebody deleted it."""
    for last_try in (False, True):
        db = sqlite3.connect(path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")  # searches read while another process writes
            db.executescript(schema)
            db.execute("SELECT count(*) FROM files").fetchone()
            return db
        except sqlite3.DatabaseError as exc:
            db.close()
            if last_try or isinstance(exc, sqlite3.OperationalError):  # busy, or a full disk: the file is fine
                raise
            log.warning("%s was damaged (%s) and is made again", path.name, exc)
            for suffix in ("", "-wal", "-shm"):
                path.with_name(path.name + suffix).unlink(missing_ok=True)
    raise AssertionError("not reached")


class Index:
    def __init__(self, root: Path, embedder: embed.Embedder | None = None):
        self.root = Path(root)
        self.embedder = embedder
        self._matrix = None  # (paths, chunk texts, vectors), loaded on the first meaning search
        self.db = open_cache(self.root / DB_NAME, SCHEMA)
        read = self.db.execute("SELECT value FROM meta WHERE key = 'read'").fetchone()
        if read is None or read[0] != READ:  # the day records had their secrets taken out before they were written
            for table in ("files", "docs", "vectors"):
                self.db.execute(f"DELETE FROM {table} WHERE path NOT LIKE 'senses/%' AND path NOT LIKE 'mail/%'")
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('read', ?)", (READ,))
            self.db.commit()
        if embedder is not None:
            model = self.db.execute("SELECT value FROM meta WHERE key = 'model'").fetchone()
            if model is None or model[0] != embedder.model_name:  # another model's vectors can't be compared
                self.db.execute("DELETE FROM vectors")
                self.db.execute("DELETE FROM files")
                self.db.execute("DELETE FROM docs")
                self.db.execute("INSERT OR REPLACE INTO meta VALUES ('model', ?)", (embedder.model_name,))
                self.db.commit()

    def close(self) -> None:
        self.db.close()

    def update(self) -> int:
        """Bring the index up to date with the folder. Returns how many files were added, changed or removed."""
        seen: dict[str, float] = {}
        for path in self._files():
            try:
                seen[path.relative_to(self.root).as_posix()] = path.stat().st_mtime
            except OSError:  # moved or deleted since it was listed
                continue
        known = dict(self.db.execute("SELECT path, mtime FROM files"))
        changed = 0
        try:
            for rel in known.keys() - seen.keys():
                self._drop(rel)
                changed += 1
            for rel, mtime in seen.items():
                if known.get(rel) != mtime:
                    self._add(rel, mtime)
                    changed += 1
                    if changed % 20 == 0:
                        self.db.commit()  # a long first run doesn't keep another process waiting
            self.db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            self.db.rollback()  # another process is indexing the same files: search what is there already
            log.warning("the search index is busy, so the newest files may not be found yet")
        if changed:
            self._matrix = None
        return changed

    def search(self, query: str, since: str = "", until: str = "", kinds: list[str] | None = None,
               limit: int = 20) -> list[dict[str, str]]:
        if not re.search(r"\w", query):
            return []
        hits: list[dict[str, str]] = []
        for wanted in ways(query):
            if hits := self._match(wanted, since, until, kinds, limit):
                break
        if self.embedder is None:
            return hits
        by_path = {h["path"]: h for h in hits}
        meaning = self._meaning(query, since, until, kinds, limit)
        for path, snippet in meaning:
            by_path.setdefault(path, {**self._file(path), "snippet": snippet})
        order = embed.fuse([h["path"] for h in hits], [p for p, _ in meaning])
        return [by_path[p] for p in order if p in by_path][:limit]

    def _meaning(self, query: str, since: str, until: str, kinds: list[str] | None,
                 limit: int) -> list[tuple[str, str]]:
        """Paths whose text is closest in meaning to the query, best first, with the closest chunk."""
        if self._matrix is None:
            rows = self.db.execute("SELECT v.path, v.text, v.vec, f.kind, f.day FROM vectors v "
                                   "JOIN files f ON f.path = v.path").fetchall()
            self._matrix = ([r[0] for r in rows], [r[1] for r in rows], [(r[3], r[4]) for r in rows],
                            embed.from_blobs([r[2] for r in rows]))
        paths, texts, meta, matrix = self._matrix
        if not paths:
            return []
        scores = matrix @ self.embedder.embed([query])[0]
        best: dict[str, tuple[float, str]] = {}
        for i in scores.argsort()[::-1]:
            kind, day = meta[i]
            if scores[i] < 0.3 or (kinds and kind not in kinds) or (since and day < since) or (until and day > until):
                continue
            if paths[i] not in best:
                best[paths[i]] = (float(scores[i]), texts[i])
                if len(best) >= limit:
                    break
        return [(p, " ".join(t.split())[:240]) for p, (_, t) in best.items()]

    def _file(self, path: str) -> dict[str, str]:
        row = self.db.execute("SELECT kind, day, title FROM files WHERE path = ?", (path,)).fetchone()
        kind, day, title = row or ("", "", "")
        return {"path": path, "kind": kind, "day": day, "title": title}

    def on_day(self, day: str, limit_chars: int = 4000) -> list[dict[str, str]]:
        """Everything dated `day`: the journal page, what arrived, receipts, notes started that day."""
        rows = self.db.execute("SELECT f.path, f.kind, f.title, d.body FROM files f JOIN docs d ON d.path = f.path "
                               "WHERE f.day = ? ORDER BY f.kind = 'journal' DESC, f.path", (day,))
        return [{"path": p, "kind": k, "title": t, "text": b[:limit_chars]} for p, k, t, b in rows]

    def _match(self, fts: str, since: str, until: str, kinds: list[str] | None, limit: int) -> list[dict[str, str]]:
        sql = ("SELECT f.path, f.kind, f.day, f.title, snippet(docs, 2, '**', '**', ' … ', 24) "
               "FROM docs JOIN files f ON f.path = docs.path WHERE docs MATCH ?")
        args: list[object] = [fts]
        if since:
            sql += " AND f.day >= ?"
            args.append(since)
        if until:
            sql += " AND f.day <= ?"
            args.append(until)
        if kinds:
            sql += f" AND f.kind IN ({', '.join('?' for _ in kinds)})"
            args += kinds
        sql += " ORDER BY bm25(docs, 0, 5.0, 1.0) LIMIT ?"
        args.append(limit)
        return [{"path": p, "kind": k, "day": d, "title": t, "snippet": s}
                for p, k, d, t, s in self.db.execute(sql, args)]

    def _files(self):
        for folder, folders, names in os.walk(self.root):
            if Path(folder) == self.root:  # .git alone can hold more files than everything filed
                folders[:] = [f for f in folders if not f.startswith(".")]
                names = [n for n in names if not n.startswith(".")]
            yield from self._wanted(Path(folder, name) for name in names)

    def _wanted(self, paths):
        for path in paths:
            rel = path.relative_to(self.root)
            if rel.as_posix() in SKIP_FILES or path.suffix.lower() not in (*INDEXED, ".jsonl") or not path.is_file():
                continue
            if _readable(rel.as_posix()) != rel.as_posix():  # SQLite can't take the name, and nothing would be found at all
                continue
            if rel.parts[0] == "senses":
                if path.suffix == ".jsonl" and len(rel.parts) == 3 and rel.parts[1] in SENSES_INDEXED:
                    yield path
            elif rel.parts[0] == "mail":
                if path.suffix == ".jsonl" and len(rel.parts) == 4:  # mail/YYYY/MM/DD.jsonl
                    yield path
            elif path.suffix.lower() in INDEXED:
                yield path

    def _add(self, rel: str, mtime: float) -> None:
        records = rel.startswith(("senses/", "mail/")) and rel.endswith(".jsonl")
        try:
            data = (self.root / rel).read_bytes()
        except OSError:
            self._drop(rel)
            return
        # a file the owner sent is kept as it was, and what is found here goes to Claude
        text = data.decode("utf-8", "replace") if records else redact(text_of(data) or "")
        self._drop(rel)
        if rel.startswith("mail/"):
            fields, body = _mail_text(rel, text)
        elif rel.endswith(".jsonl"):
            fields, body = _sense_text(rel, text)
        else:
            fields, body = read_front_matter(text)
        parts = rel.split("/")
        kind = parts[0] if len(parts) > 1 else "root"  # the top folder: inbox, receipts, people...
        title = str(fields.get("title") or fields.get("merchant") or _heading(body) or redact(Path(rel).stem))
        day = _day(fields, rel, mtime)
        self.db.execute("INSERT INTO files(path, mtime, kind, day, title) VALUES (?, ?, ?, ?, ?)",
                        (rel, mtime, kind, day, title))
        extra = " ".join(str(v) for k, v in fields.items() if k not in ("title", "kind"))
        self.db.execute("INSERT INTO docs(path, title, body) VALUES (?, ?, ?)", (rel, title, f"{body}\n{extra}"))
        # raw records and mail: words only (the journal has meaning)
        if self.embedder is not None and parts[0] not in ("senses", "mail"):
            pieces = embed.chunks(f"{title}\n{body}\n{extra}")
            if pieces:
                vectors = self.embedder.embed(pieces)
                self.db.executemany("INSERT INTO vectors(path, chunk, text, vec) VALUES (?, ?, ?, ?)",
                                    [(rel, i, t, embed.to_blob(v)) for i, (t, v) in enumerate(zip(pieces, vectors))])

    def _drop(self, rel: str) -> None:
        self.db.execute("DELETE FROM files WHERE path = ?", (rel,))
        self.db.execute("DELETE FROM docs WHERE path = ?", (rel,))
        self.db.execute("DELETE FROM vectors WHERE path = ?", (rel,))


def _sense_text(rel: str, text: str) -> tuple[dict[str, object], str]:
    """A day's raw record from one sense as searchable lines: time, what, and the address for web pages."""
    import json

    _, sense, name = rel.split("/")
    lines = []
    for raw in text.split("\n"):  # splitlines() would also break at a U+2028 in a page's title
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        url = (e.get("data") or {}).get("url", "")
        lines.append(f"{str(e.get('time', ''))[11:16]} {e.get('text', '')}" + (f" {url}" if url else ""))
    day = name.removesuffix(".jsonl")
    return {"date": day, "title": f"{sense} on {day}"}, "\n".join(lines)


def _mail_text(rel: str, text: str) -> tuple[dict[str, object], str]:
    """A day's mail as searchable lines: time, who from, to which account, the subject, the summary and the id
    (for read_email and draft_reply)."""
    import json

    _, year, month, name = rel.split("/")
    day = f"{year}-{month}-{name.removesuffix('.jsonl')}"
    lines = []
    for raw in text.split("\n"):
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        sender = " ".join(str(r.get(k) or "") for k in ("from_name", "from")).strip()
        lines.append(f"{str(r.get('time', ''))[11:16]} mail from {sender} to {r.get('to', '')}: "
                     f"{r.get('subject', '')}" + (f". {r['summary']}" if r.get("summary") else "")
                     + (f" (id {r['id']})" if r.get("id") else ""))
    return {"date": day, "title": f"mail on {day}"}, "\n".join(lines)


def ways(query: str) -> list[str]:
    """A question as full-text searches, to try in turn until one finds something: every word that says something, then
    those words with other endings, then any of them."""
    said = re.findall(r"\w+", query)
    words = [w for w in said if w.casefold() not in SMALL_WORDS] or said  # "where did I put the key?": put, key
    if not words:
        return []
    out = [" ".join(f'"{w}"' for w in words), " ".join(_stem(w) for w in words), " OR ".join(_stem(w) for w in words)]
    return list(dict.fromkeys(out))


def _stem(word: str) -> str:
    """The word, also with another ending: "receipts" finds "receipt", "delivery" finds "delivered". Short words and
    numbers stay whole: "car" isn't "care"."""
    if len(word) < 5 or not word.isalpha():
        return f'"{word}"'
    low = word.lower()
    for ending, left in (("ies", 5), ("es", 4), ("s", 4), ("y", 5)):
        if low.endswith(ending) and not low.endswith("ss") and len(word) - len(ending) >= left:
            word = word[:-len(ending)]
            break
    return f'"{word}"*'


def _heading(body: str) -> str:
    m = re.search(r"^# (.+)$", body, re.MULTILINE)
    return m.group(1).strip() if m else ""


def _day(fields: dict[str, object], rel: str, mtime: float) -> str:
    for key in ("date", "created"):
        value = fields.get(key)
        if isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}", value):
            return value[:10]
    m = DATE_IN_PATH.search(rel)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            pass
    return datetime.fromtimestamp(mtime).date().isoformat()
