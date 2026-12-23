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


@pytest.mark.parametrize("name", ["BlackBox", "My Notes/BlackBox", '50% "off" $HOME \\ box'])
def test_the_timers_pass_the_data_folder_as_one_word_whatever_is_in_its_path(tmp_path, monkeypatch, name):
    import re
    import shutil

    from black_box import jobs

    python = tmp_path / "my % python" / "python3"
    python.parent.mkdir()
    python.symlink_to(shutil.which("true"))
    real = subprocess.run
    monkeypatch.setattr(jobs.sys, "executable", str(python))
    monkeypatch.setattr(jobs.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0})())
    monkeypatch.setattr(jobs.sys, "platform", "linux")
    root = tmp_path / name
    jobs.install_timer(root)
    monkeypatch.undo()
    folder = tmp_path / "home/.config/systemd/user"

    def words(line):  # as systemd reads them: split at spaces outside quotes, then \\, %% and, but for the program, $$
        found = [re.sub(r"\\(.)", r"\1", quoted or bare) for quoted, bare in re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', line)]
        found = [w.replace("%%", "%") for w in found]
        return [found[0]] + [w.replace("$$", "$") for w in found[1:]]

    lines = {unit: re.search(r"(?m)^ExecStart=(.*)$", (folder / f"black-box-{unit}.service").read_text())[1]
             for unit in ("tick", "drive", "presence")}
    start = [str(python), "-m", "black_box"]
    assert words(lines["tick"]) == [*start, "--data", str(root), "tick"]
    assert words(lines["drive"]) == [*start, "--data", str(root), "drive", "--minutes", "10"]
    assert words(lines["presence"]) == [*start, "presence"]
    if shutil.which("systemd-analyze"):  # reads the file only, and says so when the program in it isn't there
        said = real(["systemd-analyze", "--user", "verify", "--man=no", str(folder / "black-box-tick.service")],
                    capture_output=True, text=True, check=False)
        assert "black-box-tick" not in said.stderr, said.stderr


def test_doctor_says_when_the_timer_runs_but_what_it_starts_fails(box, monkeypatch):
    from black_box import doctor
    from black_box.config import Config

    result = {"black-box-tick.service": "exit-code", "black-box-drive.service": "success"}

    def systemctl(args, **kw):
        out = "active" if "is-active" in args else result[args[3]] if "show" in args else ""
        return subprocess.CompletedProcess(args, 0, out + "\n", "")

    monkeypatch.setattr(doctor.subprocess, "run", systemctl)
    monkeypatch.setattr(doctor.sys, "platform", "linux")
    found = {line.split(" ")[0]: (ok, line) for ok, line in doctor.check(box.root, Config())}
    ok, line = found["black-box-tick.timer"]
    assert ok is False and "last run failed" in line and "black-box install-timer" in line
    assert found["black-box-drive.timer"][0] is True
    result["black-box-tick.service"] = "success"
    assert (True, "black-box-tick.timer is running (reminders, the brief and mail)") in doctor.check(box.root, Config())
