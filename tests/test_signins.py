"""The owner's sign-ins come along to the errand browser: only read, only what's newer, never email or money."""

import os
import sqlite3
from contextlib import closing

import pytest

from black_box.errand_runner import signins
from black_box.errand_runner.signins import bring, kept_out, real_profile

TABLE = """CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, originAttributes TEXT NOT NULL DEFAULT '', name TEXT,
    value TEXT, host TEXT, path TEXT, updateTime INTEGER,
    CONSTRAINT moz_uniqueid UNIQUE (name, host, path, originAttributes))"""


def profile(folder, *cookies, version=17):
    """cookies: (host, value, when changed[, originAttributes])"""
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "cookies.sqlite")) as db:
        db.execute(TABLE)
        db.execute(f"PRAGMA user_version = {version}")
        db.executemany("INSERT INTO moz_cookies (host, value, updateTime, originAttributes, name, path) "
                       "VALUES (?, ?, ?, ?, 'sid', '/')", [(*c, "")[:4] for c in cookies])
        db.commit()
    return folder


def held(folder):
    with closing(sqlite3.connect(folder / "cookies.sqlite")) as db:
        return dict(db.execute("SELECT host, value FROM moz_cookies"))


def stored(folder, site, text, when, size=0):
    ls = folder / "storage/default" / site / "ls"
    ls.mkdir(parents=True)
    (ls.parent / ".metadata-v2").write_text("m")
    (ls / "data.sqlite").write_text(text + "x" * size)
    os.utime(ls / "data.sqlite", (when, when))


def test_an_empty_errand_browser_gets_them_all_but_email_and_money(tmp_path):
    mine = profile(tmp_path / "mine", (".booking.com", "b", 1), ("shop.test", "s", 1), (".google.com", "g", 1),
                   ("www.bov.com", "m", 1), ("my.somebank.test", "m", 1), ("shop.test", "c", 1, "^userContextId=2"))
    dest = tmp_path / "errand"
    dest.mkdir()
    before = (mine / "cookies.sqlite").read_bytes()
    assert bring(dest, mine) == 2
    assert held(dest) == {".booking.com": "b", "shop.test": "s"}
    raw = (dest / "cookies.sqlite").read_bytes()
    assert b"google" not in raw and b"bov.com" not in raw  # not even in the file's free space
    assert (dest / "cookies.sqlite").stat().st_mode & 0o077 == 0 and not list(dest.glob("signins-*"))
    assert (mine / "cookies.sqlite").read_bytes() == before


def test_newer_ones_win_and_the_errand_browsers_own_stay(tmp_path):
    mine = profile(tmp_path / "mine", ("a.test", "mine", 5), ("b.test", "mine", 5), ("c.test", "mine", 5))
    dest = profile(tmp_path / "errand", ("a.test", "old", 1), ("b.test", "newer", 9), ("d.test", "own", 1))
    bring(dest, mine)
    assert held(dest) == {"a.test": "mine", "b.test": "newer", "c.test": "mine", "d.test": "own"}


def test_it_works_while_firefox_has_the_profile_open(tmp_path):
    mine = profile(tmp_path / "mine")
    db = sqlite3.connect(mine / "cookies.sqlite")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA locking_mode=EXCLUSIVE")
    db.execute("INSERT INTO moz_cookies (host, name, value, path, updateTime) VALUES ('a.test', 'sid', 'x', '/', 1)")
    db.commit()  # only in the log so far
    dest = tmp_path / "errand"
    dest.mkdir()
    bring(dest, mine)
    db.close()
    assert held(dest) == {"a.test": "x"}


def test_another_versions_cookies_are_left_alone(tmp_path):
    dest = profile(tmp_path / "errand", ("a.test", "own", 1), version=18)
    assert bring(dest, profile(tmp_path / "mine", ("a.test", "mine", 5))) == 0
    assert held(dest) == {"a.test": "own"}


def test_a_sites_own_storage_comes_too(tmp_path):
    mine, dest = profile(tmp_path / "mine"), profile(tmp_path / "errand")
    stored(mine, "https+++shop.test", "new", 100)
    stored(mine, "https+++old.test", "stale", 50)
    stored(mine, "https+++mail.google.com", "no", 100)
    stored(mine, "https+++shop.test^userContextId=2", "no", 100)
    stored(mine, "https+++big.test", "no", 100, size=signins.STORE_MAX)
    stored(dest, "https+++old.test", "fresh", 100)
    bring(dest, mine)
    got = {p.parent.parent.name: p.read_text() for p in dest.glob("storage/default/*/ls/data.sqlite")}
    assert got == {"https+++shop.test": "new", "https+++old.test": "fresh"}
    assert (dest / "storage/default/https+++shop.test/.metadata-v2").exists()


@pytest.mark.parametrize("host, out", [
    (".google.com", True), ("accounts.google.com", True), ("notgoogle.com", False), ("mail.proton.me", True),
    ("www.booking.com", False), ("ebanking.example.test", True), ("mygov.gov.mt", True)])
def test_what_stays_behind(host, out):
    assert kept_out(host) is out


def test_the_owners_own_lists():
    assert not kept_out("accounts.google.com", allow=["google.com"])
    assert kept_out("www.booking.com", block=["booking.com"])
    assert kept_out("google.com", allow=["google.com"], block=["google.com"])


def test_the_owners_profile_is_found(tmp_path):
    base = tmp_path / ".config/mozilla/firefox"
    assert real_profile(tmp_path) is None
    for name in ("x.default", "y.default-release"):
        profile(base / name)
    (base / "profiles.ini").write_text("[Profile0]\nPath=x.default\nIsRelative=1\nDefault=1\n"
                                       "[Profile1]\nPath=y.default-release\nIsRelative=1\n")
    assert real_profile(tmp_path) == base / "x.default"
    with (base / "profiles.ini").open("a") as f:
        f.write("[InstallABC]\nDefault=y.default-release\nLocked=1\n")
    assert real_profile(tmp_path) == base / "y.default-release"


def test_it_is_off_until_turned_on_and_never_stops_an_errand(tmp_path, monkeypatch):
    mine, dest = profile(tmp_path / "mine", ("a.test", "x", 1)), tmp_path / "errand"
    dest.mkdir()
    monkeypatch.setattr(signins, "real_profile", lambda: mine)
    config = tmp_path / "config/config.toml"
    config.parent.mkdir(exist_ok=True)
    assert signins.for_errand(dest) == 0  # off until it is turned on
    config.write_text("errand_signins = false\n")
    assert signins.for_errand(dest) == 0 and not (dest / "cookies.sqlite").exists()
    config.write_text('errand_signins = true\nerrand_block_sites = ["b.test"]\n')
    assert signins.for_errand(dest) == 1
    (mine / "cookies.sqlite").write_text("not a database at all, " * 100)
    assert signins.for_errand(dest) == 0
