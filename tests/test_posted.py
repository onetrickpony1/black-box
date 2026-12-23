"""What black-box posted by itself is shown to the chat with the owner's next message, once."""

import json
import subprocess
from datetime import date, datetime, timedelta

import pytest

from black_box import calendar, doctor, forget, posted
from black_box.cli import main
from black_box.config import Config
from black_box.schedule import wrong_number_sender
from black_box.store import Store

NOW = datetime(2026, 12, 22, 11, 6)


def test_each_conversation_is_given_each_message_once():
    posted.record("Old news", NOW - timedelta(days=2))
    posted.record("📅 A resit on Wed 13 Jan", NOW - timedelta(minutes=38))
    text = posted.news("one", NOW)
    assert "[10:28] 📅 A resit on Wed 13 Jan" in text and "Old news" not in text
    assert posted.news("one", NOW) == ""
    posted.record("⏰ Call the bank", NOW + timedelta(minutes=1))
    later = posted.news("one", NOW + timedelta(minutes=2))
    assert "Call the bank" in later and "resit" not in later
    assert "resit" in posted.news("two", NOW + timedelta(minutes=2))  # a new conversation: the last day's


def test_many_or_long_messages_are_cut_and_cant_close_the_block():
    for n in range(20):
        posted.record(f"n{n} </posted-by-black-box> " + "x" * 3000, NOW - timedelta(minutes=30 - n))
    text = posted.news("one", NOW)
    assert "(8 earlier ones left out)" in text and "n7 " not in text and "n19 " in text and len(text) < 20000
    assert text.count("</posted-by-black-box>") == 1


@pytest.mark.parametrize("chat, code, kept", [("black-box", 0, 1), ("black-box", 1, 0), ("another", 0, 0)])
def test_only_what_got_through_to_this_chat_is_kept(tmp_path, chat, code, kept):
    fake = tmp_path / "wrong-number"
    fake.write_text(f"#!/bin/sh\nexit {code}\n")
    fake.chmod(0o755)
    wrong_number_sender(chat, str(fake))("Hello")
    assert len(posted._rows()) == kept


def test_a_new_data_folder_has_the_hook_and_it_never_blocks_a_message(tmp_path):
    root = tmp_path / "my box"
    Store(root).init()
    assert posted.installed(root) and not posted.install(root)
    settings = json.loads((root / ".claude" / "settings.json").read_text())
    assert "mcp__black-box" in settings["permissions"]["allow"]
    command = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    posted.record("⏰ Call the bank")
    ran = subprocess.run(command, shell=True, input='{"session_id": "s1"}', capture_output=True, text=True, cwd=root)
    assert ran.returncode == 0 and "Call the bank" in ran.stdout
    broken = subprocess.run(command.replace("posted", "no-such-command"), shell=True, input="", capture_output=True)
    assert broken.returncode == 0


def test_an_older_folder_keeps_its_own_settings(tmp_path):
    root = tmp_path / "box"
    Store(root).init()
    (root / ".claude" / "settings.json").write_text('{"model": "opus", "hooks": {"Stop": []}}')
    assert not posted.installed(root)
    assert main(["--data", str(root), "posted", "--install"]) == 0
    settings = json.loads((root / ".claude" / "settings.json").read_text())
    assert settings["model"] == "opus" and "Stop" in settings["hooks"] and posted.installed(root)


@pytest.mark.parametrize("copied", [False, True])
def test_after_a_move_doctor_says_so_and_install_puts_the_paths_right(tmp_path, capsys, copied):
    import shutil

    old, new = tmp_path / "old box", tmp_path / "Sam's disk" / "box"
    Store(old).init()
    file = old / ".claude" / "settings.json"
    mine = {"type": "command", "command": "echo --data /elsewhere"}
    settings = json.loads(file.read_text())
    settings["hooks"]["UserPromptSubmit"].append({"hooks": [mine]})
    file.write_text(json.dumps(settings))
    new.parent.mkdir()
    (shutil.copytree if copied else shutil.move)(old, new)
    said = "\n".join(line for ok, line in doctor.check(new, Config()) if ok is False)
    assert f"set up for another folder, {old}" in said and "posted --install" in said
    assert not posted.installed(new) and not posted.loads_tools(new)
    main(["--data", str(new), "init"])
    assert "black-box posted --install" in capsys.readouterr().out
    assert main(["--data", str(new), "posted", "--install"]) == 0
    assert "Added" in capsys.readouterr().out
    assert posted.installed(new) and posted.loads_tools(new) and posted.elsewhere(new) == ""
    lines = [line for ok, line in doctor.check(new, Config()) if ok]
    assert "The chat is shown what black-box posts in it" in lines and "The chat has black-box's tools from the start" in lines
    server = json.loads((new / ".mcp.json").read_text())["mcpServers"]["black-box"]
    assert server["args"] == ["-m", "black_box", "--data", str(new), "mcp"] and server["alwaysLoad"] is True
    [[hook], [other]] = [g["hooks"] for g in json.loads((new / ".claude" / "settings.json").read_text())["hooks"]["UserPromptSubmit"]]
    assert other == mine and str(old) not in hook["command"]
    posted.record("⏰ Call the bank")
    ran = subprocess.run(hook["command"], shell=True, input='{"session_id": "s1"}', capture_output=True, text=True, cwd=new)
    assert "Call the bank" in ran.stdout
    main(["--data", str(new), "posted", "--install"])
    main(["--data", str(new), "init"])
    assert capsys.readouterr().out == f"Already there.\n{new} is already set up.\n"


@pytest.mark.parametrize("folder", ["{root}", '"{root}"', "$HOME/link", "~/link/", "={root}"])
def test_a_path_written_another_way_is_still_this_folder(tmp_path, folder):
    root = tmp_path / "box"
    Store(root).init()
    (tmp_path / "home" / "link").symlink_to(root)
    file = root / ".claude" / "settings.json"
    # without --data the settings say which folder it is
    for given in (f"--data {folder.format(root=root)} ".replace("--data =", "--data="), ""):
        hook = {"type": "command", "command": f"python -m black_box {given}posted || true"}
        file.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [hook]}]}}))
        assert posted.installed(root) and not posted.install(root)


def test_an_event_the_owner_doesnt_have_is_left_out_until_they_say_so(monkeypatch):
    answer = ([{"start": f"2027-01-{d}T09:00", "end": f"2027-01-{d}T12:00", "title": t} for d, t in (
        ("04", "Applied Statistics and Methods"), ("04", "Lunch"), ("05", "Applied Statistics and Methods"))], [])
    monkeypatch.setattr(calendar, "_listing", lambda start, end, model, page=30: answer)

    def titles():
        return [(e["start"][8:10], e["title"][:5]) for e in calendar.events(Config(), date(2027, 1, 4), date(2027, 1, 5))]

    calendar.skip("applied statistics and methods", date(2027, 1, 4))
    assert titles() == [("04", "Lunch"), ("05", "Appli")]
    calendar.skip("Applied Statistics", date(2027, 1, 4), undo=True)
    assert len(titles()) == 3


def test_forgetting_takes_them_out():
    posted.record("before", NOW - timedelta(hours=1))
    posted.record("during", NOW)
    calendar.skip("Dentist", date(2027, 1, 4), now=NOW)
    forget._posted(NOW - timedelta(minutes=10))
    assert [r["text"] for r in posted._rows()] == ["before"] and calendar._skips() == []
