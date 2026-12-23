"""State, persistence and concurrency: two writers at once, crashes half-way, stale locks."""

import os
import subprocess
import time

import pytest

from black_box.store import Store


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "BlackBox")
    store.init()
    return store


def log(store):
    out = subprocess.run(["git", "log", "--format=%s"], cwd=store.root, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


@pytest.mark.parametrize("left", ["index.lock", "HEAD.lock", "refs/heads/BRANCH.lock"])
def test_a_git_lock_left_by_a_power_cut_doesnt_stop_every_filing(box, left):
    branch = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=box.root, capture_output=True,
                            text=True, check=True).stdout.strip()
    stale = box.root / ".git" / left.replace("BRANCH", branch)
    stale.write_text("")
    old = time.time() - 3 * 3600
    os.utime(stale, (old, old))
    before = len(log(box))
    box.file_note("notes", "Spare key", "In the blue box.")
    assert len(log(box)) == before + 1 and not stale.exists()


def test_a_git_lock_held_just_now_is_left_alone(box):
    fresh = box.root / ".git" / "index.lock"
    fresh.write_text("")
    with pytest.raises(subprocess.CalledProcessError):
        box.file_note("notes", "Spare key", "In the blue box.")
    assert fresh.exists()


def test_a_tick_started_by_hand_while_the_timer_runs_one_sends_nothing_twice(box):
    import fcntl
    from datetime import datetime

    from black_box import jobs
    from black_box.config import config_dir
    from black_box.schedule import Schedule

    Schedule(box).remind("2026-12-14T08:00", "Bins out", now=datetime(2026, 12, 13, 9, 0))
    config_dir().mkdir(parents=True, exist_ok=True)
    with open(config_dir() / "tick.lock", "a+") as running:  # the timer's tick, still sending
        fcntl.flock(running, fcntl.LOCK_EX)
        sent = []
        assert jobs.tick(box.root, now=datetime(2026, 12, 14, 8, 0), send=lambda t, **k: sent.append(t) or True) == []
        assert sent == []
    sent = []
    jobs.tick(box.root, now=datetime(2026, 12, 14, 8, 0), send=lambda t, **k: sent.append(t) or True)
    assert any("Bins out" in t for t in sent)


def test_a_tick_that_hangs_is_stopped_so_the_next_minute_runs(tmp_path, monkeypatch):
    from black_box import jobs

    monkeypatch.setattr(jobs.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0})())
    monkeypatch.setattr(jobs.sys, "platform", "linux")
    jobs.install_timer(tmp_path / "box")
    unit = (tmp_path / "home/.config/systemd/user/black-box-tick.service").read_text()
    assert "TimeoutStartSec=1h" in unit  # a oneshot waits forever otherwise, and the timer never fires again
