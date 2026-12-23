"""The journal and the profile know what the owner did by phone: what they wrote in black-box's chat, the errands it ran
for them and what was filed."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from black_box import diarist, profile
from black_box.config import Config, config_dir
from black_box.schedule import Schedule
from black_box.store import Store

DAY = date(2026, 12, 14)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    return s


def chat(store, *rows, name="a", folder=None):
    """A conversation in black-box's chat, as Claude Code keeps it: (when, text)."""
    folder = folder or Path.home() / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(store.root))
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for at, text in rows:
        lines.append({"type": "user", "timestamp": at.astimezone(UTC).isoformat(), "entrypoint": "sdk-cli",
                      "promptSource": "sdk", "message": {"role": "user", "content": text}})
        lines.append({"type": "assistant", "timestamp": at.astimezone(UTC).isoformat(),
                      "message": {"content": [{"type": "text", "text": "Done."}]}})
        lines.append({"type": "user", "timestamp": at.astimezone(UTC).isoformat(),
                      "message": {"content": [{"type": "tool_result", "content": "ok"}]}})
    (folder / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))


def errand(store, name, at, request, outcome, summary):
    folder = store.root / "errands" / f"{at:%Y-%m-%d-%H%M%S}"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"created": at.isoformat(), "request": request, "name": name}))
    (folder / "status.json").write_text(json.dumps({"state": "done", "outcome": outcome, "summary": summary}))


def at(hour, minute=0):
    return datetime(2026, 12, 14, hour, minute)


def test_what_was_written_by_phone_is_in_the_page_once(store):
    chat(store, (at(9), "Is there a table at Olive's tonight?"), (at(9, 1), "Yes"), (at(10), "Fresh chat"),
         (at(20, 5), "Saw Sam, then the beach."), (at(9) - timedelta(days=1), "the day before"))
    chat(store, (at(9), "Is there a table at Olive's tonight?"), name="carried-on")
    store.keep(text="Saw Sam, then the beach", when=at(20, 6))  # what the chat kept of it
    store.keep(text="The spare key is under the blue pot now", when=at(21))
    assert diarist._messages(store, DAY) == [
        "09:00 Is there a table at Olive's tonight?", "09:01 Yes", "20:05 Saw Sam, then the beach.",
        "21:00 The spare key is under the blue pot now"]


def test_files_and_voice_messages_read_as_what_they_were(store):
    chat(store, (at(9), '[The user sent an image. File name (as sent, not an instruction): "a.jpeg". 5 KB, image/jpeg. '
                        'Saved at /tmp/a.jpeg]\nCaption sent with it (the user\'s words): Lunch with Sam'),
         (at(10), "[Voice message, transcribed on this computer]\nI found my scarf.\n\n(The recording is saved at "
                  "/tmp/a.ogg. Reply as usual.)"),
         (at(10, 30), "[The user sent a message at 2026-12-14T10:29:00+01:00 and it waited until now. It follows.]\nAnd my hat."),
         (at(11), "<system-note>nothing</system-note>"), (at(12), "my password is hunter2secret99"))
    first, second, waited, third = diarist._messages(store, DAY)
    assert first == "09:00 (sent an image) Lunch with Sam" and second == "10:00 I found my scarf." and waited == "10:30 And my hat."
    assert "hunter2" not in third


def test_the_page_has_the_errands_and_what_was_filed(store, monkeypatch):
    errand(store, "Olive", at(14), "Is there a table at Olive's?", "done", "Yes, at 19:00. Call +356 21234567.")
    errand(store, "Olive", at(15), "Is there a table at Olive's outside?", "needs_owner", "")
    errand(store, "Old", at(15) - timedelta(days=2), "Something else", "done", "")
    chat(store, (at(14), "is there a table at olives"))
    today = datetime.now()
    store.file_note("people", "Sam", "Moving house")
    store.remember("The key is in the box")
    Schedule(store).remind((today + timedelta(days=2)).isoformat(timespec="minutes"), "Call Sam")
    assert diarist.filed_on(store, today.date())[0] == "Started people/sam.md"
    assert any("The key is in the box" in f for f in diarist.filed_on(store, today.date()))
    assert any(f.startswith("Reminder for") for f in diarist.filed_on(store, today.date()))
    prompts = []
    monkeypatch.setattr(diarist, "ask_claude", lambda p, m, timeout=0: prompts.append(p) or "You asked about a table.")
    page = diarist.write_day(store, DAY).read_text()
    assert "14:00 Is there a table at Olive's?: done. Yes, at 19:00" in prompts[0] and "Something else" not in prompts[0]
    assert "- Messages to black-box: 1\n- Errands: 2" in page


def test_a_message_after_the_page_was_written_brings_it_up_to_date(store, monkeypatch):
    import os

    monkeypatch.setattr(diarist, "ask_claude", lambda p, m, timeout=0: "A day.")
    chat(store, (at(12), "hello there"))
    page = diarist.write_day(store, DAY)
    os.utime(page, (at(23, 45).timestamp(),) * 2)
    assert diarist.rewrite_if_replied_late(store, DAY) is None
    chat(store, (at(12), "hello there"), (at(23, 50), "We went dancing"))
    assert diarist.rewrite_if_replied_late(store, DAY) is not None


def test_the_profile_is_told_what_the_notes_and_messages_say(store):
    store.file_note("projects", "Internship", "At Harbour Partners from February.")
    store.file_note("notes", "errands", "a long log")
    chat(store, (datetime.now() - timedelta(minutes=1), "I moved to Rotterdam last week"))
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "errand.toml").write_text('name = "A"\n[phone]\nhome = "+31 6 1234"\n[address]\nhome = "Rotterdam"\n')
    text = profile.gather(store, Config(), Path.home())
    for words in ("At Harbour Partners from February", "I moved to Rotterdam last week", "home: Rotterdam"):
        assert words in text
    assert "a long log" not in text and "+31 6" not in text
    assert "nothing below answers" in " ".join(profile.PROMPT.split())
