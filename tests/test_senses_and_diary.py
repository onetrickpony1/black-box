"""Senses read a home folder's history for one day, redact it, and the diarist makes a page from it."""

import json
import os
import sqlite3
import subprocess
from datetime import date, datetime

from black_box import diarist, senses
from black_box.diarist import ask_claude as real_ask_claude  # taken before conftest swaps it out
from black_box.store import Store

DAY = date(2026, 12, 8)


def fake_home(tmp_path):
    home = tmp_path / "home"
    # fish history: one command that day with a secret, one the day before
    fish = home / ".local/share/fish"
    fish.mkdir(parents=True)
    at = int(datetime(2026, 12, 8, 10, 15).timestamp())
    fish.joinpath("fish_history").write_text(
        f"- cmd: export API_TOKEN=abc123secret\n  when: {at}\n- cmd: ls\n  when: {at - 86400}\n")
    # a Claude session
    proj = home / ".claude/projects/-home-me-Apps-site"
    proj.mkdir(parents=True)
    lines = [{"type": "user", "timestamp": "2026-12-08T13:00:00Z", "cwd": "/home/me/Apps/site",
              "message": {"role": "user", "content": "Fix the contact form"}},
             {"type": "user", "timestamp": "2026-12-08T13:40:00Z", "cwd": "/home/me/Apps/site",
              "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
             {"type": "user", "timestamp": "2026-12-08T14:00:00Z", "cwd": "/tmp/scratch",
              "message": {"role": "user", "content": "ignored, but the session is the site one"}}]
    proj.joinpath("s.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    scratch = {"type": "user", "timestamp": "2026-12-08T15:00:00Z", "cwd": "/tmp/test-run",
               "message": {"role": "user", "content": "a scratch run"}}
    proj.joinpath("t.jsonl").write_text(json.dumps(scratch) + "\n")
    for name in ("s.jsonl", "t.jsonl"):
        os.utime(proj / name, (datetime(2026, 12, 8, 17).timestamp(),) * 2)
    # a git repo with one commit that day
    repo = home / "Apps/site"
    repo.mkdir(parents=True)
    env = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-08T11:00:00", "GIT_COMMITTER_DATE": "2026-12-08T11:00:00"}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=me", "-c", "user.email=me@x", "commit", "-q", "--allow-empty", "-m",
                    "Contact form sends once"], cwd=repo, check=True, env=env)
    # Firefox history
    ff = home / ".mozilla/firefox/abc.default"
    ff.mkdir(parents=True)
    con = sqlite3.connect(ff / "places.sqlite")
    con.executescript("CREATE TABLE moz_places(id INTEGER PRIMARY KEY, url TEXT, title TEXT);"
                      "CREATE TABLE moz_historyvisits(id INTEGER PRIMARY KEY, place_id INT, visit_date INT);")
    con.execute("INSERT INTO moz_places VALUES (1, 'https://example.com/reset?token=zzz', 'Reset password')")
    con.execute("INSERT INTO moz_historyvisits VALUES (1, 1, ?)", (int(datetime(2026, 12, 8, 20).timestamp() * 1e6),))
    con.commit()
    con.close()
    # a changed document
    doc = home / "Documents/essay.docx"
    doc.parent.mkdir(parents=True)
    doc.write_bytes(b"x")
    os.utime(doc, (datetime(2026, 12, 8, 16).timestamp(),) * 2)
    return home


def test_every_sense_reads_its_day_and_secrets_are_gone(tmp_path):
    found = senses.run_all(DAY, fake_home(tmp_path))
    assert [e.text for e in found["shell"]] == ["export API_TOKEN=[redacted]"]
    assert found["git"][0].text == "site: Contact form sends once"
    assert [e.text for e in found["claude"]] == ["Claude in /home/me/Apps/site: Fix the contact form"]
    assert found["claude"][0].data["prompts"] == 2  # the tool result isn't a prompt; the scratch session is skipped
    assert found["browser"][0].text == "Reset password" and "zzz" not in found["browser"][0].data["url"]
    assert found["files"][0].text == "~/Documents/essay.docx"
    assert "abc123secret" not in json.dumps([e.to_json() for v in found.values() for e in v])


def test_the_diary_page_has_the_activity_even_without_claude(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    page = diarist.write_day(store, DAY, use_claude=False, home=fake_home(tmp_path))
    text = page.read_text()
    assert page.relative_to(store.root).as_posix() == "journal/2026/12/2026-12-08.md"
    assert "# Tuesday 08 December 2026" in text and "Commits: site (1)" in text
    assert "couldn't be written" in text
    assert (store.root / "senses/shell/2026-12-08.jsonl").exists()
    log = subprocess.run(["git", "log", "--format=%s", "-1"], cwd=store.root, capture_output=True, text=True, check=True)
    assert log.stdout.strip() == "Journal for 2026-12-08"


def test_the_timeline_groups_and_times_things(tmp_path):
    found = senses.run_all(DAY, fake_home(tmp_path))
    text = diarist.compact(found, ["10:00 the spare key is in the box"], [], DAY)
    assert "Anything you did, at the computer or by message from your phone: first 10:00" in text
    assert "site: 1 commit," in text and "example.com: 1 page," in text
    assert "What you wrote to black-box" in text


def test_a_failed_claude_run_gives_an_empty_story(monkeypatch):
    class Done:
        stdout = "not json"
        stderr = "boom"

    monkeypatch.setattr(diarist.subprocess, "run", lambda *a, **k: Done())
    assert real_ask_claude("hi", "sonnet") == ""


def test_photos_give_their_time_and_place(tmp_path):
    from PIL import Image

    from black_box.config import config_dir
    from black_box.senses import photos

    base = tmp_path / "phone"
    folder = base / "2026/12/08"
    folder.mkdir(parents=True)
    img = Image.new("RGB", (8, 8))
    exif = img.getexif()
    exif.get_ifd(0x8769)[36867] = "2026:12:08 14:02:11"
    gps = exif.get_ifd(0x8825)
    gps.update({1: "N", 2: (35.0, 53.0, 10.0), 3: "E", 4: (14.0, 24.0, 12.0)})
    img.save(folder / "IMG_1.jpg", exif=exif)
    (folder / "IMG_2.mov").write_bytes(b"x")
    os.utime(folder / "IMG_2.mov", (datetime(2026, 12, 8, 16).timestamp(),) * 2)
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "config.toml").write_text(f'photos_dir = "{base}"\n')
    events = photos.collect(DAY, tmp_path)
    assert [(e.time.strftime("%H:%M"), e.kind) for e in events] == [("14:02", "photo"), ("16:00", "video")]
    assert events[0].data["lat"] == 35.88611 and events[0].data["lon"] == 14.40333


def test_a_pasted_key_in_a_session_doesnt_break_the_diary(tmp_path):
    home = fake_home(tmp_path)
    proj = home / ".claude/projects/-k"
    proj.mkdir(parents=True)
    line = {"type": "user", "timestamp": "2026-12-08T12:00:00Z", "cwd": "/home/me/x",
            "message": {"role": "user", "content": "here is my key"}}
    later = dict(line, timestamp="2026-12-08T12:05:00Z",
                 message={"role": "user", "content": "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaAAAA" + "x" * 300})
    proj.joinpath("k.jsonl").write_text(json.dumps(line) + "\n" + json.dumps(later) + "\n")
    os.utime(proj / "k.jsonl", (datetime(2026, 12, 8, 17).timestamp(),) * 2)
    found = senses.run_all(DAY, home)
    stored = json.dumps([e.to_json() for e in found["claude"]])
    assert "b3BlbnNzaAAAA" not in stored and len(found["claude"]) == 2


def test_git_authors_are_kept_and_an_empty_rerun_keeps_the_old_file(tmp_path):
    found = senses.run_all(DAY, fake_home(tmp_path))
    assert found["git"][0].data["author"] == "me"
    store = Store(tmp_path / "box")
    store.init()
    senses.save(store.root, DAY, found)
    senses.save(store.root, DAY, {"git": []})
    assert "Contact form" in (store.root / "senses/git/2026-12-08.jsonl").read_text()


def test_photos_skip_live_photo_videos_bad_gps_and_never_walk_the_library(tmp_path, monkeypatch):
    from PIL import Image

    from black_box.config import config_dir
    from black_box.senses import photos

    base = tmp_path / "phone"
    folder = base / "2026/12/08"
    folder.mkdir(parents=True)
    img = Image.new("RGB", (8, 8))
    exif = img.getexif()
    exif.get_ifd(0x8769)[36867] = "2026:12:08 10:00:00"
    exif.get_ifd(0x8825).update({1: "N", 2: (0.0, 0.0, 0.0), 3: "E", 4: (0.0, 0.0, 0.0)})
    img.save(folder / "IMG_9.jpg", exif=exif)
    (folder / "IMG_9.MOV").write_bytes(b"live")
    (folder / "IMG_9_HEVC.MOV").write_bytes(b"live")
    late = base / "2026/12/09"
    late.mkdir(parents=True)
    img2 = Image.new("RGB", (8, 8))
    exif2 = img2.getexif()
    exif2.get_ifd(0x8769)[36867] = "2026:12:08 23:50:00"
    img2.save(late / "IMG_10.jpg", exif=exif2)
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "config.toml").write_text(f'photos_dir = "{base}"\n')
    events = photos.collect(DAY, tmp_path)
    assert [(e.time.strftime("%H:%M"), e.data["file"]) for e in events] == [("10:00", "IMG_9.jpg"),
                                                                           ("23:50", "IMG_10.jpg")]
    assert "lat" not in events[0].data
    monkeypatch.setattr(photos, "_walk", lambda base: (_ for _ in ()).throw(AssertionError("walked")))
    assert photos.collect(date(2026, 11, 1), tmp_path) == []


def test_no_test_can_start_the_real_claude(tmp_path):
    import shutil

    from black_box import profile

    assert profile.ask_claude("hi", "sonnet") == "" and diarist.ask_claude("hi", "sonnet") == ""
    assert profile.ask_claude is not real_ask_claude
    claude = shutil.which("claude")
    assert claude and claude.startswith(str(tmp_path))  # the stand-in that only fails
    assert subprocess.run([claude], capture_output=True, check=False).returncode == 97


def test_only_prompts_you_typed_count_as_yours(tmp_path):
    from black_box.senses import claude

    proj = tmp_path / ".claude/projects/-home-me-site"
    proj.mkdir(parents=True)
    base = {"type": "user", "cwd": "/home/me/site", "userType": "external", "entrypoint": "cli",
            "isSidechain": False}
    lines = [
        {**base, "timestamp": "2026-12-08T09:00:00", "origin": {"kind": "human"}, "promptSource": "typed",
         "message": {"role": "user", "content": "Fix the form"}},
        {**base, "timestamp": "2026-12-08T09:01:00", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "ok"}]}},
        {**base, "timestamp": "2026-12-08T09:30:00",
         "message": {"role": "user", "content": "A prompt from an older version, with no origin"}},
        {"type": "assistant", "timestamp": "2026-12-08T23:18:00", "message": {"role": "assistant", "content": "done"}},
        {**base, "timestamp": "2026-12-08T22:00:00", "origin": {"kind": "task-notification"},
         "promptSource": "system", "message": {"role": "user", "content": "The agent finished its work"}},
        {**base, "timestamp": "2026-12-08T22:05:00", "isMeta": True, "origin": {"kind": "peer", "from": "a1"},
         "message": {"role": "user", "content": "A message from another agent"}},
        {**base, "timestamp": "2026-12-08T22:10:00", "isSidechain": True,
         "message": {"role": "user", "content": "Brief for a subagent"}},
    ]
    proj.joinpath("s.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    sdk = {**base, "entrypoint": "sdk-cli", "promptSource": "sdk", "timestamp": "2026-12-08T21:00:00",
           "message": {"role": "user", "content": "A script's prompt"}}
    proj.joinpath("t.jsonl").write_text(json.dumps(sdk) + "\n")
    found = claude.collect(DAY, tmp_path)
    assert len(found) == 1
    assert found[0].data["times"] == ["2026-12-08T09:00:00", "2026-12-08T09:30:00"]
    assert found[0].data["until"] == "2026-12-08T23:18"  # the session ran on, without you
    assert [f"{t:%H:%M}" for t in diarist.yours({"claude": found}, [], DAY)] == ["09:00", "09:30"]
