"""What an errand leaves behind so the owner needn't ask again: every message on record, a reminder for their part, the
next errand offered, a late answer taken up, and a failure that says why and can be tried again."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from black_box import posted, suggestions, trips
from black_box.errand_runner import QUESTION, RESULT, RUN, STATUS, STEPS, STOP, chat, next_step, opening, runner
from black_box.errand_runner import channel as ch
from black_box.schedule import Schedule
from black_box.store import FilingError
from test_errand_runner import (  # noqa: F401 - store is a fixture
    CONFIRM, FakeDesktop, answer_when_asked, errand, fake_claude, session, store)

NOW = datetime(2027, 3, 1, 14, 0)  # a Monday


@pytest.fixture
def started(monkeypatch):
    found = []
    monkeypatch.setattr(next_step, "launch", lambda folder: found.append(folder) or "pid 1")
    return found


@pytest.fixture
def phone(store, monkeypatch):  # noqa: F811
    """The owner's phone: a live channel whose messages land in a list, as (picture sent, text)."""
    got, real = [], ch.subprocess.run

    def run(args, **kw):
        if args[0] != "wn":
            return real(args, **kw)
        if "--react" in args:  # a wrong-number from before buttons: what is sent keeps its "(yes / no)"
            return type("R", (), {"returncode": 2, "stderr": "error: unrecognized arguments: --react", "stdout": ""})()
        if args[1] == "send":
            got.append((True, args[args.index("--caption") + 1] if "--caption" in args else ""))
        else:
            got.append((False, args[-1]))
        return type("R", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(ch.subprocess, "run", run)
    live = ch.LiveChannel(store.root, command="wn")
    live.got = got
    return live


def ended(store, result, now=NOW, steps=(), **run):  # noqa: F811
    """An errand that has ended, as the supervisor leaves it before it tells the owner."""
    folder = runner.prepare(store.root, run.pop("request", "Return the kettle"), now=now,
                            **{"name": "Kettle return", **run})
    (folder / RESULT).write_text(json.dumps(result))
    (folder / STATUS).write_text(json.dumps({"state": "done"}))
    (folder / STEPS).write_text("".join(json.dumps(s) + "\n" for s in steps))
    return folder


def tell(channel, folder, now=NOW):
    run, result = json.loads((folder / RUN).read_text()), json.loads((folder / RESULT).read_text())
    ok = next_step.tell(channel, folder, run, result, None, now)
    (folder / RESULT).write_text(json.dumps(result))
    return ok


# on record

def test_everything_that_reaches_the_owner_is_on_record(store, phone, tmp_path):  # noqa: F811
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    folder = errand(store, name="Kettle")
    soon = datetime.now() + timedelta(hours=1)
    phone.post("one")
    phone.post_image(shot, "two")
    phone.post_image(shot, "three " * 200)
    phone.say("four", shot)
    phone.offer("five", "Want me to go on?", {}, "k5", shot, soon)
    phone.ask(folder, 1, "Send it?", [], shot, soon)
    phone.ask(folder, 2, "Please tick the box", [], None, soon, link="http://x/")
    noted = [r["text"] for r in posted._rows()]
    assert [t.split()[0] for t in noted[:5]] == ["one", "two", "three", "four", "five"]
    assert "Send it?" in noted[5] and "Please tick" in noted[6] and len(noted) == 7


def test_a_question_is_one_message_under_the_picture_and_says_when_it_lapses(store, phone, tmp_path):  # noqa: F811
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    until = datetime.now() + timedelta(hours=2)
    phone.ask(errand(store), 1, "Kettle: Send the return?", [], shot, until)
    assert phone.got == [(True, f"🧭 Kettle: Send the return? I'll wait until {until:%H:%M}. (yes / no)")]


# questions

def test_the_ask_comes_first_with_the_free_ways_passed_over(store):  # noqa: F811
    folder = errand(store, name="Kettle")
    s, _ = session(folder)
    facts = "The form is filled in with your name, the order, the reason and the address, and everything is ready now. "
    assert "put the ask first" in s.ask_owner(facts + "Shall I send it?").text
    answer_when_asked(folder, "yes")
    s.ask_owner("Send the return for the kettle? EUR 20 back to your Visa.", alternatives=["UPS drop-off", "home pick-up"])
    out = [json.loads(x) for x in (folder / "outbox.jsonl").read_text().splitlines()]
    assert out[-1]["text"] == ("Kettle: Send the return for the kettle? EUR 20 back to your Visa. Or: UPS drop-off, home "
                               "pick-up.")
    asked = chat.describe(folder)["asked"][0]
    assert asked["answer"] == "yes" and asked["alternatives"] == ["UPS drop-off", "home pick-up"]


def test_a_question_waits_two_hours_unless_the_page_or_the_live_view_cant(store, monkeypatch):  # noqa: F811
    from black_box.errand_runner import session as ses

    waits = []
    monkeypatch.setattr(ses, "wait_answer", lambda *a, **k: waits.append(a[5]) or "yes")
    folder = errand(store)
    s, _ = session(folder)
    s.ask_owner("Send it?")
    s.ask_owner("Send it?", held_minutes=10)
    assert waits == [7200, 600]
    monkeypatch.setenv("BLACK_BOX_VIEW_HOST", "127.0.0.1")
    s, _ = session(folder, hands_off=False)
    s.ask_owner("Please sign in", "signin")
    assert waits[-1] == ses.VIEW_WAIT == 1800


# only finding out

def test_an_errand_that_only_looks_ends_as_soon_as_it_knows(store):  # noqa: F811
    started = []
    chat.start(store, "Check whether Il-Lampuka has a table at 19:00", dry_run=True, launcher=lambda f: started.append(f) or "")
    folder = started[0]
    run = {**json.loads((folder / RUN).read_text()), "channel": "file"}
    (folder / RUN).write_text(json.dumps(run))
    assert "only wants to know" in runner.prompt(run) and "DRY RUN" not in runner.prompt(run)
    s, d = session(folder, {(1, 1): CONFIRM})
    assert "only wants to know" in s.ask_owner("Shall I pick a slot and go on?").text  # sent back, not to the owner
    assert not (folder / QUESTION).exists()
    assert "Refused" in s.click(1, 1, "Confirm", commits=True).text and d.done == []
    assert "Finished" in s.finish("ready", "19:00 is free.", offer="Want me to book it?").text
    assert json.loads((folder / RESULT).read_text())["outcome"] == "done"


def test_it_may_still_ask_before_typing_a_detail_of_the_owners(store):  # noqa: F811
    folder = errand(store, dry_run=True, look=True)
    s, _ = session(folder)
    s.ask_owner("May I type your phone number? Times only show after it.")
    answer_when_asked(folder, "yes")
    assert "go ahead and do it now" in s.ask_owner("May I type your phone number? Times only show after it.").text


# the next errand

def test_a_yes_to_the_offer_starts_the_next_errand_for_real(store, phone, started):  # noqa: F811
    now = datetime.now()
    folder = ended(store, {"outcome": "done", "summary": "19:00 is free for two.", "offer": "Want me to book it?",
                           "url": "https://lampuka.example/book"}, now, name="Il-Lampuka", dry_run=True, look=True)
    tell(phone, folder, now)
    assert phone.got == [(False, "✅ Il-Lampuka: 19:00 is free for two. Want me to book it? (yes / no)")]
    got = suggestions.answer(store, "", True, now + timedelta(minutes=3))
    run = json.loads((started[0] / RUN).read_text())
    assert "On it" in got["say"] and run["dry_run"] is False and not run.get("look")
    assert run["follows"] == folder.name and run["start_url"] == "https://lampuka.example/book"
    s, d = session(started[0], {(1, 1): CONFIRM})
    assert "Refused" in s.click(1, 1, "Confirm", commits=True).text and d.done == []  # that yes only started it


def test_a_no_to_the_offer_starts_nothing(store, phone, started):  # noqa: F811
    now = datetime.now()
    tell(phone, ended(store, {"outcome": "done", "summary": "Free.", "offer": "Want me to book it?"}, now), now)
    suggestions.answer(store, "", False, now)
    assert started == []


def test_an_offer_ends_when_it_is_too_late_for_it(store, phone):  # noqa: F811
    result = {"outcome": "done", "summary": "19:00 is free.", "offer": "Want me to book it?"}
    folder = ended(store, {**result, "offer_until": "2027-03-01T13:00"})
    assert next_step.offer(folder, {"data": str(store.root)}, json.loads((folder / RESULT).read_text()), NOW) is None
    got = next_step.offer(folder, {"data": str(store.root)}, {**result, "offer_until": "2027-03-01T18:30"}, NOW)
    assert got["expires"] == datetime(2027, 3, 1, 18, 30)


def test_saying_more_than_yes_closes_the_offer(store, phone, started):  # noqa: F811
    now = datetime.now()
    folder = ended(store, {"outcome": "done", "summary": "19:00 and 20:00 are free.", "offer": "Want me to book 19:00?"},
                   now, dry_run=True, look=True)
    tell(phone, folder, now)
    chat.follow_up(store, "book 20:00", dry_run=False, launcher=next_step.launch)
    assert suggestions.pending(store, now) == []
    with pytest.raises(FilingError):
        suggestions.answer(store, "", True, now)
    assert len(started) == 1


# the owner's own part

TODO = {"what": "Hand in the kettle at a post office", "by": "2027-04-01", "at_home": True}


def reminded(store):  # noqa: F811
    return Schedule(store).reminders()


def away(monkeypatch, start, back, place="Malta"):
    span = {"place": place, "tz": "Europe/Malta", "from": start, "to": back and back - timedelta(hours=3), "back": back,
            "why": "flight"}
    monkeypatch.setattr(trips, "at", lambda root, moment, now=None: span if start <= moment < (
        back or start + timedelta(days=21)) else None)


def test_what_can_only_be_done_at_home_waits_until_they_are_back(store, phone, monkeypatch):  # noqa: F811
    away(monkeypatch, NOW - timedelta(days=5), datetime(2027, 3, 10, 10, 40))
    folder = ended(store, {"outcome": "done", "summary": "EUR 20 back. Hand it in by 1 April.", "todo": TODO})
    tell(phone, folder)
    assert phone.got[0][1] == ("✅ Kettle return: EUR 20 back. Hand it in by 1 April. I'll remind you on Thu 11 Mar, when "
                               "you're back.")
    [item] = reminded(store)
    assert item["when"] == "2027-03-11T10:00" and item["until_done"]
    assert item["text"] == "Hand in the kettle at a post office (by Thu 1 Apr)" and item["about"] == "Kettle return"
    assert json.loads((folder / RESULT).read_text())["reminder"] == item["id"]


@pytest.mark.parametrize("by, at_home, trip, when, why", [
    ("2027-04-01", False, None, datetime(2027, 3, 4, 10), ""),  # in a few days
    ("2027-03-04", False, None, datetime(2027, 3, 2, 10), ""),  # two days before
    ("2027-03-02", False, None, datetime(2027, 3, 1, 18), ""),  # the evening before
    ("2027-03-01T20:00", False, None, datetime(2027, 3, 1, 18), ""),  # the same day
    ("2027-03-01T14:30", False, None, None, ""),  # no time left for one
    ("2027-04-01", False, (-5, datetime(2027, 3, 10, 10)), datetime(2027, 3, 4, 10), ""),  # can be done from anywhere
    ("2027-03-10", True, (-5, datetime(2027, 3, 10, 10)), datetime(2027, 3, 10, 12), "when you're back"),
    ("2027-03-08", True, (2, datetime(2027, 3, 10, 10)), datetime(2027, 3, 2, 10), "before you leave"),
    ("2027-03-08", True, (-5, datetime(2027, 3, 10, 10)), datetime(2027, 3, 4, 10), "but you're only back on Wed 10 Mar"),
])
def test_when_the_reminder_comes(store, monkeypatch, by, at_home, trip, when, why):  # noqa: F811
    monkeypatch.setattr(trips, "at", lambda *a: None)
    if trip:
        away(monkeypatch, NOW + timedelta(days=trip[0]), trip[1])
    got = next_step.reminder_time(store.root, next_step.parse(by), at_home, NOW)
    assert got == (None if when is None else (when, why))


@pytest.mark.parametrize("outcome", ["failed", "declined", "stopped", "ready"])
def test_no_reminder_for_what_didnt_happen(store, phone, outcome):  # noqa: F811
    tell(phone, ended(store, {"outcome": outcome, "summary": "No.", "todo": TODO}))
    assert reminded(store) == []


def test_going_on_from_an_errand_moves_its_reminder_instead_of_adding_one(store, phone):  # noqa: F811
    first = ended(store, {"outcome": "done", "summary": "Sent.", "todo": TODO})
    tell(phone, first)
    again = {**TODO, "what": "Hand in the kettle at a UPS shop", "replaces": True}
    tell(phone, ended(store, {"outcome": "done", "summary": "Changed.", "todo": again}, NOW + timedelta(hours=1),
                      follows=first.name))
    assert [r["text"] for r in reminded(store)] == ["Hand in the kettle at a UPS shop (by Thu 1 Apr)"]
    other = {**TODO, "what": "Hand in the toaster at a post office"}  # nearly the same words, another thing
    tell(phone, ended(store, {"outcome": "done", "summary": "Asked.", "todo": other}, NOW + timedelta(hours=2),
                      follows=first.name))
    assert len(reminded(store)) == 2


HOURS = "Mon-Fri 08:30-17:00"
PHONE = "Phone Example Clinic to book the scan"


@pytest.mark.parametrize("now, by, what, hours, when, why", [
    ("2026-12-24T14:00", "2026-12-31", PHONE, HOURS, "2026-12-24T14:30", ""),  # not on Sunday the 27th, nor at Christmas
    ("2026-12-24T16:15", "2026-12-31", PHONE, HOURS, "2026-12-24T16:30", ""),  # open for a while yet
    ("2026-12-24T16:45", "2026-12-31", PHONE, HOURS, "2026-12-28T09:00", ""),  # too late for today
    ("2026-12-24T14:00", "2026-12-31", PHONE, "", "2026-12-24T14:30", ""),  # office hours when none were given
    ("2026-12-24T14:00", "2026-12-31", "Fill in the form", "", "2026-12-27T10:00", ""),  # that can be done on a Sunday
    ("2026-12-24T14:00", "2026-12-31", "Fill in the form", HOURS, "2026-12-24T14:30", ""),
    ("2026-12-30T18:00", "2027-01-04T12:00", PHONE, HOURS, "2026-12-31T09:00", ""),  # 1 January is no day for it
    ("2026-12-31T18:00", "2027-01-04T12:00", PHONE, HOURS, "2027-01-04T09:00", ""),
    ("2026-12-31T18:00", "2027-01-04T08:45", PHONE, HOURS, "2027-01-02T10:00", "though they aren't open again before it's due"),
    ("2027-03-01T14:00", "2027-04-01", PHONE, HOURS, "2027-03-04T09:00", ""),
    ("2027-03-01T14:00", "2027-04-01", PHONE, "Tue 13:00-16:00; Fri 13:00-16:00", "2027-03-02T13:00", ""),  # the earlier of the two
    ("2027-03-01T14:00", "2027-04-01", PHONE, "Fri 08:00-09:15", "2027-03-05T08:00", ""),
    ("2027-03-01T14:00", "2027-03-02T09:00", PHONE, HOURS, "2027-03-01T14:30", ""),
    ("2027-03-06T14:00", "2027-03-07", PHONE, "", "2027-03-06T18:00", "")])  # a weekend only: better than no reminder
def test_what_needs_them_open_is_reminded_of_while_they_are(store, monkeypatch, now, by, what, hours, when, why):  # noqa: F811
    monkeypatch.setattr(trips, "at", lambda *a: None)
    got = next_step.reminder_time(store.root, next_step.parse(by), False, datetime.fromisoformat(now), what, hours)
    assert got == (datetime.fromisoformat(when), why)


def test_at_home_and_open_both_count(store, monkeypatch):  # noqa: F811
    away(monkeypatch, NOW - timedelta(days=5), datetime(2027, 3, 12, 10))  # back on a Friday
    due = next_step.parse("2027-04-01")
    assert next_step.reminder_time(store.root, due, True, NOW, PHONE, HOURS) == (datetime(2027, 3, 15, 9), "when you're back")
    away(monkeypatch, datetime(2027, 3, 8, 12), datetime(2027, 3, 20, 10))  # leaves on a Monday
    monkeypatch.setattr(next_step, "SOON", timedelta(days=9))
    due = next_step.parse("2027-03-15")
    assert next_step.reminder_time(store.root, due, True, NOW, PHONE, HOURS) == (datetime(2027, 3, 5, 9), "before you leave")


@pytest.mark.parametrize("text, hours", [
    ("Mon-Fri 08:30-17:00", {d: [(510, 1020)] for d in range(5)}),
    ("Mon – Wed 9:00 – 12:00 and 13:00-17:00, Sat 10:00-14:00; Sunday closed",
     {**{d: [(540, 720), (780, 1020)] for d in range(3)}, 5: [(600, 840)]}),
    ("Tuesday, Thursday 09:00-12:00", {1: [(540, 720)], 3: [(540, 720)]}), ("Sun-Mon 00:00-24:00", {6: [(0, 1440)], 0: [(0, 1440)]}),
    ("office hours", None), ("Mon-Fri", None), ("08:30-17:00", None), ("Mon 17:00-09:00", None), ("Mon 9:00-25:00", None), ("closed", None)])
def test_opening_hours_are_read_or_refused(text, hours):
    assert opening.parse(text) == hours


def test_hours_that_cant_be_read_go_back_and_good_ones_are_used(store):  # noqa: F811
    s, _ = session(errand(store))
    again = s.finish("needs_owner", "Phone them by 31 December.", todo=PHONE, todo_by="2026-12-31", todo_open="during office hours")
    assert "Mon-Fri 08:30-17:00" in again.text and not (s.folder / RESULT).exists()
    assert "Finished" in s.finish("needs_owner", "Phone them by 31 December.", todo=PHONE, todo_by="2026-12-31", todo_open=HOURS).text
    assert set_from(s.folder, datetime(2026, 12, 24, 17, 0)) == "I'll remind you on Mon 28 Dec."
    assert [r["when"] for r in reminded(store)] == ["2026-12-28T09:00"]


def set_from(folder, now):
    """The reminder a finished errand sets."""
    return next_step.remind(json.loads((folder / RUN).read_text()), json.loads((folder / RESULT).read_text()), now)


def chain(store, phone):  # noqa: F811
    """A dry run that left a reminder, and a follow-up of it that left none."""
    first = ended(store, {"outcome": "needs_owner", "summary": "They only do it by phone.",
                          "todo": {"what": "Phone Example Clinic", "by": "2027-03-20"}}, dry_run=True)
    tell(phone, first)
    second = ended(store, {"outcome": "done", "summary": "Looked further."}, NOW + timedelta(hours=1), follows=first.name)
    tell(phone, second)
    return second


@pytest.mark.parametrize("same", [True, False])
def test_a_follow_up_of_a_follow_up_says_whether_it_is_the_same_thing(store, phone, same):  # noqa: F811
    third = errand(store, follows=chain(store, phone).name)
    s, _ = session(third)
    said = {"outcome": "needs_owner", "summary": "Phone them by 20 March.", "todo": "Call the clinic about the scan", "todo_by": "2027-03-20"}
    back = s.finish(**said).text
    assert "Phone Example Clinic (by Sat 20 Mar)" in back and "todo_replaces" in back and not (third / RESULT).exists()
    assert "Finished" in s.finish(**said, todo_replaces=same).text
    set_from(third, NOW + timedelta(hours=2))
    assert {r["text"] for r in reminded(store)} == {"Call the clinic about the scan (by Sat 20 Mar)",
                                                    *([] if same else ["Phone Example Clinic (by Sat 20 Mar)"])}


def test_the_errand_isnt_asked_when_it_is_clear_or_there_is_nothing_left(store, phone):  # noqa: F811
    second = chain(store, phone)
    for todo in ("Phone Example Clinic", "Phone Example Clinic."):  # the same words: that one is moved
        s, _ = session(errand(store, follows=second.name))
        assert "Finished" in s.finish("needs_owner", "Phone them.", todo=todo, todo_by="2027-03-20").text
    s, _ = session(errand(store))  # goes on from nothing
    assert "Finished" in s.finish("needs_owner", "Phone them.", todo="Call the shop", todo_by="2027-03-20").text
    Schedule(store).cancel(reminded(store)[0]["id"])
    s, _ = session(errand(store, follows=second.name))
    assert "Finished" in s.finish("needs_owner", "Phone them.", todo="Call the shop", todo_by="2027-03-20").text


def test_of_several_reminders_the_one_most_like_it_is_replaced(store, phone):  # noqa: F811
    second = chain(store, phone)
    toaster = ended(store, {"outcome": "done", "summary": "Sent.", "todo": {"what": "Hand in the toaster", "by": "2027-03-20"}},
                    NOW + timedelta(hours=2), follows=second.name)
    tell(phone, toaster)
    tell(phone, ended(store, {"outcome": "done", "summary": "Changed.", "todo": {
        "what": "Phone the clinic", "by": "2027-03-18", "replaces": True}}, NOW + timedelta(hours=3), follows=toaster.name))
    assert sorted(r["text"] for r in reminded(store)) == ["Hand in the toaster (by Sat 20 Mar)", "Phone the clinic (by Thu 18 Mar)"]


def test_a_todo_without_a_last_day_goes_back(store):  # noqa: F811
    s, _ = session(errand(store))
    assert "last day" in s.finish("done", "Sent.", todo="Hand it in").text
    assert "one question" in s.finish("done", "Sent.", offer="I could book it").text
    assert "Finished" in s.finish("done", "Sent.", "none", offer="none", todo="none").text


# late answers

def lapse(store, phone, now):  # noqa: F811
    folder = ended(store, {"outcome": "needs_owner", "summary": "No answer, so nothing was sent.", "lapsed": True,
                           "at": now.isoformat(), "url": "https://shop.example/return"}, now)
    tell(phone, folder, now)
    return folder


def test_a_question_that_runs_out_is_asked_about_once_more_and_a_late_yes_works(store, phone, started):  # noqa: F811
    now = datetime.now()
    folder = lapse(store, phone, now)
    assert phone.got[-1][1].endswith("nothing was sent. Still want it? (yes / no)")
    suggestions.answer(store, "", True, now + timedelta(hours=5))
    run = json.loads((started[0] / RUN).read_text())
    assert run["follows"] == folder.name and run["start_url"] == "https://shop.example/return"
    assert "too late" in run["request"] and "again before anything final" in run["request"]


def test_a_late_answer_that_isnt_a_yes_is_pointed_the_right_way(store, phone, started):  # noqa: F811
    lapse(store, phone, datetime.now())
    for call in (chat.answer, chat.tell):
        with pytest.raises(chat.ErrandError, match="call follow_up_errand with what the owner says"):
            call(store, "UPS instead")


def test_a_session_whose_question_ran_out_says_so_in_its_result(store):  # noqa: F811
    folder = errand(store, answer_wait=0.05)
    s, _ = session(folder)
    assert "No answer came" in s.ask_owner("Send it?").text
    s.finish("needs_owner", "No answer, so it isn't sent.")
    assert json.loads((folder / RESULT).read_text())["lapsed"] is True


# when it fails

def test_a_failure_says_why_and_a_yes_tries_again(store, phone, started):  # noqa: F811
    now = datetime.now()
    folder = ended(store, {"outcome": "failed", "summary": "The site was down.", "url": "https://shop.example/error"},
                   now, start_url="https://shop.example/")
    tell(phone, folder, now)
    assert phone.got[-1][1] == "⚠️ Kettle return: The site was down. Try again? (yes / no)"
    suggestions.answer(store, "", True, now)
    run = json.loads((started[0] / RUN).read_text())
    assert run["request"] == "Return the kettle" and run["start_url"] == "https://shop.example/" and run["tries"] == 2
    assert "The site was down" in run["context"] and "earlier try" in runner.prompt(run)


@pytest.mark.parametrize("said", ["again", "Try again", "retry", "try that again please", "yes"])
def test_again_in_the_owners_words_tries_again(store, said):  # noqa: F811
    ended(store, {"outcome": "failed", "summary": "The site was down."})
    folders = []
    chat.follow_up(store, said, launcher=lambda f: folders.append(f) or "")
    run = json.loads((folders[0] / RUN).read_text())
    assert run["again"] and run["request"] == "Return the kettle"


def test_nothing_is_offered_twice_over(store, phone):  # noqa: F811
    pressed = [{"tool": "click", "final": True}]
    data = {"data": str(store.root)}
    failed = {"outcome": "failed", "summary": "The page froze.", "offer": "Want me to try again?"}
    assert next_step.offer(ended(store, failed, steps=pressed), data, failed, NOW) is None  # it may have gone through
    del failed["offer"]
    assert next_step.offer(ended(store, failed), {**data, "tries": next_step.TRIES}, failed, NOW) is None


@pytest.mark.parametrize("info, says", [
    ({"ended_by": "timeout"}, "ran out of time"), ({"tools_failed": True}, "didn't start"),
    ({"said": "Claude usage limit reached"}, "usage limit"), ({}, "can't tell why")])
def test_why_it_ended_without_a_word(store, info, says):  # noqa: F811
    got = runner._unfinished(ended(store, {}), info)
    assert says in got["summary"] and "Nothing was sent or booked" in got["summary"]
    got = runner._unfinished(ended(store, {}, steps=[{"tool": "click", "final": True, "args": {"what": "Send"}}]), info)
    assert "check whether it went through" in got["summary"] and "Send" in got["details"]


def test_a_stop_from_the_chat_isnt_told_twice(store):  # noqa: F811
    folder = errand(store)
    d = FakeDesktop()
    claude = fake_claude(lambda s: (folder / STOP).write_text("now"))
    claude.desktop = d
    assert runner.run(folder, desktop=d, claude=claude)["outcome"] == "stopped"
    assert not (folder / "outbox.jsonl").exists()


# cut off, or not sent

def test_an_errand_the_computer_cut_off_is_told_once(store, started):  # noqa: F811
    now = datetime.now()
    folder = runner.prepare(store.root, "Return the kettle", name="Kettle return", now=now)
    (folder / STATUS).write_text(json.dumps({"state": "running", "pid": 999999999, "since": now.isoformat()}))
    (folder / "profile").mkdir()
    (folder / QUESTION).write_text(json.dumps({"n": 1, "text": "Send it?"}))
    suggestions.add(store, "errand", "Send it?", {"folder": str(folder), "n": 1}, f"errand|{folder.name}|1")
    sent = []
    assert next_step.catch_up(store, lambda t: sent.append(t) or True, now) == ["Kettle return"]
    assert "cut off" in sent[0] and sent[0].endswith("Nothing final was done. Try again? (yes / no)")
    assert not (folder / "profile").exists() and len(suggestions.pending(store, now)) == 1
    assert next_step.catch_up(store, lambda t: sent.append(t) or True, now) == [] and len(sent) == 1


def test_what_an_errand_cut_off_long_ago_left_is_cleared_up_without_a_word(store):  # noqa: F811
    now = datetime.now()
    long_ago = now - timedelta(hours=30)

    def left(name, at, **run):
        folder = runner.prepare(store.root, name, name=name, now=at, **run)
        (folder / STATUS).write_text(json.dumps({"state": "running", "pid": 999999999, "since": at.isoformat()}))
        (folder / "profile").mkdir()
        (folder / "profile" / "cookies.sqlite").write_text("signed in")
        (folder / QUESTION).write_text(json.dumps({"n": 1, "text": "Send it?"}))
        return folder
    old = left("Kettle return", long_ago)
    look = left("Table for two", long_ago, check="c1")
    suggestions.add(store, "errand", "Send it?", {"folder": str(old), "n": 1}, f"errand|{old.name}|1",
                    expires=now + timedelta(days=1))
    for n in range(21):  # no longer among the last ones
        ended(store, {"outcome": "done", "summary": "Sent."}, now - timedelta(minutes=n + 1), name=f"Errand {n}")
    busy = left("Still going", now)
    (busy / STATUS).write_text(json.dumps({"state": "running", "pid": os.getpid(), "since": now.isoformat()}))
    assert next_step.catch_up(store, lambda t: pytest.fail("that is old news"), now) == []
    for folder in (old, look):
        assert not (folder / "profile").exists() and not (folder / QUESTION).exists()
    assert suggestions.pending(store, now) == []
    assert (busy / "profile" / "cookies.sqlite").exists() and (busy / QUESTION).exists()


def test_an_errand_stopped_and_then_cut_off_says_nothing(store):  # noqa: F811
    now = datetime.now()
    folder = runner.prepare(store.root, "Return the kettle", now=now)
    (folder / STATUS).write_text(json.dumps({"state": "running", "pid": 999999999, "since": now.isoformat()}))
    (folder / STOP).write_text("now")
    assert next_step.catch_up(store, lambda t: pytest.fail("the chat has said so"), now) == []
    assert json.loads((folder / STATUS).read_text())["outcome"] == "stopped"


def test_a_yes_to_an_errand_that_asked_nothing_starts_nothing(store):  # noqa: F811
    ended(store, {"outcome": "done", "summary": "Sent."})
    with pytest.raises(chat.ErrandError, match="no question"):
        chat.follow_up(store, "yes", launcher=lambda f: pytest.fail("must not start"))


def test_a_result_that_couldnt_be_sent_goes_later_with_one_reminder(store, monkeypatch):  # noqa: F811
    now = datetime.now()
    due = (now + timedelta(days=30)).date().isoformat()
    folder = ended(store, {"outcome": "done", "summary": "Sent.", "todo": {**TODO, "by": due}}, now)
    down = ch.LiveChannel(store.root, send=lambda t: False)
    assert tell(down, folder, now) is False
    (folder / STATUS).write_text(json.dumps({"state": "done", "told": False, "ended": now.isoformat()}))
    sent = []
    next_step.catch_up(store, lambda t: sent.append(t) or True, now)
    assert len(sent) == 1 and "I'll remind you" in sent[0] and len(reminded(store)) == 1
    assert next_step.catch_up(store, lambda t: sent.append(t) or True, now) == []


def test_errands_from_before_this_are_left_alone(store):  # noqa: F811
    now = datetime.now()
    ended(store, {"outcome": "failed", "summary": "Old."}, now)
    old = runner.prepare(store.root, "Older", now=now - timedelta(days=3))
    (old / STATUS).write_text(json.dumps({"state": "running", "pid": 999999999,
                                          "since": (now - timedelta(days=3)).isoformat()}))
    assert next_step.catch_up(store, lambda t: pytest.fail("nothing to say"), now) == []


# which one

def test_of_several_tries_the_running_one_else_the_newest(store):  # noqa: F811
    tries = [ended(store, {"outcome": "failed", "summary": f"try {n}"}, NOW + timedelta(hours=n), name="Sam enquiry",
                   request="Ask Sam's shop") for n in range(3)]
    ended(store, {"outcome": "done", "summary": "Free."}, NOW + timedelta(hours=9), name="Dinner",
          request="Check if Sam's Kitchen has a table")
    assert chat.pick(store.root, "Sam enquiry", alive=False) == tries[2]
    assert chat.pick(store.root, "sam", alive=False) == tries[2]  # a name before words of a request
    got = chat.status(store, "Sam")
    assert got["errand"]["summary"] == "try 2" and got["earlier_tries"][0]["summary"] == "try 1"
    (tries[0] / STATUS).write_text(json.dumps({"state": "starting", "since": datetime.now().isoformat()}))
    assert chat.pick(store.root, "Sam enquiry", alive=False) == tries[0]


def test_really_different_ones_are_named_not_guessed(store):  # noqa: F811
    for n, name in enumerate(("Nori lunch", "Nori dinner", "Nori dinner")):
        ended(store, {"outcome": "done", "summary": name}, NOW + timedelta(hours=n), name=name)
    with pytest.raises(chat.ErrandError, match="2 different errands"):
        chat.pick(store.root, "nori", alive=False)
    assert [e["name"] for e in chat.status(store, "nori")["errands"]] == ["Nori dinner", "Nori lunch"]


# starting

def test_starting_leaves_nothing_to_explain(store, monkeypatch):  # noqa: F811
    folders = []
    away(monkeypatch, datetime.now() - timedelta(days=1), datetime(2099, 3, 10, 10))
    got = chat.start(store, "Book a table", name="Nori", launcher=lambda f: folders.append(f) or "")
    assert got["say"].startswith('Reply with only "On it."')
    prompt = runner.prompt(json.loads((folders[0] / RUN).read_text()))
    assert "The owner is in Malta until Tue 10 Mar, then back home." in prompt


def test_every_errand_tool_answers_through_the_server(store, monkeypatch):  # noqa: F811
    from black_box.mcp_server import build

    ended(store, {"outcome": "done", "summary": "Sent.", "details": "UPS was free too."})
    monkeypatch.setattr(chat, "start", lambda *a, **k: {"name": "Nori", "running_alongside": [], "say": ch.ON_IT})
    monkeypatch.setattr(chat, "follow_up", lambda *a, **k: {"name": "Nori", "say": ch.ON_IT})
    server = build(store.root)

    async def call(name, args):
        return str(await server.call_tool(name, args))

    assert "UPS was free too" in asyncio.run(call("errand_status", {"errand": "kettle"}))
    assert "On it" in asyncio.run(call("run_errand", {"request": "Book"}))
    assert "On it" in asyncio.run(call("follow_up_errand", {"message": "again"}))


def test_a_fresh_chat_can_take_the_yes_to_what_an_errand_offered(store):  # noqa: F811
    """The server the chat starts hasn't run an errand yet: it knows what a yes does all the same."""
    code = ("import sys; from pathlib import Path; from black_box.mcp_server import build; build(Path(sys.argv[1])); "
            "from black_box.suggestions import ACTIONS; print(sorted(ACTIONS))")
    out = subprocess.run([sys.executable, "-c", code, str(store.root)], capture_output=True, text=True, check=True)
    assert "'errand'" in out.stdout and "'errand_next'" in out.stdout


# small things that made a message odd

def test_a_name_isnt_said_twice():
    assert ch.headed("Lampuka", "Booked for 20:00.") == "Lampuka: Booked for 20:00."
    assert ch.headed("Lampuka", "Lampuka has a table at 20:00.") == "Lampuka has a table at 20:00."
    assert ch.headed("Umi", "Akira is closed.") == "Umi: Akira is closed." and ch.headed("", "Hello") == "Hello"


def test_a_question_that_couldnt_be_sent_isnt_sent_later(store, phone, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone, "say", lambda *a: (_ for _ in ()).throw(OSError("no room")))
    with pytest.raises(OSError):
        phone.ask(store.root / "errands" / "one", 1, "Send it?", [], None, datetime.now() + timedelta(hours=1))
    assert suggestions.pending(store) == []


def test_an_open_question_isnt_asked_as_yes_or_no(store, phone):  # noqa: F811
    folder = errand(store, name="Shoes")
    for kind, tail in (("info", "."), ("approve", ". (yes / no)")):
        n = {"info": 1, "approve": 2}[kind]
        (folder / QUESTION).write_text(json.dumps({"n": n, "kind": kind}))
        phone.ask(folder, n, "Which size?", [], None, datetime.now() + timedelta(hours=1))
        assert phone.got[-1][1].split("wait until ")[1][5:] == tail


def test_a_long_errand_says_once_that_it_is_still_going(store, monkeypatch):  # noqa: F811
    folder = errand(store, name="Kettle")
    said, now = [], [1000.0]
    monkeypatch.setattr(runner.time, "time", lambda: now[0])
    channel = type("C", (), {"post": lambda self, text: said.append(text)})()
    waits = runner._Patience(folder, {"name": "Kettle"}, channel, 1000.0)

    def at(seconds):
        now[0] = 1000.0 + seconds
        waits.look()

    at(runner.QUIET - 1)
    asked = datetime.fromtimestamp(1000 + 300).isoformat(timespec="seconds")
    (folder / STEPS).write_text(json.dumps({"tool": "ask_owner", "t": asked}) + "\n")
    at(runner.QUIET + 1)
    assert said == []  # they heard from it a minute ago
    (folder / QUESTION).write_text("{}")
    at(300 + runner.QUIET + 1)
    assert said == []  # it is waiting for them
    (folder / QUESTION).unlink()
    for more in (40, 400, 4000):
        at(300 + runner.QUIET + more)
    assert said == ["🧭 Kettle: still working on it. It takes longer than usual."]


def test_the_last_try_says_that_it_was(store, phone):  # noqa: F811
    folder = ended(store, {"outcome": "failed", "summary": "The site was down. Nothing was sent."}, tries=3)
    tell(phone, folder)
    assert phone.got[-1][1] == ("⚠️ Kettle return: The site was down. Nothing was sent. That was try 3, so I've left it. "
                                "\"Again\" still starts another.")


def test_again_after_one_that_worked_isnt_told_it_failed(store):  # noqa: F811
    ended(store, {"outcome": "done", "summary": "19:00 is free."}, request="See if the bistro has a table", dry_run=True)
    chat.follow_up(store, "again", launcher=lambda f: "pid 1", now=NOW + timedelta(hours=1))
    run = json.loads((chat.folders(store.root)[-1] / RUN).read_text())
    assert "didn't work out" not in runner.prompt(run) and "once more" in runner.prompt(run) and run["dry_run"]


def test_a_stop_that_comes_too_late_says_what_became_of_it(store):  # noqa: F811
    assert chat.stop(store) == "No errand is running."
    ended(store, {"outcome": "done", "summary": "Booked for 20:00.",
                  "at": datetime.now().isoformat(timespec="seconds")}, name="Lampuka")
    assert "Lampuka" in (said := chat.stop(store)) and "Booked for 20:00." in said
