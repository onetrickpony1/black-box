"""Mail that came while Claude was unavailable: sorted later, then told as mail that has just come, once. And the word
that Claude is unavailable."""

import json
import subprocess
from datetime import datetime, timedelta

import pytest
from test_caretaker import Phone, look
from test_mail import NOW, OWNER, World, interview_is_important, message

from black_box import caretaker, claude_up, diarist, errands, mail
from black_box.schedule import Schedule

JANE = message("Jane Doe <jane@example.com>", "Interview on Monday", "Can you do 10:00?")
real_ask = diarist.ask_claude  # before conftest puts its own in its place


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.poll(now=NOW - timedelta(minutes=5))
    return world


def silent(prompt, ids):
    return ""


def after(world, minutes, **kw):
    return world.poll(now=NOW + timedelta(minutes=minutes), **kw)


def record(world, day=NOW):
    [r] = mail.read_day(world.store.root, day.date())
    return r


def test_mail_is_tried_again_with_longer_and_longer_waits_and_then_alerts(world):
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 0)
    assert record(world)["unsorted"] is True and len(world.prompts) == 1 and world.sent == []
    after(world, 5)
    assert len(world.prompts) == 1  # not at every poll
    after(world, 10)
    assert len(world.prompts) == 2
    after(world, 25)
    assert len(world.prompts) == 2
    world.answer = interview_is_important
    after(world, 60 + 30)
    assert world.sent == ["📧 Jane Doe asks you to confirm the interview time (by Tue 22 Dec, came Sun 10:00)."]
    assert record(world)["unsorted"] is False and "backfill" not in record(world)
    after(world, 200)
    assert len(world.sent) == 1 and len(world.prompts) == 3
    assert mail.read_state()["sorting"] == {}


def test_waiting_mail_is_sorted_as_soon_as_claude_is_back(world):
    world.answer = silent
    claude_up.failed("You've hit your limit · resets 3pm", now=NOW)
    world.boxes[OWNER].add(JANE)
    after(world, 0)
    for minutes in (10, 30, 70, 130, 190, 250):  # never more than an hour while it lasts
        before = len(world.prompts)
        after(world, minutes)
        assert len(world.prompts) == before + 1
    claude_up.worked()
    world.answer = interview_is_important
    after(world, 255)
    assert len(world.sent) == 1


def test_only_an_important_one_is_told_again_after_a_digest_listed_it(world):
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    world.boxes[OWNER].add(message("Bob <bob@example.com>", "Photos"))
    after(world, 0)
    text, ids = mail.digest(world.store, NOW + timedelta(minutes=5))
    assert "Jane Doe: Interview on Monday." in text and "Bob: Photos." in text
    mail.mark_reported(ids, NOW)
    world.answer = interview_is_important
    after(world, 30)
    assert len(world.sent) == 1 and "Jane" in world.sent[0]
    assert mail.digest(world.store, NOW + timedelta(minutes=40)) == ("", [])


def test_important_mail_too_old_to_be_news_waits_for_the_digest(world):
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 0)
    mail.mark_reported([record(world)["id"]], NOW)
    world.answer = interview_is_important
    later = NOW + timedelta(days=4)
    world.poll(now=later)
    assert world.sent == []
    assert mail.digest(world.store, later)[0].startswith("- ❗ Jane Doe asks you")


def test_mail_sorted_in_the_night_isnt_told_before_morning(world):
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 0)
    world.answer = interview_is_important
    world.poll(now=NOW.replace(hour=23, minute=30))
    assert world.sent == [] and record(world)["important"] is True
    world.poll(now=NOW.replace(hour=9) + timedelta(days=1))
    assert len(world.sent) == 1 and "came Sun 10:00)" in world.sent[0]


def test_late_facts_still_work_and_automatic_mail_is_tried_again_too(world):
    world.answer = silent
    world.boxes[OWNER].add(message("DHL <noreply@dhl.example.com>", "Your parcel is out for delivery"), category="updates")
    after(world, 0)
    assert record(world)["bulk"] and record(world)["unsorted"]
    fact = {"kind": "parcel", "carrier": "DHL", "tracking": "JD0001", "status": "out_for_delivery", "item": "Lamp"}
    world.answer = lambda prompt, ids: json.dumps(
        [{"id": i, "important": False, "summary": "It comes today.", "facts": [fact]} for i in ids])
    after(world, 60)
    errands.check(world.store, NOW + timedelta(minutes=80), world.send)
    assert world.sent == ["📦 Out for delivery today: Lamp."]


def test_deleted_forgotten_and_backfilled_mail_isnt_tried_again(world):
    from black_box import forgotten

    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 0)
    world.boxes[OWNER].messages.clear()
    after(world, 10)
    assert record(world)["unsorted"] is False
    for subject in ("Taken", "Photos"):  # the first gets the number of the deleted one
        world.boxes[OWNER].add(message("Bob <bob@example.com>", subject), when=NOW - timedelta(days=1))
    world.poll(now=NOW + timedelta(minutes=15))
    assert len(mail.waiting_for_sorting(world.store.root, NOW + timedelta(minutes=20))) == 1
    forgotten.add(NOW - timedelta(days=2), NOW - timedelta(hours=1))
    assert mail.waiting_for_sorting(world.store.root, NOW + timedelta(minutes=20)) == []
    assert not mail.unsorted({"unsorted": True, "backfill": True})
    assert mail.unsorted({"important": None}) and not mail.unsorted({"bulk": True})  # from before it was kept


def test_an_account_that_cant_be_read_doesnt_stop_the_poll(world, monkeypatch):
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 0)

    def broken(*a):
        raise mail.MailError("no")

    monkeypatch.setattr(mail, "_again", broken)
    after(world, 10)
    assert mail.read_state()["sorting"][record(world)["id"]]["n"] == 2


def test_the_owner_is_told_once_that_claude_is_unavailable_and_when_it_is_back(world):
    box = (world.store, Schedule(world.store))
    phone = Phone()
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 0)
    claude_up.failed("Claude AI usage limit reached", now=NOW)
    look(box, NOW + timedelta(minutes=5), phone)
    assert phone.sent == []  # one failed run is nothing
    claude_up.failed("Claude AI usage limit reached", now=NOW + timedelta(minutes=30))
    look(box, NOW + timedelta(minutes=30), phone)
    look(box, NOW + timedelta(minutes=60), phone)
    assert phone.sent == ["⚠️ Claude's usage limit is used up, so 1 email is waiting to be sorted. It is tried again by "
                          "itself, and nothing gets lost."]
    claude_up.worked()
    look(box, NOW.replace(hour=23), phone)
    assert len(phone.sent) == 1  # not at night
    look(box, NOW + timedelta(days=1), phone)
    assert phone.sent[1:] == ["✅ All fine again: Claude."]


def test_it_isnt_told_at_night_or_with_no_mail_waiting(world):
    phone, box = Phone(), (world.store, Schedule(world.store))
    claude_up.failed(why="missing", now=NOW)
    claude_up.failed(why="missing", now=NOW + timedelta(hours=1))
    look(box, NOW + timedelta(hours=1), phone)
    world.answer = silent
    world.boxes[OWNER].add(JANE)
    after(world, 60)
    look(box, NOW.replace(hour=23), phone)
    assert phone.sent == [] and caretaker.read_state()["problems"] == {}


@pytest.mark.parametrize("out, why", [
    ({"is_error": True, "result": "You've hit your limit · resets 3pm (Europe/Malta)"}, "limit"),
    ({"is_error": True, "result": "You've hit your session limit"}, "limit"),
    ({"is_error": True, "result": "Invalid API key · Please run /login"}, "signed_out"),
    ({"is_error": True, "result": "Overloaded"}, ""),
])
def test_every_run_notes_whether_claude_answered(monkeypatch, out, why):
    def run(*a, **k):
        return subprocess.CompletedProcess(a, 0, json.dumps(out), "")

    monkeypatch.setattr(diarist.subprocess, "run", run)
    assert real_ask("hello", "haiku") == ""
    assert claude_up.read()["why"] == why
    since = claude_up.read()["since"]
    real_ask("hello", "haiku")
    assert claude_up.read()["since"] == since and claude_up.away() == ""
    out.clear()
    out["result"] = "Hi."
    assert real_ask("hello", "haiku") == "Hi." and claude_up.read() == {}


def test_a_claude_that_isnt_there_is_noted(monkeypatch):
    def run(*a, **k):
        raise FileNotFoundError("claude")

    monkeypatch.setattr(diarist.subprocess, "run", run)
    assert real_ask("hello", "haiku") == "" and claude_up.read()["why"] == "missing"
    (caretaker._path().parent / claude_up.STATE).write_text("[]")
    assert claude_up.read() == {}


def test_a_late_question_isnt_chased_the_same_day(world):
    asked = {"time": (NOW - timedelta(days=2)).isoformat(), "late": NOW.isoformat(), "reply_by": ""}
    assert not mail._followup_due(asked, NOW + timedelta(hours=1))
    assert mail._followup_due(asked, datetime(2026, 12, 21, 12, 0))
