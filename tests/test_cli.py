"""The command line: a typo, a wrong date or a broken settings file gets a line that says what to do, never a traceback,
and doctor puts what is wrong first."""

import pytest

from black_box import cli, doctor
from black_box.config import Config, ConfigError, load_config, write_whole
from black_box.store import Store


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return store


def settings(tmp_path, text):
    path = tmp_path / "config" / "config.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_typo_gets_the_nearest_command(capsys):
    for args, near in ((["serch", "x"], "search"), (["mail", "chekc"], "check")):
        with pytest.raises(SystemExit) as stop:
            cli.main(args)
        said = capsys.readouterr().err
        assert stop.value.code == 2 and f"Did you mean {near}?" in said and len(said.splitlines()) == 2


def test_every_command_is_in_the_help(capsys):
    import argparse

    with pytest.raises(SystemExit):
        cli.main(["--help"])
    said = capsys.readouterr().out
    made = []
    real = argparse._SubParsersAction.add_parser
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(argparse._SubParsersAction, "add_parser",
                      lambda self, name, **kw: made.append(name) or real(self, name, **kw))
        assert cli.main([]) == 2
    assert len(made) > 20 and all(name in said for name in made)


def test_a_wrong_date_is_a_line_and_words_for_near_days_work(box, capsys):
    base = ["--data", str(box.root)]
    for command in ("day", "diary"):
        assert cli.main([*base, command, "2026-13-01"]) == 1
        assert capsys.readouterr().err == "Date must be YYYY-MM-DD, not '2026-13-01'\n"
    assert cli.main([*base, "day", "yesterday"]) == 0
    assert capsys.readouterr().out.startswith("No journal page for")


def test_a_day_is_printed_to_read(box, capsys):
    page = box.root / "journal/2026/12/2026-12-01.md"
    page.parent.mkdir(parents=True)
    page.write_text('---\ndate: "2026-12-01"\nsummary: true\n---\n# Tuesday 01 December 2026\n\n' + "You read. " * 600 + "End.\n")
    assert cli.main(["--data", str(box.root), "day", "2026-12-01"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# Tuesday 01 December 2026") and out.rstrip().endswith("End.")


def test_a_broken_settings_file_is_named_with_the_line(box, tmp_path, capsys):
    settings(tmp_path, 'diary_model = "sonnet"\nbackup_dir = oops\n')
    with pytest.raises(ConfigError, match="line 2"):
        load_config()
    assert cli.main(["search", "x"]) == 1
    said = capsys.readouterr().err
    assert "config.toml can't be read" in said and "Traceback" not in said
    text, fine = doctor.report(box.root)
    assert not fine and text.startswith("Needs fixing") and "config.toml can't be read" in text.splitlines()[1]


def test_doctor_says_what_a_broken_settings_file_stops_and_never_to_make_a_new_data_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BLACK_BOX_DATA", raising=False)
    path = settings(tmp_path, f'data_dir = "{tmp_path}/elsewhere\n')
    assert cli.main(["doctor"]) == 1
    said = capsys.readouterr().out
    assert "these stop: sorting mail, the calendar" in said and "Reminders and the brief still come" in said
    assert "black-box init" not in said and "posted --install" not in said and "Put those right first" in said
    # a folder that is given, or in the usual place, is looked at as always
    assert cli.main(["--data", str(tmp_path / "none"), "doctor"]) == 1
    assert "run black-box init" in capsys.readouterr().out
    Store(tmp_path / "home" / "BlackBox").init()
    cli.main(["doctor"])
    said = capsys.readouterr().out
    assert "✓ Data folder ~/BlackBox" in said and "✓ The chat has black-box's tools from the start" in said
    path.write_text("")
    (tmp_path / "home" / "BlackBox").rename(tmp_path / "elsewhere")
    cli.main(["doctor"])
    assert "No data folder at ~/BlackBox: run black-box init" in capsys.readouterr().out


def test_with_a_broken_settings_file_the_brief_still_comes(box, tmp_path):
    from datetime import datetime

    from black_box import jobs

    settings(tmp_path, 'drive_dir = "~/x\n')
    sent = []
    jobs.tick(box.root, now=datetime(2026, 12, 14, 9, 0), send=lambda t, **k: sent.append(t) or True)
    [text] = [t for t in sent if t.startswith("Good morning")]
    assert "I couldn't read your calendar" in text


def test_a_setting_of_the_wrong_kind_keeps_its_default_and_one_text_does_for_a_list(tmp_path):
    settings(tmp_path, 'backup_dir = 5\nbackup_mbps = 80\nmail_receipts = "no"\ncalendar_ics = "https://a.example/x.ics"\nmine = 1\n')
    cfg = load_config()
    assert cfg.backup_dir == "" and cfg.mail_receipts is True and cfg.backup_mbps == 80
    assert cfg.calendar_ics == ["https://a.example/x.ics"] and cfg.extra == {"mine": 1}
    assert cfg.wrong == ["backup_dir should be text in quotes", "mail_receipts should be true or false"]


def test_every_setting_in_the_docs_is_checked_so_doctor_can_name_a_wrong_one(tmp_path):
    import re
    from dataclasses import fields
    from pathlib import Path

    table = (Path(__file__).parents[1] / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    named = {name for row in re.findall(r"(?m)^\| (`.*?) \|", table) for name in re.findall(r"`(\w+)`", row)}
    assert "profile_model" in named and named <= {f.name for f in fields(Config)}


def test_a_model_of_the_wrong_kind_is_named_and_the_usual_one_used(box, tmp_path, monkeypatch):
    from black_box import profile

    asked = []
    monkeypatch.setattr(profile, "ask_claude", lambda prompt, model, timeout=0: asked.append(model) or "# About you\n")
    settings(tmp_path, 'diary_model = "haiku"\nprofile_model = 5\nerrand_model = 5\n')
    assert cli.main(["--data", str(box.root), "profile"]) == 0
    text, fine = doctor.report(box.root)
    assert not fine and "profile_model should be text in quotes" in text and "errand_model should be text in quotes" in text
    assert load_config().errand_model == "sonnet"
    settings(tmp_path, 'diary_model = "haiku"\nprofile_model = "opus"\nerrand_model = "opus"\n')
    assert cli.main(["--data", str(box.root), "profile"]) == 0
    assert asked == ["haiku", "opus"] and load_config().errand_model == "opus" and load_config().wrong == []


def test_doctor_keeps_what_is_wrong_apart_from_what_you_may_not_want(box):
    found = doctor.check(box.root, Config())
    state = {line.split(":")[0]: ok for ok, line in found}
    assert state["No mail accounts"] is None and state["Backups are off"] is None
    text, _ = doctor.report(box.root)
    assert text.index("Needs fixing") < text.index("Not set up") < text.index("Fine (")


def test_doctor_says_why_the_last_backup_failed(box, tmp_path):
    from black_box import backup

    backup._note(at="2026-12-20T03:00:00", failed="The backup folder /x isn't there.")
    ok, line = doctor._backups(Config(backup_dir="/x"))
    assert ok is False and "the last one on Sun 20 Dec 03:00" in line and "isn't there" in line


def test_a_drive_that_isnt_there_is_said(box, tmp_path, capsys):
    base = ["--data", str(box.root), "drive"]
    ok, line = doctor._drive(box.root, Config())
    assert ok is None and "iCloud isn't there" in line and "drive_dir" in line  # only the default: nobody asked for it
    drive = tmp_path / "clowd"
    settings(tmp_path, f'drive_dir = "{drive}"\n')
    assert doctor._drive(box.root, load_config())[0] is False  # before the first reading too
    assert cli.main(base) == 0  # the timer's job hasn't failed
    said = capsys.readouterr().out
    assert f"{drive} isn't there" in said and "drive_dir" in said and "config.toml" in said and "'error'" not in said
    ok, line = doctor._drive(box.root, load_config())
    assert ok is False and f"{drive} isn't there" in line and "drive_dir" in line

    drive.mkdir()
    ok, line = doctor._drive(box.root, load_config())
    assert ok is False and "is empty" in line
    (drive / "notes.txt").write_text("A map of the harbour gardens")
    assert cli.main([*base, "--minutes", "1"]) == 0
    assert "1 document read, 0 to go" in capsys.readouterr().out
    ok, line = doctor._drive(box.root, load_config())
    assert ok is True and line.startswith("Drive: 1 file, 1 document read")

    drive.rename(tmp_path / "elsewhere")
    ok, line = doctor._drive(box.root, load_config())
    assert ok is False and "isn't there" in line and "still found: 1 file, 1 document read" in line
    assert cli.main([*base, "--find", "notes"]) == 0 and "clowd/notes.txt" in capsys.readouterr().out


def test_the_usual_drive_is_missed_once_it_has_been_read(box, tmp_path):
    from black_box.drive import Drive

    drive = tmp_path / "home" / "iCloud"
    drive.mkdir()
    assert doctor._drive(box.root, Config())[0] is None  # an empty folder that nothing was ever in
    (drive / "notes.txt").write_text("A map of the harbour gardens")
    assert doctor._drive(box.root, Config()) == (None, "The drive hasn't been read yet: run black-box drive")
    Drive(box.root, drive, remote="").run(30)
    (drive / "notes.txt").unlink()
    ok, line = doctor._drive(box.root, Config())
    assert ok is False and "is empty" in line


def test_doctor_doesnt_wait_for_a_drive_that_hangs(box, monkeypatch):
    from black_box import drive

    monkeypatch.setattr(drive, "LOOK", "import time\ntime.sleep(60)")
    monkeypatch.setattr(drive.away, "__defaults__", (0.3,))
    ok, line = doctor._drive(box.root, Config(drive_dir="/x/share"))
    assert ok is False and "The drive at /x/share doesn't answer" in line


def test_a_write_that_fails_halfway_leaves_the_old_file(tmp_path, monkeypatch):
    import os

    path = tmp_path / "state.json"
    write_whole(path, "old")

    def full(fd):
        raise OSError("No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        write_whole(path, "new")
    assert path.read_text() == "old" and [p.name for p in tmp_path.iterdir() if "state" in p.name] == ["state.json"]
    assert path.stat().st_mode & 0o077 == 0 or os.name == "nt"


def test_an_empty_passphrase_file_stops_the_backup(box, tmp_path):
    from black_box import backup

    settings(tmp_path, "").with_name("backup-passphrase").write_text("")
    target = tmp_path / "backups"
    target.mkdir()
    said = backup.backup(box, Config(backup_dir=str(target)))
    assert "backup-passphrase is empty" in said and list(target.iterdir()) == []


def test_on_windows_it_refuses(box, monkeypatch, capsys):
    from types import SimpleNamespace

    monkeypatch.setattr(cli, "os", SimpleNamespace(name="nt"))
    assert cli.main(["--data", str(box.root), "forget", "10", "minutes"]) == 1
    assert "doesn't run on Windows yet" in capsys.readouterr().err
