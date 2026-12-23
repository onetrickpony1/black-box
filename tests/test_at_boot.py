"""Starting at boot: install-timer turns on lingering and puts claude on the services' PATH, without ever overwriting a
file or stopping when it is refused, and doctor says when either is missing. Nothing here touches this computer."""

import subprocess

import pytest

from black_box import at_boot, jobs


class Computer:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.conf = self.home / ".config/environment.d/10-local-bin.conf"
        self.linger = tmp_path / "linger"
        self.linger.mkdir()
        self.ran, self.refuse = [], False

    def run(self, args, **kw):
        self.ran.append(args)
        if args[0] == "loginctl":
            if self.refuse:
                return subprocess.CompletedProcess(args, 1, "", "Access denied")
            (self.linger / at_boot.getpass.getuser()).touch()
        return subprocess.CompletedProcess(args, 0, "", "")


@pytest.fixture
def computer(tmp_path, monkeypatch):
    it = Computer(tmp_path)
    monkeypatch.setattr(at_boot, "LINGER", it.linger)
    monkeypatch.setattr(at_boot.shutil, "which", lambda name: str(it.home / ".local/bin/claude"))
    monkeypatch.setattr(jobs.subprocess, "run", it.run)
    monkeypatch.setattr(jobs.sys, "platform", "linux")
    return it


def test_a_new_install_sets_both_up_and_says_so(computer, tmp_path):
    assert [ok for ok, _ in at_boot.check()] == [False, False]
    said = jobs.install_timer(tmp_path / "box")
    assert "PATH=${HOME}/.local/bin:${PATH:-/usr/local/sbin:/usr/local/bin:/usr/bin}\n" in computer.conf.read_text()
    assert "10-local-bin.conf" in said and "loginctl enable-linger" in said
    assert [ok for ok, _ in at_boot.check()] == [True, True]
    assert ["systemctl", "--user", "daemon-reload"] in computer.ran
    computer.ran.clear()
    assert jobs.install_timer(tmp_path / "box").count("\n") == 0  # set up already: nothing more to say
    assert not any(a[0] == "loginctl" for a in computer.ran)


def test_a_refusal_doesnt_stop_the_install(computer, tmp_path):
    computer.refuse = True
    computer.conf.parent.parent.mkdir(parents=True)
    computer.conf.parent.write_text("a file where the folder should be")
    said = jobs.install_timer(tmp_path / "box")
    assert said.startswith("Installed and started") and "sudo loginctl enable-linger" in said
    assert "couldn't be written" in said


def test_a_computer_without_loginctl(computer, monkeypatch):
    def run(args, **kw):
        raise FileNotFoundError(args[0])

    monkeypatch.setattr(at_boot.subprocess, "run", run)
    assert "sudo loginctl enable-linger" in at_boot.add_linger()


def test_a_file_that_is_there_is_never_overwritten(computer):
    computer.conf.parent.mkdir(parents=True)
    computer.conf.write_text("EDITOR=vi\n")
    assert "left alone" in at_boot.add_path()
    assert computer.conf.read_text() == "EDITOR=vi\n"


@pytest.mark.parametrize("line, found", [
    ("PATH=${HOME}/.local/bin:${PATH:-/usr/bin}", True), ("PATH=$HOME/.local/bin:$PATH", True),
    ('PATH="$PATH:$HOME/.local/bin"', True), ("PATH=/opt/bin:$PATH", False), ("# PATH=$HOME/.local/bin", False),
    ("PATH=$HOME/.local/bin2:$PATH", False)])
def test_a_path_set_by_hand_in_any_file_counts(computer, line, found):
    computer.conf.parent.mkdir(parents=True)
    (computer.conf.parent / "50-mine.conf").write_text(line + "\n")
    assert at_boot.finds_claude() is found


def test_claude_elsewhere(computer, monkeypatch):
    monkeypatch.setattr(at_boot.shutil, "which", lambda name: "/usr/bin/claude")
    assert at_boot.finds_claude() and at_boot.add_path() == ""
    monkeypatch.setattr(at_boot.shutil, "which", lambda name: "/opt/claude/bin/claude")
    at_boot.add_path()
    assert "PATH=/opt/claude/bin:${PATH" in computer.conf.read_text()
