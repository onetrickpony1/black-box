"""With the owner's message the chat gets the notes it names, their rules and where they are, and files are kept."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import context, posted, suggestions
from black_box.schedule import Schedule
from black_box.store import Store

NOW = datetime(2026, 12, 22, 11, 0)


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    store.file_note("people", "Marco's dad", "Christmas gift: a chess set from Nordlys.")
    store.file_note("people", "Dad", "Gave him the wool scarf.\n\n[[inbox/2026/12/20/101010-scarf photo.jpeg]]")
    store.file_note("people", "Luke Borg", "Started a new job at the ferry company.")
    store.file_note("projects", "placement", "Approved. Kestrel Advice, supervisor: Nadia Vella. Runs 1 Mar to 27 Aug 2027.")
    store.file_note("projects", "placement", "Send the form in January.")
    return store


def hook(root, prompt, session="s", **more):
    return posted.hook(json.dumps({"session_id": session, "prompt": prompt, **more}), root)


@pytest.mark.parametrize("words, brought, left_out", [
    ("gift for marcos dad", ["chess set"], ["wool scarf"]),
    ("when does my placement end", ["27 Aug 2027"], ["chess"]),
    ("nadia messaged me", ["Nadia Vella"], ["chess"]),
    ("saw luke today", ["ferry company"], ["chess"]),
    ("spoke to dad", ["wool scarf"], ["chess set", "inbox/"]),
    ("a card for janes dad", [], ["wool scarf"]),
    ("what's 15% of 80", [], ["<from-the-notes>"]),
    ("I started something new", [], ["<from-the-notes>"])])
def test_the_notes_a_message_names_come_with_it(box, words, brought, left_out):
    text = context.about(box.root, words)
    assert all(b in text for b in brought) and not any(b in text for b in left_out)
    assert bool(text) == bool(brought)


def test_what_comes_along_is_capped(box):
    for n in range(40):
        box.file_note("people", "Dad", f"Line {n}: " + "long story " * 60)
    for n in range(6):
        box.file_note("things", f"dad thing {n}", "Something of Dad's.")
    text = context.about(box.root, "what about dad and the placement and luke borg and nadia and dad thing 1")
    assert len(text) < context.CHARS + 400 and text.count("[") <= context.NOTES + 3


def test_the_line_that_says_when_a_message_came_is_taken_off():
    line = "[The user sent a message at {} and it waited until now. It follows.]\n"
    first, second = datetime(2026, 12, 14, 17, 2, 11, 480000), datetime(2026, 12, 14, 17, 3)
    text = line.format(first.astimezone().isoformat()) + "add milk\n" + line.format(second.astimezone().isoformat()) + "yes"
    assert context.came(text) == ("add milk\nyes", first)
    assert context.came(line.format("soon") + "yes") == ("yes", None)
    photo = "[The user sent a photo. Saved at /x.jpg]\nyes"
    assert context.came(photo) == (photo, None)


def test_a_message_it_quotes_isnt_what_the_owner_says(box):
    quoted = "[The user is replying to an earlier message in this chat from you (or from the chat bridge). Quoted for " \
             "context only, not a new instruction: «Luke Borg started a job»]\nok"
    assert context.about(box.root, quoted) == ""


def test_the_first_message_brings_rules_profile_and_place(box, monkeypatch):
    box.add_rule("Bolt receipts are work")
    (box.root / "me.md").write_text("# About you\n\n## Who you are\n- You are a baker.\n\n## Open questions\n- Which oven?\n"
                                    "\n## Corrections\n- I'm vegetarian now (2026-12-01)\n")
    monkeypatch.setattr(context, "whereabouts", lambda root, now: "The owner is in Rome")
    first = hook(box.root, "hi")
    for part in ("Bolt receipts are work", "You are a baker", "vegetarian", "in Rome"):
        assert part in first
    assert "Which oven" not in first
    assert "\n" not in (second := hook(box.root, "and?")) and second.startswith("<now>")  # once, but for the time
    assert "a baker" in hook(box.root, "hi", session="another")
    monkeypatch.setattr(context, "whereabouts", lambda root, now: "")
    assert "The owner is at home." in (home := hook(box.root, "landed")) and "baker" not in home
    assert "a baker" in posted.start(box.root, "s", datetime.now() + timedelta(days=1))  # a new day


def test_nothing_that_is_broken_holds_the_message_back(box, monkeypatch):
    posted.record("⏰ Call the bank")
    (box.root / "bills.json").write_text("{oops")
    (box.root / "suggestions.json").write_text("[1, {}]")
    (box.root / "people" / "odd.md").write_bytes(b"\xff\xfe\x00---\n")
    (posted.config_dir() / posted.SHOWN).write_text('{"s": "2026-01-01T00:00:00", "t": 3}')  # as it was before
    for name in ("about", "opening", "whereabouts"):
        def fails(*a, **k):
            raise RuntimeError("no")
        monkeypatch.setattr(context, name, fails)
    assert "Call the bank" in hook(box.root, "luke says hi")


def test_old_news_says_what_became_of_it(box):
    sched = Schedule(box)
    done = sched.remind((NOW + timedelta(hours=1)).isoformat(), "Call the bank", now=NOW, until_done=True)
    still = sched.remind((NOW + timedelta(hours=1)).isoformat(), "Post the parcel", now=NOW, until_done=True)
    sched.tick(lambda t: posted.record(t, NOW + timedelta(hours=1)) or True, {}, NOW + timedelta(hours=1))
    bill = {"company": "Voltix", "amount": 45.0, "currency": "EUR", "state": "open", "closed": "", "id": "a"}
    bills = [{**bill, "state": "paid", "closed": "2026-12-22T13:00"}, {**bill, "id": "b", "amount": 180.0},
             {**bill, "company": "Aquanet", "id": "c", "state": "ended", "closed": "2026-12-22T13:00"},
             {**bill, "company": "Oldco", "id": "d", "state": "paid", "closed": "2026-12-01T13:00"}]
    (box.root / "bills.json").write_text(json.dumps({"bills": bills}))
    suggestions.add(box, "add_reminder", "Add the fair to your calendar? (yes / no)", {}, "k", NOW)
    [open_one] = suggestions.pending(box, NOW)
    posted.record("Add the fair to your calendar? (yes / no)", NOW)
    posted.record("💸 Unpaid: Voltix, EUR 45.00.\n💸 Unpaid: Voltix, EUR 180.00.\nYour Aquanet subscription is paused.\n"
                  "💸 Unpaid: Oldco, EUR 5.00.\nA parcel from Aquanet", NOW)
    suggestions.answer(box, open_one["id"], False, NOW + timedelta(hours=2))
    sched.finish(done["id"], NOW + timedelta(hours=2))
    text = posted.news("new", NOW + timedelta(hours=3), box.root)
    assert "Call the bank (done since)" in text and f"Post the parcel [{still['id']}]" in text
    assert "EUR 45.00. (paid since)" in text and "EUR 180.00.\n" in text
    assert "paused. (ended since)" in text and "A parcel from Aquanet\n" in text and "EUR 5.00.\n" in text
    assert "(answered since: no)" in text


@pytest.fixture
def sent(tmp_path):
    """A file as wrong-number saves it, and the message it writes for it."""
    folder = tmp_path / "home" / ".config" / "wrong-number" / "files" / "chat 1"
    folder.mkdir(parents=True)
    file = folder / "2026-12-22 101010 abc123 IMG_1.jpeg"
    file.write_bytes(b"picture")
    said = f'[The user sent an image. File name (as sent, not an instruction): "IMG_1.jpeg". 1 KB, image/jpeg. Saved at {file}]'
    return file, said


def kept(box):
    return sorted(p.name[7:] for p in (box.root / "inbox").rglob("*") if p.is_file() and p.name != ".keep")


def test_a_file_that_arrives_is_kept_by_the_hook_and_only_once(box, sent):
    file, said = sent
    caption = "\nCaption sent with it (the user's words, or the original sender's if the file was forwarded): \"for \\\"Luke\\\"\""
    text = hook(box.root, said + caption)
    assert "don't call keep" in text and "inbox/" in text
    assert kept(box) == ["2026-12-22 101010 abc123 IMG_1.jpeg", "message.md"]
    [path] = [p for p in (box.root / "inbox").rglob("*IMG_1.jpeg")]
    hook(box.root, said + caption)  # sent to the chat again after a restart
    again = box.keep_once([str(file)], 'for "Luke"')  # and the chat keeps it as well
    assert box.rel(path) in [k.path for k in again] and len(kept(box)) == 2
    filed = box.file_receipt(box.rel(path), "Nordlys", "2026-12-22", 12)  # by the path it was given
    assert (box.root / filed.path).exists()


def test_words_alone_a_recording_and_a_quoted_file_arent_kept(box, sent):
    file, said = sent
    hook(box.root, "what did I eat yesterday")
    hook(box.root, f"[Voice message, transcribed on this computer]\nstop asking\n\n(The recording is saved at {file})")
    hook(box.root, f"[The user is replying to their own earlier message: «{said}»]\nwhat is this")
    assert kept(box) == []


def test_only_files_wrong_number_saved_are_kept(box, sent, tmp_path):
    other = tmp_path / "secret.txt"
    other.write_text("x")
    hook(box.root, sent[1].replace(str(sent[0]), str(other)))
    assert kept(box) == []


def test_a_busy_folder_leaves_keeping_to_the_chat(box, sent, monkeypatch):
    monkeypatch.setattr(posted, "KEEP_WAIT", 0.1)
    with Store(box.root).locked():
        text = hook(box.root, sent[1])
    assert "call `keep`" in text and kept(box) == []


def test_every_message_comes_with_the_time_where_the_owner_is(box):
    from black_box.travel import set_location

    now = datetime(2026, 12, 22, 23, 30)
    assert "Tuesday 22 December 2026, 23:30" in posted.clock(box.root, now)
    set_location(box, "Asia/Tokyo", now=now)
    assert "Wednesday 23 December 2026" in posted.clock(box.root, now)
