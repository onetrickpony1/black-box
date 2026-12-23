"""Reads a whole drive (iCloud Drive by default) in short sessions that carry on where the last one stopped.

The drive is a network mount: listing a folder is slow and reading a file downloads it. So the work is split:

1. **Listing.** When the drive is an rclone mount, rclone lists the whole remote in one call (a few minutes for
   thousands of files, far faster than walking the mount folder by folder), at most every `RELIST_REMOTE`.
   Otherwise folders wait in a queue, and each session lists as many as fit in its time. Either way every file's
   path, size and date is recorded.
2. **Reading.** Documents up to `MAX_BYTES` have their text extracted once, and again only when they change.
   Everything else (videos, archives, game saves) stays in the catalogue only.

The mount can be away for days, or hang. Then nothing is listed, read or forgotten, and no document is given up on.

`Diary` and `Obsidian` go first in both, since they say the most about you. All of it is kept in `.drive.db` in
the data folder, which is not committed: it can be rebuilt, and holds far more than the notes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from html import unescape
from pathlib import Path

from . import embed
from .config import config_dir
from .index import open_cache, ways
from .redact import redact
from .texts import plain

DB_NAME = ".drive.db"
MAX_BYTES = 20 * 1024 * 1024
MAX_CHARS = 200_000
RELIST_AFTER = 7 * 86400
RELIST_REMOTE = 6 * 3600
RETRIES = 3
AGAIN = 7 * 86400  # documents that couldn't be opened RETRIES times get another go this often
PRIORITY = ("Diary", "Obsidian", "Documents", "Important Documents", "Travel Documents", "Thesis", "University")
PLAIN = {".md", ".txt", ".csv", ".json", ".tex", ".org", ".rst", ".log", ".yaml", ".yml", ".tsv"}
MARKUP = {".html", ".htm", ".xml", ".rtf"}
ZIPPED = {".docx": "word/document.xml", ".odt": "content.xml", ".pptx": None, ".xlsx": "xl/sharedStrings.xml"}
READABLE = PLAIN | MARKUP | set(ZIPPED) | {".pdf"}
PACKAGES = {".app", ".photoslibrary", ".pages", ".numbers", ".key", ".fcpbundle", ".bundle", ".band", ".logicx"}
SKIP_DIRS = {".git", "node_modules", ".Trash", "__pycache__", ".venv", ".cache"}
# asked in a process of its own: on a mount that hangs, the question itself never returns
LOOK = """
import os, sys
try:
    with os.scandir(sys.argv[1]) as found:  # a hidden placeholder (.mounted) doesn't count
        print("there" if any(not e.name.startswith(".") for e in found) else "empty")
except (FileNotFoundError, NotADirectoryError):
    print("missing")
except OSError:
    print("silent")
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS dirs(path TEXT PRIMARY KEY, listed REAL DEFAULT 0, priority INT DEFAULT 9);
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INT, mtime REAL, ext TEXT, priority INT,
    state TEXT DEFAULT '', note TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS files_state ON files(state, priority);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS vectors(path TEXT, chunk INT, text TEXT, vec BLOB);
CREATE INDEX IF NOT EXISTS vectors_path ON vectors(path);
CREATE VIRTUAL TABLE IF NOT EXISTS text USING fts5(path UNINDEXED, name, body,
    tokenize = 'unicode61 remove_diacritics 2');
"""


class Drive:
    def __init__(self, root: Path, drive: Path, remote: str | None = None, embedder: embed.Embedder | None = None):
        self.root = Path(root)
        self.drive = Path(drive).expanduser()
        self.remote = rclone_remote(self.drive) if remote is None else remote
        self.embedder = embedder
        self.away = ""  # why the last session couldn't read the drive, as away() gives it
        self._matrix = None
        self._matrix_key = None
        self.db = open_cache(self.root / DB_NAME, SCHEMA)
        self.db.create_function("plain", 1, plain, deterministic=True)  # SQLite's own lower() knows only A to Z
        if embedder is not None and self._meta("model") != embedder.model_name:
            self.db.execute("DELETE FROM vectors")  # another model's vectors can't be compared: embed again
            self._meta("model", embedder.model_name)
            self.db.commit()

    def close(self) -> None:
        self.db.close()

    def run(self, seconds: float, list_share: float = 0.5) -> dict[str, int]:
        """List, then read, within `seconds`. Listing gets `list_share` of the time while folders are waiting."""
        self.away = away(self.drive, 60)
        if self.away:
            return {"listed": 0, "read": 0, "error": 1}
        lock = _lock(self.root / ".drive.lock")
        if lock is None:
            return {"listed": 0, "read": 0, "busy": 1}  # another session is reading: it carries on alone
        start = time.monotonic()
        self.db.execute("UPDATE files SET state = '' WHERE state = 'retry'")  # last session's read errors
        self._try_again()
        self.db.commit()
        if self.remote:
            listed = self.list_remote()
        else:
            listed = self.list_some(start + seconds * list_share)
        read = self.read_some(start + seconds)
        lock.close()
        return {"listed": listed, "read": read}

    # listing

    def list_some(self, deadline: float) -> int:
        if not self.db.execute("SELECT 1 FROM dirs LIMIT 1").fetchone():
            self.db.execute("INSERT INTO dirs(path, priority) VALUES ('', 0)")
        done = 0
        while time.monotonic() < deadline:
            row = self.db.execute(
                "SELECT path FROM dirs WHERE listed < ? ORDER BY listed = 0 DESC, priority, listed LIMIT 1",
                (time.time() - RELIST_AFTER,)).fetchone()
            if row is None:
                break
            self._list(row[0])
            done += 1
        self.db.commit()
        return done

    def _list(self, rel: str) -> None:
        folder = self.drive / rel if rel else self.drive
        seen_files: set[str] = set()
        try:
            entries = list(os.scandir(folder))
        except (FileNotFoundError, NotADirectoryError):
            if rel and self._mounted():  # the folder was deleted (the drive itself is still there)
                self._forget_tree(rel)
                return
            self.db.execute("UPDATE dirs SET listed = ? WHERE path = ?", (time.time() - RELIST_AFTER + 3600, rel))
            return
        except OSError:
            # A network hiccup, not an empty folder: keep what is known and try again in an hour
            self.db.execute("UPDATE dirs SET listed = ? WHERE path = ?", (time.time() - RELIST_AFTER + 3600, rel))
            return
        seen_dirs: set[str] = set()
        for entry in entries:
            name = entry.name
            path = f"{rel}/{name}" if rel else name
            if name.startswith(".") or name in SKIP_DIRS:
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                st = entry.stat(follow_symlinks=False)
            except OSError:
                seen_dirs.add(path)  # couldn't look at it this time: keep whatever it was
                seen_files.add(path)
                continue
            ext = Path(name).suffix.lower()
            if is_dir and ext not in PACKAGES:
                seen_dirs.add(path)
                self.db.execute("INSERT OR IGNORE INTO dirs(path, priority) VALUES (?, ?)", (path, _priority(path)))
                continue
            seen_files.add(path)
            old = self.db.execute("SELECT size, mtime FROM files WHERE path = ?", (path,)).fetchone()
            if old and old == (st.st_size, st.st_mtime):
                continue
            state = "" if ext in READABLE and st.st_size <= MAX_BYTES and not is_dir else "skip"
            self.db.execute("INSERT OR REPLACE INTO files(path, size, mtime, ext, priority, state) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (path, st.st_size, st.st_mtime, ext, _priority(path), state))
            if old:
                self._drop_text(path)
        if not seen_files and not seen_dirs and not self._mounted():
            # nothing in a folder of a drive that isn't there (an unmounted mount point): forget nothing
            self.db.execute("UPDATE dirs SET listed = ? WHERE path = ?", (time.time() - RELIST_AFTER + 3600, rel))
            return
        # files and folders that went away from this folder
        prefix = f"{rel}/" if rel else ""
        for (path,) in self.db.execute("SELECT path FROM files WHERE path LIKE ? ESCAPE '\\'",
                                       (_like(prefix) + "%",)).fetchall():
            if "/" not in path[len(prefix):] and path not in seen_files:
                self.db.execute("DELETE FROM files WHERE path = ?", (path,))
                self._drop_text(path)
        for (path,) in self.db.execute("SELECT path FROM dirs WHERE path LIKE ? ESCAPE '\\' AND path != ''",
                                       (_like(prefix) + "%",)).fetchall():
            if "/" not in path[len(prefix):] and path not in seen_dirs:
                self._forget_tree(path)
        self.db.execute("UPDATE dirs SET listed = ? WHERE path = ?", (time.time(), rel))

    def _mounted(self) -> bool:
        """Whether the drive is really there. An unmounted mount point is an empty folder, and treating that as
        "everything was deleted" would throw away the whole catalogue."""
        return not away(self.drive, 60)

    def _drop_text(self, path: str) -> None:
        """A file's text and its meaning-search vectors."""
        self.db.execute("DELETE FROM text WHERE path = ?", (path,))
        if self.db.execute("DELETE FROM vectors WHERE path = ?", (path,)).rowcount:
            self._bump()

    def _forget_tree(self, rel: str) -> None:
        """A deleted folder: it, its subfolders and their files leave the catalogue and search."""
        like = _like(rel + "/") + "%"
        for (path,) in self.db.execute("SELECT path FROM files WHERE path LIKE ? ESCAPE '\\'", (like,)).fetchall():
            self._drop_text(path)
        self.db.execute("DELETE FROM files WHERE path LIKE ? ESCAPE '\\'", (like,))
        self.db.execute("DELETE FROM dirs WHERE path = ? OR path LIKE ? ESCAPE '\\'", (rel, like))

    def _bump(self) -> None:
        """Count a change to the vectors, so a long-running search notices and reloads them."""
        self._meta("vectors_version", str(int(self._meta("vectors_version") or 0) + 1))

    def list_remote(self, force: bool = False) -> int:
        """List the whole rclone remote in one call and bring the catalogue in line with it. Returns the number
        of files listed, or 0 when the last listing is recent enough."""
        last = float(self._meta("remote_listed") or 0)
        if not force and time.time() - last < RELIST_REMOTE:
            return 0
        try:
            out = subprocess.run(["rclone", "lsjson", "-R", "--files-only", "--no-mimetype", self.remote],
                                 capture_output=True, text=True, timeout=1200, check=False)
            entries = json.loads(out.stdout) if out.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            entries = None
        if not isinstance(entries, list):
            return 0
        self.sync(entries)
        self._meta("remote_listed", str(time.time()))
        self.db.commit()
        return len(entries)

    def sync(self, entries: list[dict]) -> None:
        """Make the catalogue match a full listing: new and changed files are queued for reading, gone ones go."""
        from datetime import datetime

        known = {p: (s, m) for p, s, m in self.db.execute("SELECT path, size, mtime FROM files")}
        seen = set()
        for e in entries:
            path = e.get("Path") or ""
            if not path or any(part.startswith(".") or part in SKIP_DIRS for part in path.split("/")):
                continue
            seen.add(path)
            size = int(e.get("Size") or 0)
            try:
                mtime = datetime.fromisoformat(str(e.get("ModTime"))).timestamp()
            except ValueError:
                mtime = 0.0
            if known.get(path) == (size, mtime):
                continue
            ext = Path(path).suffix.lower()
            state = "" if (ext in READABLE or ext == ".pages") and 0 < size <= MAX_BYTES else "skip"
            self.db.execute("INSERT OR REPLACE INTO files(path, size, mtime, ext, priority, state) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (path, size, mtime, ext, _priority(path), state))
            if path in known:
                self._drop_text(path)
        for path in known.keys() - seen:
            self.db.execute("DELETE FROM files WHERE path = ?", (path,))
            self._drop_text(path)

    def _meta(self, key: str, value: str | None = None) -> str | None:
        if value is not None:
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
            return value
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    # reading

    def _try_again(self) -> None:
        """Documents that were given up on because they couldn't be opened wait to be read again, every AGAIN."""
        last = float(self._meta("tried_again") or 0)
        if time.time() - last < AGAIN:
            return
        self.db.execute("UPDATE files SET state = '', note = '' WHERE state = 'fail' AND (note GLOB '[0-9]: *' "
                        "OR note LIKE ?)", ("Command '['pdftotext'%",))
        if not last:  # before this was kept, a PDF on a drive that was away counted as one without text
            self.db.execute("UPDATE files SET state = '' WHERE state = 'empty' AND ext = '.pdf'")
        self._meta("tried_again", str(time.time()))

    def read_some(self, deadline: float) -> int:
        done = 0
        # without pdftotext these wait until it is installed
        which = "" if shutil.which("pdftotext") else "AND ext NOT IN ('.pdf', '.pages') "
        while time.monotonic() < deadline:
            row = self.db.execute("SELECT path, ext FROM files WHERE state = '' " + which
                                  + "ORDER BY priority, mtime DESC LIMIT 1").fetchone()
            if row is None:
                break
            path, ext = row
            try:
                text = extract(self.drive / path, ext)
                state, note = ("done", "") if text.strip() else ("empty", "")
            except (OSError, subprocess.TimeoutExpired) as exc:  # the mount had a hiccup: try again next session, up to RETRIES times
                tries = self.db.execute("SELECT note FROM files WHERE path = ?", (path,)).fetchone()[0] or ""
                count = int(tries.split(":", 1)[0]) + 1 if re.match(r"\d+:", tries) else 1
                text, state, note = "", "retry" if count < RETRIES else "fail", f"{count}: {str(exc)[:180]}"
            except Exception as exc:  # noqa: BLE001 - a broken file must never stop the rest
                text, state, note = "", "fail", str(exc)[:200]
            if state != "done" and (gone := away(self.drive, 60)):
                self.away = gone
                break  # the drive went away, which says nothing about this document: it waits
            if text.strip():
                body = redact(text[:MAX_CHARS])
                self.db.execute("DELETE FROM text WHERE path = ?", (path,))
                self.db.execute("INSERT INTO text(path, name, body) VALUES (?, ?, ?)", (path, Path(path).stem, body))
                self._embed(path, body)
            self.db.execute("UPDATE files SET state = ?, note = ? WHERE path = ?", (state, note, path))
            self.db.commit()
            done += 1
        done += self._backfill(deadline)
        return done

    def _embed(self, path: str, body: str) -> None:
        self.db.execute("DELETE FROM vectors WHERE path = ?", (path,))
        self._bump()
        if self.embedder is None:
            return
        pieces = embed.chunks(f"{Path(path).stem}\n{body}")
        if pieces:
            vectors = self.embedder.embed(pieces)
            self.db.executemany("INSERT INTO vectors(path, chunk, text, vec) VALUES (?, ?, ?, ?)",
                                [(path, i, t, embed.to_blob(v)) for i, (t, v) in enumerate(zip(pieces, vectors))])
        self._matrix = None

    def _backfill(self, deadline: float) -> int:
        """Documents read before embeddings were on (or under another model) get their vectors now."""
        if self.embedder is None:
            return 0
        done = 0
        while time.monotonic() < deadline:
            rows = self.db.execute("SELECT t.path, t.body FROM text t WHERE NOT EXISTS "
                                   "(SELECT 1 FROM vectors v WHERE v.path = t.path) LIMIT 20").fetchall()
            if not rows:
                break
            for path, body in rows:
                self._embed(path, body)
                done += 1
            self.db.commit()
        return done

    # finding

    def search(self, query: str, limit: int = 10) -> list[dict[str, str]]:
        if not re.search(r"\w", query):
            return []
        rows: list[tuple[str, str]] = []
        for wanted in ways(query):
            rows = self.db.execute(
                "SELECT path, snippet(text, 2, '**', '**', ' … ', 24) FROM text WHERE text MATCH ? "
                "ORDER BY bm25(text, 0, 5.0, 1.0) LIMIT ?", (wanted, limit)).fetchall()
            if rows:
                break
        snippets = dict(rows)
        meaning = self._meaning(query, limit) if self.embedder is not None else []
        for path, text in meaning:
            snippets.setdefault(path, text)
        order = embed.fuse([p for p, _ in rows], [p for p, _ in meaning])[:limit]
        return [{"path": f"{self.drive.name}/{p}", "kind": "drive", "snippet": snippets[p]} for p in order]

    def _meaning(self, query: str, limit: int) -> list[tuple[str, str]]:
        version = self._meta("vectors_version")
        if self._matrix is not None and self._matrix_key != version:
            self._matrix = None  # a session elsewhere added, changed or removed documents
        self._matrix_key = version
        if self._matrix is None:
            rows = self.db.execute("SELECT path, text, vec FROM vectors").fetchall()
            self._matrix = ([r[0] for r in rows], [r[1] for r in rows], embed.from_blobs([r[2] for r in rows]))
        paths, texts, matrix = self._matrix
        if not paths:
            return []
        scores = matrix @ self.embedder.embed([query])[0]
        best: dict[str, str] = {}
        for i in scores.argsort()[::-1]:
            if scores[i] < 0.3 or len(best) >= limit:
                break
            best.setdefault(paths[i], " ".join(texts[i].split())[:240])
        return list(best.items())

    def find(self, name: str, limit: int = 30) -> list[dict[str, object]]:
        """Files whose path contains every word of `name`, newest first. Capitals and accents don't matter."""
        words = re.findall(r"\w+", plain(name))
        if not words:
            return []
        rows = self.db.execute("SELECT path, size, mtime FROM files WHERE " + " AND ".join("instr(plain(path), ?)" for _ in words)
                               + " ORDER BY mtime DESC LIMIT ?", [*words, limit])
        return [{"path": f"{self.drive.name}/{p}", "size": s, "modified": time.strftime("%Y-%m-%d", time.localtime(m))}
                for p, s, m in rows]

    def stats(self) -> dict[str, int]:
        dirs, waiting = self.db.execute("SELECT count(*), sum(listed = 0) FROM dirs").fetchone()
        files = dict(self.db.execute("SELECT state, count(*) FROM files GROUP BY state").fetchall())
        if self.remote:
            dirs = waiting = 0  # listed in one go by rclone, not folder by folder
        return {"folders": dirs or 0, "folders_waiting": waiting or 0, "files": sum(files.values()),
                "documents_read": files.get("done", 0), "documents_waiting": files.get("", 0),
                "failed": files.get("fail", 0)}


def extract(path: Path, ext: str) -> str:
    if ext in PLAIN:
        return path.read_text(encoding="utf-8", errors="replace")[:MAX_CHARS]
    if ext in MARKUP:
        raw = path.read_text(encoding="utf-8", errors="replace")
        if ext == ".rtf":
            raw = re.sub(r"\\[a-z]+-?\d* ?|[{}]", " ", raw)
        return _strip_tags(raw)
    if ext == ".pdf":
        out = subprocess.run(["pdftotext", "-l", "60", "-q", str(path), "-"], capture_output=True, text=True,
                             timeout=90, check=False)
        if not out.stdout.strip():  # a scan, or a file it couldn't read, which it doesn't tell apart: this raises then
            with path.open("rb") as f:
                while f.read(1 << 20):
                    pass
        return out.stdout
    if ext == ".pages":  # Apple's own format: only the PDF preview some versions keep inside can be read
        with zipfile.ZipFile(path) as z:
            preview = next((n for n in z.namelist() if n.lower().endswith("preview.pdf")), None)
            if preview is None:
                return ""
            import tempfile

            with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
                tmp.write(z.read(preview))
                tmp.flush()
                return extract(Path(tmp.name), ".pdf")
    if ext in ZIPPED:
        with zipfile.ZipFile(path) as z:
            names = [ZIPPED[ext]] if ZIPPED[ext] else sorted(n for n in z.namelist()
                                                             if re.match(r"ppt/slides/slide\d+\.xml$", n))
            return "\n".join(_strip_tags(z.read(n).decode("utf-8", "replace")) for n in names if n in z.namelist())
    return ""


def away(folder: Path, wait: float = 10) -> str:
    """Why there is no drive to read at `folder`: it is "missing", "empty" (as a mount point is when nothing is mounted),
    or "silent" (it gives an error, or no answer within `wait` seconds). "" when it is there."""
    said = _ask(LOOK, folder, wait)
    return "" if said == "there" else said or "silent"


def without(folder: Path, why: str) -> str:
    """What `away` found, in words, with what to do about it."""
    folder = Path(folder).expanduser()
    return ({"missing": f"The drive's folder {folder} isn't there",
             "empty": f"The drive's folder {folder} is empty, as it is when the drive isn't mounted"}
            .get(why, f"The drive at {folder} doesn't answer")
            + f": mount the drive there, or change drive_dir in {config_dir() / 'config.toml'}")


def _ask(code: str, folder: Path, wait: float) -> str:
    """What a few lines of Python print about a folder, or "" when that takes longer than `wait` seconds."""
    asked = subprocess.Popen([sys.executable, "-I", "-S", "-X", "utf8", "-c", code, str(folder)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        return os.fsdecode(asked.communicate(timeout=wait)[0]).strip()
    except subprocess.TimeoutExpired:
        asked.kill()
        try:
            asked.wait(1)  # one stuck in the mount can't even be killed: leave it
        except subprocess.TimeoutExpired:
            pass
        return ""


def _lock(path: Path):
    """An open file holding an exclusive lock, or None when another process holds it."""
    fh = path.open("a+")
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def rclone_remote(folder: Path) -> str:
    """The rclone remote mounted at `folder` ("iclouddrive:"), or "" when it isn't an rclone mount."""
    try:
        table = Path("/proc/mounts").read_text(encoding="utf-8")
    except OSError:
        return ""
    mounts = {}
    for line in table.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "fuse.rclone":
            mounts[parts[1].replace("\\040", " ")] = parts[0] if ":" in parts[0] else parts[0] + ":"
    target = os.path.abspath(folder.expanduser())
    if mounts and target not in mounts:  # through a link, perhaps. Following one can hang, as the mount itself can
        target = _ask("import os, sys\nprint(os.path.realpath(sys.argv[1]))", Path(target), 10)
    return mounts.get(target, "")


def _strip_tags(xml: str) -> str:
    xml = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", xml)
    xml = re.sub(r"</(w:p|text:p|p|div|br|li|h\d|a:p)>", "\n", xml)
    text = unescape(re.sub(r"<[^>]+>", " ", xml))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def _priority(path: str) -> int:
    top = path.split("/", 1)[0]
    return PRIORITY.index(top) if top in PRIORITY else len(PRIORITY)


def _like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
