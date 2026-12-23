"""A backup is an encrypted bundle that restores the whole data folder, and old ones are pruned."""

import os
import shutil
import subprocess
import time
from datetime import datetime

import pytest

from black_box.backup import KEEP, backup, copy, last, passphrase_file, state
from black_box.config import Config
from black_box.schedule import Schedule
from black_box.store import Store


@pytest.fixture(autouse=True)
def gpg_home(short_folder, monkeypatch):
    """Where gpg's agent puts its socket."""
    monkeypatch.setenv("GNUPGHOME", str(short_folder))


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg isn't installed")
def test_a_backup_restores_and_only_the_newest_are_kept(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    store.remember("The spare key is in the blue box")
    (store.root / "notes/by-hand.md").write_text("written in an editor")
    assert "off" in backup(store, Config())
    dest = tmp_path / "backups"
    dest.mkdir()
    for minute in range(KEEP + 2):
        assert backup(store, Config(backup_dir=str(dest)), now=datetime(2026, 12, 13, 3, minute)).startswith("Backed")
    files = sorted(dest.iterdir())
    assert len(files) == KEEP and files[0].name == "black-box-20261213-030200.bundle.gpg"
    plain = tmp_path / "restore.bundle"
    subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file",
                    str(passphrase_file()), "--output", str(plain), "--decrypt", str(files[-1])], check=True)
    subprocess.run(["git", "clone", "-q", str(plain), str(tmp_path / "restored")], check=True)
    assert "blue box" in (tmp_path / "restored/facts.md").read_text()
    assert (tmp_path / "restored/notes/by-hand.md").read_text() == "written in an editor"
    if os.name != "nt":  # Windows has no such modes
        assert passphrase_file().stat().st_mode & 0o077 == 0


def test_a_missing_folder_is_reported(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    assert "isn't there" in backup(store, Config(backup_dir=str(tmp_path / "nope")))
    assert last() is None and "isn't there" in state()["failed"]


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg isn't installed")
def test_a_good_backup_is_noted_and_leaves_no_part_behind(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    backup(store, Config(backup_dir=str(tmp_path / "nope")))
    (tmp_path / "b").mkdir()
    (tmp_path / "b/black-box-20261212-030000.bundle.gpg.part").touch()  # one that was cut off
    now = datetime(2026, 12, 13, 3)
    assert backup(store, Config(backup_dir=str(tmp_path / "b"), backup_mbps=50), now=now).startswith("Backed up")
    assert last() == now and not state()["failed"]
    assert [p.name for p in (tmp_path / "b").iterdir()] == ["black-box-20261213-030000.bundle.gpg"]


def test_the_copy_keeps_to_its_speed(tmp_path):
    (tmp_path / "a").write_bytes(os.urandom(2_500_000))
    start = time.monotonic()
    copy(tmp_path / "a", tmp_path / "b", mbps=20)  # 20 megabits: a second
    assert 0.95 < time.monotonic() - start < 3 and (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()


def test_the_backup_runs_at_night_or_not_at_all(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    sched = Schedule(store)
    sched.mark_ran("backup", datetime(2026, 12, 12, 3))
    due = lambda *at: "backup" in str(sched.jobs_due(datetime(2026, 12, 13, *at)))
    assert not due(2, 59) and due(3, 0) and due(4, 50) and not due(9, 0)
