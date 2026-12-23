"""Pages visited that day in Firefox and Chrome. The history files are locked while a browser runs, so each is
copied first. Only page titles and addresses are read, and addresses go through the redactor."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from . import Event, day_bounds

NAME = "browser"
NOT_PAGES = ("about:", "chrome:", "chrome-extension:", "moz-extension:", "file:")  # the browser's own
CHROME_EPOCH = datetime(1601, 1, 1)


def collect(day: date, home: Path) -> list[Event]:
    start, end = day_bounds(day)
    events = []
    for db in (home / ".mozilla" / "firefox").glob("*/places.sqlite"):
        events += _read(db, "firefox", _firefox_sql, start, end)
    for profile in ("google-chrome", "chromium", "BraveSoftware/Brave-Browser"):
        for db in (home / ".config" / profile).glob("*/History"):
            events += _read(db, profile.split("/")[-1].lower(), _chrome_sql, start, end)
    return events


def _firefox_sql(start: datetime, end: datetime):
    return (("SELECT v.visit_date, p.url, p.title FROM moz_historyvisits v JOIN moz_places p ON p.id = v.place_id "
             "WHERE v.visit_date >= ? AND v.visit_date < ? ORDER BY v.visit_date"),
            (int(start.timestamp() * 1e6), int(end.timestamp() * 1e6)),
            lambda us: datetime.fromtimestamp(us / 1e6))


def _chrome_sql(start: datetime, end: datetime):
    # Chrome counts microseconds from 1601 in UTC. The offset is the one in force on that day (summer time).
    utc_offset = start.astimezone().utcoffset() or timedelta()
    lo = int((start - utc_offset - CHROME_EPOCH).total_seconds() * 1e6)
    hi = int((end - utc_offset - CHROME_EPOCH).total_seconds() * 1e6)
    return (("SELECT v.visit_time, u.url, u.title FROM visits v JOIN urls u ON u.id = v.url "
             "WHERE v.visit_time >= ? AND v.visit_time < ? ORDER BY v.visit_time"),
            (lo, hi),
            lambda us: CHROME_EPOCH + timedelta(microseconds=us) + utc_offset)


def _read(db: Path, browser: str, sql, start: datetime, end: datetime) -> list[Event]:
    query, args, to_time = sql(start, end)
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "h.sqlite"
        try:
            shutil.copy2(db, copy)
            for suffix in ("-wal",):
                if db.with_name(db.name + suffix).exists():
                    shutil.copy2(db.with_name(db.name + suffix), copy.with_name(copy.name + suffix))
            con = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
            rows = con.execute(query, args).fetchall()
            con.close()
        except (OSError, sqlite3.Error):
            return []
    events, last = [], None
    for stamp, url, title in rows:
        if not url or url.startswith(NOT_PAGES) or url == last:
            continue
        last = url
        events.append(Event(to_time(stamp), NAME, "visit", title or url, {"url": url, "browser": browser}))
    return events
