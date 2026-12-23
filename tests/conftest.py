import atexit
import os
import shutil
import stat
import tempfile

import pytest

# Under every test, for a moment when no fixture is in force (a test that calls monkeypatch.undo): never the real folders
_NOWHERE = tempfile.mkdtemp(prefix="black-box-tests-")
atexit.register(shutil.rmtree, _NOWHERE, ignore_errors=True)
os.environ.update(BLACK_BOX_HOME=os.path.join(_NOWHERE, "config"), BLACK_BOX_DATA=os.path.join(_NOWHERE, "data"))


def no_claude(prompt, model, timeout=0):
    """Stands in for a Claude run in every test: as if Claude couldn't be reached."""
    return ""


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    """Tests never read or write the real config folder or home folder, never load the search model and never
    start the real `claude` command."""
    monkeypatch.setenv("BLACK_BOX_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("BLACK_BOX_EMBED", "off")
    monkeypatch.setenv("BLACK_BOX_VIEW_HOST", "off")  # no live view on this computer's Tailscale address
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))  # senses must never read your real history in a test
    monkeypatch.setenv("USERPROFILE", str(home))  # Windows reads the home folder from here
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    # a `claude` that only fails comes first on the PATH, so even code that runs the command itself can't reach
    # the real one
    shims = tmp_path / "shims"
    shims.mkdir(exist_ok=True)
    fake = shims / "claude"
    fake.write_text("#!/bin/sh\necho 'the real claude must not run in tests' >&2\nexit 97\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    carrier = shims / "wrong-number"  # nor may the owner's real chat
    carrier.write_text("#!/bin/sh\necho 'the real wrong-number must not run in tests' >&2\nexit 97\n", encoding="utf-8")
    carrier.chmod(carrier.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(shims) + os.pathsep + os.environ.get("PATH", ""))
    from black_box import calendar, diarist, mail, offers, profile
    from black_box.senses import machine

    monkeypatch.setattr(machine, "timer_services", lambda: [])  # never this computer's real journal

    monkeypatch.setattr(calendar, "_ask_connector", lambda prompt, model, timeout=0: "[]")  # never a real Claude run
    monkeypatch.setattr(calendar, "_listing", lambda start, end, model, page=30: ([], []))
    monkeypatch.setattr(diarist, "ask_claude", no_claude)
    monkeypatch.setattr(profile, "ask_claude", no_claude)  # imported by name, so patched there as well

    # whether this computer could run an errand mustn't change what a test sees: test_offers.py turns it on
    monkeypatch.setattr(offers, "available", lambda: False)

    from black_box import ahead, checks, hints, phone, texts, trips

    monkeypatch.setattr(ahead, "launch", lambda root: None)

    monkeypatch.setattr(texts, "program", lambda: "")  # never the owner's real Signal
    monkeypatch.setattr(trips, "launch", lambda root: None)  # never a process of its own
    monkeypatch.setattr(checks, "launch", lambda folder: None)
    monkeypatch.setattr(phone, "post", lambda path, caption="": False)  # never a file into the real chat
    monkeypatch.setattr(hints, "wake", lambda text: False)  # nor a turn of it

    from black_box import papers

    monkeypatch.setattr(papers, "file_sender", lambda chat="": lambda path, caption: False)  # never a file in the real chat

    def no_mail_server(account):
        raise AssertionError("tests must never connect to a real mail server")

    monkeypatch.setattr(mail, "gmail", no_mail_server)

    from black_box import outbox

    monkeypatch.setattr(outbox, "gmail", no_mail_server)


class HealthySystem:
    """The caretaker's view of a computer where all is well. Tests never ask the real systemd, journal or disk."""

    def __init__(self):
        self.states = {}
        self.free = 500 * 10**9
        self.total = 1000 * 10**9
        self.journals = {}
        self.units = []
        self.pending = None

    def disk(self, path):
        return 1, self.free, self.total

    def unit_state(self, unit):
        return self.states.get(unit, "active")

    def timers(self):
        return list(self.units)

    def journal(self, unit, since):
        return self.journals.get(unit, "")

    def uptime(self):
        return 3 * 86400 + 3600

    def updates(self):
        return self.pending


@pytest.fixture(autouse=True)
def healthy_computer(monkeypatch):
    from black_box import caretaker

    fake = HealthySystem()
    monkeypatch.setattr(caretaker, "system", fake)
    return fake


@pytest.fixture(autouse=True)
def never_off(monkeypatch):
    """The computer's own clocks, the same everywhere: it has been on since the test began, however the test moves the time of day."""
    from black_box import silence

    monkeypatch.setattr(silence, "clocks", lambda: ("this start", 1.0, 1.0))


@pytest.fixture
def short_folder():
    """A folder with a short path: a socket's may have 104 characters on macOS, and tmp_path there is longer."""
    import shutil
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.mkdtemp(dir="/tmp" if os.path.isdir("/tmp") else None))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(autouse=True)
def jobs_known_for_ages(tmp_path, own_config):
    """tick.json as on a computer the tick has run on for a long time: every job known since 2000, so a test's
    first tick runs what is due then. (A job never seen before starts from its next time instead.)"""
    import json

    from black_box.schedule import JOBS

    seen = json.dumps({f"{name}.since": "2000-01-01T00:00" for name in JOBS})
    for path in (tmp_path / "tick.json", tmp_path / "config" / "tick.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(seen, encoding="utf-8")
