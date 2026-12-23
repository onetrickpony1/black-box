"""A tap under a message is an answer: it settles just that message, can be taken back, and the marks show how each ended."""

import json
import re
import subprocess
from datetime import datetime, timedelta

import pytest

from black_box import doctor, forget, jobs, loose_ends, offers, posted, said, suggestions, taps
from black_box.cli import main
from black_box.context import Since
from black_box.errand_runner import RESULT, STOP, chat, next_step
from black_box.errand_runner.channel import LiveChannel
from black_box.schedule import Schedule, wrong_number_sender
from black_box.store import FilingError, Store

NOW = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
DAY = timedelta(days=1)


class Chat:
    """wrong-number and the owner's phone: the messages, and what stands under each."""

    def __init__(self, store):
        self.store, self.posts, self.calls = store, [], []
        self.old = self.down = self.no_buttons = False
        self.forgot = set()

    def run(self, args):
        self.calls.append(args[1:])
        said = lambda code, out="", err="": subprocess.CompletedProcess(args, code, out, err)  # noqa: E731
        if self.down:
            return said(1, err="wrong-number isn't running")
        if self.old and ("--react" in args or args[1] == "react"):
            return said(2, err="wrong-number: error: unrecognized arguments: --react --json")
        if args[1] == "react":
            n = int(args[2][1:])
            if n in self.forgot:
                return said(2, err="no such post")
            self.posts[n]["under"] = args[3:]
            return said(0)
        keys = [args[i + 1] for i, a in enumerate(args) if a == "--react"]
        text = args[args.index("--caption") + 1] if "--caption" in args else args[-1]
        if keys and self.no_buttons:
            keys, text = [], args[args.index("--fallback") + 1]
        self.posts.append({"text": text, "under": keys, "wake": "--wake" in args, "picture": args[1] == "send"})
        return said(0, json.dumps({"room": "!r", "post": f"${len(self.posts) - 1}", "reactions": keys}))

    def tap(self, key, n=-1, change="added", now=NOW + timedelta(minutes=5)):
        n = range(len(self.posts))[n]
        return taps.tapped(self.store, change, key, f"${n}", now, wait=0)

    def untap(self, key, n=-1, now=NOW + timedelta(minutes=6)):
        return self.tap(key, n, "removed", now)

    @property
    def last(self):
        return self.posts[-1]


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    return s


@pytest.fixture
def phone(store, monkeypatch):
    chat, real = Chat(store), subprocess.run
    monkeypatch.setattr(taps, "_exe", lambda: "wn")
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: chat.run(args) if args[0] == "wn" else real(args, **kw))
    chat.send = wrong_number_sender(command="wn")
    return chat


def offer(store, phone, action="add_reminder", text="📌 Rent: due Thu 14 Jan. Remind you on Tue?", data=None, key="", now=NOW):
    item = suggestions.add(store, action, f"{text} (yes / no)", data or {
        "when": (NOW + 3 * DAY).isoformat(timespec="minutes"), "text": "Pay the rent"}, key or text, now)
    suggestions.push_new(store, phone.send, now, only=item["id"])
    return item["id"]


def state(store, sid):
    return next(i["state"] for i in suggestions._load(store) if i["id"] == sid)


def asked(store, phone, *texts, now=NOW, **more):
    """Reminders of things to do, as they arrive on the phone."""
    ids = [Schedule(store).remind((now + timedelta(minutes=1)).isoformat(timespec="minutes"), t, now=now, until_done=True,
                                  **more)["id"] for t in texts]
    tick(store, phone, now + timedelta(minutes=1))
    return ids


def tick(store, phone, now):
    Schedule(store).tick(phone.send, {}, now=now)
    taps.tidy(store, now)


def reminder(store, rid):
    return next(r for r in Schedule(store).reminders(include_done=True) if r["id"] == rid)


# offers

def test_a_yes_does_it_and_the_mark_is_the_whole_answer(store, phone):
    sid = offer(store, phone)
    assert phone.last["text"] == "📌 Rent: due Thu 14 Jan. Remind you on Tue?" and phone.last["under"] == ["👍", "👎"]
    assert phone.tap("👍") == "" and phone.last["under"] == ["✅"] and len(phone.posts) == 1
    assert state(store, sid) == "accepted" and [r["text"] for r in Schedule(store).reminders()] == ["Pay the rent"]
    with pytest.raises(FilingError):  # typed as well: not done twice
        suggestions.answer(store, sid, True, NOW)
    assert phone.tap("👍") == "" and len(Schedule(store).reminders()) == 1  # handed over a second time


def test_taking_the_yes_away_undoes_it_and_the_offer_stands_again(store, phone):
    sid = offer(store, phone)
    phone.tap("👍")
    assert phone.untap("👍") == "" and phone.last["under"] == ["👍", "👎"] and state(store, sid) == "open"
    assert Schedule(store).reminders() == []
    assert phone.untap("👍") == ""  # twice
    phone.tap("👍")
    assert len(Schedule(store).reminders()) == 1


def test_a_no_and_changing_your_mind(store, phone):
    sid = offer(store, phone)
    phone.tap("👎")
    assert phone.last["under"] == ["👎"] and state(store, sid) == "declined"
    phone.tap("👍")  # settled already: the first one counts, until it is taken away
    assert state(store, sid) == "declined" and phone.last["under"] == ["👎"]
    phone.untap("👎")
    assert state(store, sid) == "accepted" and phone.last["under"] == ["✅"] and len(Schedule(store).reminders()) == 1


def test_what_was_settled_by_typing_is_marked_and_a_tap_then_does_nothing(store, phone):
    one, two = offer(store, phone, key="1"), offer(store, phone, key="2")
    suggestions.answer(store, one, True, NOW)
    suggestions.answer(store, two, False, NOW)
    taps.tidy(store, NOW)
    assert [p["under"] for p in phone.posts] == [["✅"], ["👎"]]
    assert phone.tap("👎", 0) == "" and phone.untap("👎", 0) == "" and state(store, one) == "accepted"
    assert phone.tap("👍", 1) == "" and state(store, two) == "declined"
    assert len(Schedule(store).reminders()) == 1
    calls = len(phone.calls)
    taps.tidy(store, NOW)
    assert len(phone.calls) == calls  # as it should be: nothing is sent


def test_a_newer_word_about_it_stands_when_an_older_tap_is_taken_away(store, phone):
    sid = offer(store, phone)
    phone.tap("👎")
    suggestions.answer(store, sid, True, NOW + timedelta(minutes=30))  # "actually yes", typed
    assert phone.untap("👎") == "" and state(store, sid) == "accepted" and phone.last["under"] == ["✅"]


def test_what_ran_out_or_was_overtaken_is_marked_without_a_word(store, phone):
    offer(store, phone, key="1")
    sid = offer(store, phone, key="2")
    suggestions.close_about(store, lambda i: i["id"] == sid, NOW)
    taps.tidy(store, NOW)
    assert [p["under"] for p in phone.posts] == [["👍", "👎"], ["⌛"]]
    later = NOW + 8 * DAY
    taps.tidy(store, later)
    assert phone.posts[0]["under"] == ["⌛"] and len(phone.posts) == 2
    assert phone.tap("👍", 0, now=later) == "" and Schedule(store).reminders() == []


def test_too_late_is_said_in_a_line_and_the_offer_stays(store, phone):
    sid = offer(store, phone)
    assert phone.tap("👍", now=NOW + 4 * DAY) == "It's too late for that now."
    assert state(store, sid) == "open"


@pytest.mark.parametrize("action", ["errand", "signal_message", "something_new"])
def test_what_wants_a_typed_yes_has_no_buttons(store, phone, monkeypatch, action):
    monkeypatch.setitem(suggestions.ACTIONS, action, lambda *a: {"done": "x"})
    offer(store, phone, action, "🧭 Book it for EUR 30?", {"x": 1})
    assert phone.last == {"text": "🧭 Book it for EUR 30? (yes / no)", "under": [], "wake": False, "picture": False}


# only the chat can do it

EVENT = {"title": "Dentist", "start": f"{(NOW + 5 * DAY):%Y-%m-%d}T10:00", "end": "", "where": "Example Street 1", "from": "x"}


def test_a_calendar_yes_wakes_the_chat_which_is_told_exactly_what_to_add(store, phone):
    sid = offer(store, phone, "add_calendar_event", "📅 Dentist confirmed. Add it to your calendar?", EVENT)
    assert phone.tap("👍") == "" and phone.posts[0]["under"] == ["✅"]
    day = NOW + 5 * DAY
    assert phone.last["wake"] and phone.last["text"] == f"📅 Dentist, {day:%a} {day.day} {day:%b} 10:00: putting it in your calendar."
    said.heard("something else")
    woken = json.dumps({"session_id": "s", "prompt": f"[notification] {phone.last['text']}"})
    out = posted.hook(woken, store.root)
    assert "<do-this-now>" in out and '"location": "Example Street 1"' in out and "reminder_if_no_calendar" in out
    assert "<now>" in out and [m["text"] for m in said._read()["heard"]] == ["something else"]  # not the owner's words
    assert "do-this-now" not in posted.hook(woken, store.root)  # once
    assert phone.tap("👍", 0) == "" and len(phone.posts) == 2
    phone.untap("👍", 0)
    assert "taking it out of your calendar again" in phone.last["text"] and state(store, sid) == "open"
    assert "delete_event" in taps.handed("[notification] " + phone.last["text"]) and phone.posts[0]["under"] == ["👍", "👎"]


def test_a_yes_the_chat_never_got_is_said_and_open_again(store, phone, monkeypatch):
    sid = offer(store, phone, "add_calendar_event", "📅 Dentist confirmed. Add it to your calendar?", EVENT)
    monkeypatch.setattr(taps, "_hand", lambda hand: False)
    assert phone.tap("👍").startswith("I couldn't pass that on just now, so nothing was done.")
    assert state(store, sid) == "open" and phone.last["under"] == ["👍", "👎"]


def test_a_tap_cut_off_before_the_chat_was_woken_wakes_it_the_second_time(store, phone, monkeypatch):
    offer(store, phone, "add_calendar_event", "📅 Dentist confirmed. Add it to your calendar?", EVENT)
    with monkeypatch.context() as m:
        m.setattr(taps, "_hand", lambda hand: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            phone.tap("👍")
    assert len(phone.posts) == 1
    assert phone.tap("👍") == "" and phone.last["wake"] and len(phone.posts) == 2


def test_an_email_to_write_goes_to_the_chat(store, phone, monkeypatch):
    monkeypatch.setitem(suggestions.ACTIONS, "chase", lambda *a: {"write": "Write a short email."})
    offer(store, phone, "chase", "The landlord still hasn't answered. Chase it?", {"id": "x"})
    phone.tap("👍")
    assert "Write a short email." in taps.handed("[notification] " + phone.last["text"])


def test_a_prompt_that_only_quotes_a_notification_gets_nothing():
    assert taps.handed("[notification] CI is green") == ""


def test_a_no_taken_back_leaves_no_answer_to_count(store, phone):
    offer(store, phone)
    phone.tap("👎")
    phone.untap("👎")
    assert [(i["state"], "answered" in i) for i in suggestions._load(store)] == [("open", False)]


def test_what_a_yes_changes_from_now_on_is_said(store, phone, monkeypatch):
    monkeypatch.setitem(suggestions.ACTIONS, "just_do_it", lambda *a: {"done": "x", "say": "OK, from now on I'll just do it."})
    offer(store, phone, "just_do_it", "Shall I just do those?", {"kind": "x"})
    assert phone.tap("👍") == "OK, from now on I'll just do it."
    monkeypatch.setitem(suggestions.ACTIONS, "add_reminder", lambda *a: {"done": "x", "also_say": "And I'll keep offering those."})
    offer(store, phone)
    assert phone.tap("👍") == "And I'll keep offering those."


def test_what_cant_be_undone_says_so(store, phone, monkeypatch):
    monkeypatch.setitem(suggestions.ACTIONS, "chase", lambda *a: {"done": "x"})
    sid = offer(store, phone, "chase", "Chase it?", {"id": "x"})
    phone.tap("👍")
    assert phone.untap("👍").startswith("That is done already") and state(store, sid) == "accepted"


# errands and what is waited for

@pytest.fixture
def launched(monkeypatch):
    monkeypatch.setattr(offers, "available", lambda: True)
    for module in (offers, next_step):
        monkeypatch.setattr(module, "launch", lambda folder: "test")


def errand_offer(store, phone):
    return offer(store, phone, "start_errand", "📦 The parcel couldn't be delivered. Want me to book a new day?",
                 {"name": "Parcel", "request": "Book a new delivery day", "about": {}})


def test_a_tap_starts_an_errand_and_taking_it_away_stops_it(store, phone, launched):
    sid = errand_offer(store, phone)
    assert phone.tap("👍", now=datetime.now()) == "" and phone.last["under"] == ["✅"] and len(phone.posts) == 1
    [folder] = chat.running(store.root)
    assert phone.untap("👍") == "" and (folder / STOP).exists()
    assert state(store, sid) == "withdrawn" and phone.last["under"] == ["⌛"]  # not a no to offers like it


def test_an_errand_that_has_finished_cant_be_taken_back_and_that_is_said(store, phone, launched):
    sid = errand_offer(store, phone)
    phone.tap("👍", now=datetime.now())
    [folder] = chat.running(store.root)
    (folder / RESULT).write_text(json.dumps({"outcome": "done", "summary": "Thursday"}))
    assert phone.untap("👍") == "Parcel: that has finished already, so there is nothing left to stop."
    assert state(store, sid) == "accepted" and phone.last["under"] == ["✅"]


def test_an_errand_stopped_after_its_last_button_says_so(store, phone, launched, monkeypatch):
    errand_offer(store, phone)
    phone.tap("👍", now=datetime.now())
    monkeypatch.setattr("black_box.errand_runner.committed", lambda folder: True)
    assert "it may have gone through" in phone.untap("👍")


def test_three_errands_at_once_is_said_and_the_offer_stays(store, phone, launched):
    sid = errand_offer(store, phone)
    for n in range(3):
        chat.start(store, f"Errand {n}", launcher=lambda f: "test")
    assert phone.tap("👍").startswith("3 errands are running already, so I didn't start it.") and state(store, sid) == "open"


def test_an_overtaken_errand_says_why_nothing_started(store, phone, launched, monkeypatch):
    monkeypatch.setattr(offers, "_over", lambda store, about: "that parcel is now delivered")
    sid = errand_offer(store, phone)
    assert phone.tap("👍") == "Nothing was started: that parcel is now delivered."
    assert state(store, sid) == "closed" and phone.last["under"] == ["⌛"]


def test_the_question_at_an_errands_end_has_buttons_under_its_picture(store, phone, launched, tmp_path):
    shot = tmp_path / "shot.jpg"
    shot.write_bytes(b"jpg")
    channel = LiveChannel(store.root, command="wn")
    assert channel.offer("🧭 Bistro: 19:00 is free.", "Want me to book it?", {"folder": "x"}, "k", shot, datetime.now() + DAY)
    assert phone.last == {"text": "🧭 Bistro: 19:00 is free. Want me to book it?", "under": ["👍", "👎"], "wake": False,
                          "picture": True}
    assert posted._rows()[-1]["text"].endswith("Want me to book it? (yes / no)")  # the chat's Claude reads the question whole
    folder = chat.start(store, "Book it", launcher=lambda f: "test")
    channel.ask(chat.pick(store.root, folder["name"]), 1, "Book 19:00 for EUR 30?", [], shot, datetime.now() + DAY)
    assert phone.last["under"] == [] and phone.last["text"].endswith("(yes / no)")


def test_yes_that_was_the_money_and_back(store, phone):
    wait = loose_ends.add(store, "Example Shop", "the kettle", "refund", amount=18.4, now=NOW)
    ident = wait["id"] if isinstance(wait, dict) and "id" in wait else loose_ends._state(store)["waits"][0]["id"]
    offer(store, phone, loose_ends.MATCH, "Is that the money for the kettle?", {"id": ident, "because": "a receipt"})
    phone.tap("👍")
    assert loose_ends._state(store)["waits"][0]["state"] == "came"
    phone.untap("👍")
    assert loose_ends._state(store)["waits"][0]["state"] == "open" and phone.last["under"] == ["👍", "👎"]


# reminders

def test_done_later_and_back(store, phone):
    [rid] = asked(store, phone, "Call the bank")
    assert phone.last["text"] == "⏰ Call the bank\n✅ done · 💤 tomorrow" and phone.last["under"] == ["✅", "💤"]
    assert phone.tap("✅") == "" and reminder(store, rid)["done"] and phone.last["under"] == ["✅"]
    assert phone.untap("✅") == "" and not reminder(store, rid)["done"] and phone.last["under"] == ["✅", "💤"]
    when = reminder(store, rid)["when"]
    assert when == (NOW + DAY + timedelta(minutes=1)).isoformat(timespec="minutes")
    phone.tap("💤")
    assert reminder(store, rid)["when"] == when and phone.last["under"] == ["💤"]  # it was coming back then anyway
    phone.tap("✅")  # done later the same day
    assert reminder(store, rid)["done"] and phone.last["under"] == ["✅"]
    assert len(phone.posts) == 1


def test_later_is_tomorrow_when_it_would_only_come_next_week(store, phone):
    [rid] = asked(store, phone, "Call the bank")
    week = (NOW + 7 * DAY).isoformat(timespec="minutes")
    Schedule(store).change(rid, week, now=NOW)
    with taps._changing() as data:
        data["posts"]["$0"]["next"] = {rid: week}
    phone.tap("💤")
    assert reminder(store, rid)["when"][:10] == (NOW + DAY).date().isoformat()
    phone.untap("💤")
    assert reminder(store, rid)["when"] == week and phone.last["under"] == ["✅", "💤"]


def test_asked_again_the_old_one_is_over_and_stop_asking_has_a_button(store, phone):
    [rid] = asked(store, phone, "Call the bank")
    tick(store, phone, NOW + DAY + timedelta(minutes=1))
    assert phone.last["under"] == ["✅", "💤", "🔕"] and phone.posts[0]["under"] == ["⌛"]
    assert phone.last["text"].endswith("Call the bank\n✅ done · 💤 tomorrow · 🔕 stop asking")
    assert "Done, later" not in phone.last["text"]
    assert phone.tap("💤", 0) == "" and phone.last["under"] == ["✅", "💤", "🔕"]  # on the old one: nothing to put off
    phone.tap("🔕")
    assert reminder(store, rid)["cancelled"] and phone.last["under"] == ["🔕"] and phone.posts[0]["under"] == ["⌛"]
    phone.untap("🔕")
    assert not reminder(store, rid)["done"]
    phone.tap("✅", 0)  # "I did it", on yesterday's message: it is about the same thing
    assert reminder(store, rid)["done"] and [p["under"] for p in phone.posts] == [["✅"], ["✅"]]


def test_what_was_typed_shows_too(store, phone):
    one, = asked(store, phone, "Call the bank")
    two, = asked(store, phone, "Buy stamps", now=NOW + timedelta(minutes=5))
    three, = asked(store, phone, "Water the plants", now=NOW + timedelta(minutes=10))
    schedule = Schedule(store)
    schedule.finish(one, NOW)
    schedule.change(two, (NOW + 2 * DAY).isoformat(), now=NOW)
    schedule.cancel(three, now=NOW)
    taps.tidy(store, NOW + timedelta(minutes=20))
    assert [p["under"] for p in phone.posts] == [["✅"], ["💤"], ["🔕"]]
    schedule.reopen(one, NOW)  # "no, not that one"
    taps.tidy(store, NOW + timedelta(minutes=20))
    assert phone.posts[0]["under"] == ["✅", "💤"]


def test_a_reminder_that_says_something_else_by_now_isnt_ticked_off(store, phone):
    [rid] = asked(store, phone, "Call the bank and the garage")
    Schedule(store).change(rid, text="Call the garage", now=NOW)
    assert phone.tap("✅") == "" and not reminder(store, rid)["done"] and phone.last["under"] == ["⌛"]


def test_several_in_one_message_each_have_their_number(store, phone):
    a, b = asked(store, phone, "Set up 2FA", "Make an app password")
    assert phone.last["under"] == ["1️⃣", "2️⃣"] and phone.last["text"].endswith("\nTap the number of what's done.")
    assert "⏰ 2. Make an app password" in phone.last["text"]
    phone.tap("2️⃣")
    assert reminder(store, b)["done"] and not reminder(store, a)["done"] and phone.last["under"] == ["1️⃣"]
    phone.untap("2️⃣")
    assert not reminder(store, b)["done"] and phone.last["under"] == ["1️⃣", "2️⃣"]
    phone.tap("2️⃣")
    Schedule(store).finish(a, NOW)
    taps.tidy(store, NOW)
    assert phone.last["under"] == ["✅"]
    phone2 = asked(store, phone, "One", "Two", now=NOW + timedelta(hours=1))
    tick(store, phone, NOW + DAY + timedelta(hours=1, minutes=1))
    assert phone.last["text"].endswith("\nTap the number of what's done, or say later or stop asking.")
    assert phone.posts[1]["under"] == ["⌛"] and len(phone2) == 2


def test_no_buttons_where_there_is_nothing_to_tick_off(store, phone):
    schedule, at = Schedule(store), (NOW + timedelta(minutes=1)).isoformat(timespec="minutes")
    schedule.remind(at, "Dentist at 11", now=NOW)
    schedule.remind(at, "Pills", repeat="daily", now=NOW)
    tick(store, phone, NOW + timedelta(minutes=1))
    assert phone.last["under"] == []
    at = (NOW + timedelta(minutes=2)).isoformat(timespec="minutes")
    schedule.remind(at, "Dentist at 11", now=NOW)
    schedule.remind(at, "Call the bank", now=NOW, until_done=True)  # with an appointment in the message: ✅ on which?
    tick(store, phone, NOW + timedelta(minutes=2))
    assert phone.last["under"] == [] and "Tap" not in phone.last["text"]


def test_the_buttons_are_explained_three_times_and_then_left_out(store, phone):
    for n in range(4):
        asked(store, phone, f"Thing {n}", now=NOW + timedelta(minutes=5 * n))
    assert [p["text"].count("done · ") for p in phone.posts] == [1, 1, 1, 0]


# when it can't

@pytest.mark.parametrize("why", ["old", "no_buttons"])
def test_without_buttons_the_words_are_as_they_were(store, phone, why):
    setattr(phone, why, True)
    offer(store, phone)
    [rid] = asked(store, phone, "Call the bank")
    tick(store, phone, NOW + DAY + timedelta(minutes=1))
    assert [p["text"] for p in phone.posts] == [
        "📌 Rent: due Thu 14 Jan. Remind you on Tue? (yes / no)", "⏰ Call the bank",
        f"⏰ Still to do (since {NOW:%a} {NOW.day} {NOW:%b}): Call the bank\nDone, later, or stop asking?"]
    assert taps._read()["posts"] == {} and all(p["under"] == [] for p in phone.posts)
    assert len(posted._rows()) == 3 and reminder(store, rid)["asked"] == 2


def test_nothing_is_sent_twice_when_wrong_number_is_down_and_marks_wait(store, phone):
    sid = offer(store, phone)
    suggestions.answer(store, sid, False, NOW)
    phone.down = True
    assert taps.tidy(store, NOW) == 0
    other = suggestions.add(store, "add_reminder", "Another? (yes / no)", {"when": "2099-01-01T09:00", "text": "x"}, "o", NOW)
    assert suggestions.push_new(store, phone.send, NOW) == [] and state(store, other["id"]) == "open"
    phone.down = False
    taps.tidy(store, NOW)
    assert phone.posts[0]["under"] == ["👎"] and len(phone.posts) == 1


def test_a_message_wrong_number_has_forgotten_is_let_go(store, phone):
    sid = offer(store, phone)
    phone.forgot.add(0)
    suggestions.answer(store, sid, False, NOW)
    taps.tidy(store, NOW)
    assert taps._read()["posts"] == {}
    assert phone.tap("👍") == "I've lost track of what that was about. Say it in words." and phone.untap("👍") == ""


def test_a_file_that_cant_be_read_marks_nothing_and_a_tap_says_so(store, phone):
    offer(store, phone)
    (store.root / "suggestions.json").write_text("{broken")
    with pytest.raises(FilingError):
        taps.tidy(store, NOW)
    assert phone.last["under"] == ["👍", "👎"]
    assert phone.tap("👍").startswith("That didn't work, so nothing was done.")


def test_a_broken_or_older_taps_file_reads_as_nothing(store, phone):
    path = taps.config_dir() / taps.FILE
    path.parent.mkdir(exist_ok=True)
    for text in ("[]", "{", '{"posts": {"$1": {"at": "x"}}, "taught": 3}'):
        path.write_text(text)
        assert taps._read() == {"posts": {}, "taught": {}} and taps.tidy(store, NOW) == 0


# around it

def test_the_minute_tick_puts_the_marks(store, phone):
    sid = offer(store, phone)
    suggestions.answer(store, sid, False, NOW)
    assert "marks on what is settled" in jobs.tick(store.root, NOW, send=phone.send)
    assert phone.posts[0]["under"] == ["👎"]


def test_the_command_that_wrong_number_runs(store, phone, capsys):
    offer(store, phone)
    assert main(["--data", str(store.root), "tapped", "added", "👎", "$0"]) == 0
    assert capsys.readouterr().out == "" and phone.last["under"] == ["👎"]


def test_the_chat_sees_what_a_tap_settled(store, phone):
    offer(store, phone)
    phone.tap("👍")
    row = posted._rows()[0]
    assert Since(store.root).mark(row["text"], NOW.isoformat()).endswith("(yes / no) (answered since: yes)")


def test_no_words_are_kept_and_forget_takes_what_was_handed_over(store, phone):
    asked(store, phone, "Call the clinic")
    assert "clinic" not in (taps.config_dir() / taps.FILE).read_text()
    taps._hand({"text": "📅 Clinic", "for": "x"})
    forget._posted(NOW - DAY)
    assert not (taps.config_dir() / taps.HANDED).exists()


def test_the_doctor_says_whether_taps_reach_black_box(store, tmp_path):
    config = tmp_path / "home" / ".config" / "wrong-number" / "config.toml"
    config.parent.mkdir(parents=True)
    assert taps.ready(store.root) is None
    config.write_text(f'[[resident]]\nname = "black-box"\nfolder = "{store.root}"\n')
    assert taps.ready(store.root) is False
    config.write_text(config.read_text() + 'on_reaction = "~/.local/bin/black-box tapped"\n')
    assert taps.ready(store.root) is True
    assert re.search("✓ A tap under a message answers it", doctor.report(store.root)[0])


# together with what is learned from answers (hints.py), where that is there

def slot(store, phone, n, now):
    return offer(store, phone, "add_calendar_event", f"📅 Parcel {n}. Add it to your calendar?",
                 {"title": f"Parcel delivery {n}", "start": f"{(now + 5 * DAY):%Y-%m-%d}T10:00", "end": "", "where": "",
                  "from": "Example Post"}, now=now)


def test_three_tapped_noes_are_a_hint_and_one_taken_back_isnt(store, phone):
    hints = pytest.importorskip("black_box.hints")
    for n in range(3):
        slot(store, phone, n, NOW + timedelta(hours=n))
        phone.tap("👎", now=NOW + timedelta(hours=n, minutes=1))
    phone.untap("👎", now=NOW + timedelta(hours=2, minutes=2))
    later = NOW + timedelta(hours=2, minutes=30)
    assert hints.tick(store, phone.send, later) == []
    phone.tap("👎", now=later)
    assert hints.tick(store, phone.send, later + timedelta(minutes=15)) == ["took a hint"]
    assert "I'll stop offering" in phone.last["text"] and "no longer offers" in (store.root / "rules.md").read_text()
    n = len(phone.posts) - 2
    assert phone.untap("👎", n, now=later + timedelta(minutes=20)) == "OK, I'll keep offering those."
    assert "no longer offers" not in (store.root / "rules.md").read_text() and phone.posts[n]["under"] == ["👍", "👎"]
    assert hints.tick(store, phone.send, later + timedelta(minutes=40)) == []


def test_three_tapped_yeses_and_then_it_is_just_done(store, phone):
    hints = pytest.importorskip("black_box.hints")
    for n in range(3):
        slot(store, phone, n, NOW + timedelta(hours=n))
        phone.tap("👍", now=NOW + timedelta(hours=n, minutes=1))
    assert hints.tick(store, phone.send, NOW + timedelta(hours=2, minutes=30)) == ["took a hint"]
    assert phone.last["under"] == ["👍", "👎"] and "from now on" in phone.last["text"]
    assert "Ask me first again" in phone.tap("👍", now=NOW + timedelta(hours=2, minutes=31))
    assert phone.last["under"] == ["✅"] and "without asking" in (store.root / "rules.md").read_text()


def test_both_ways_of_waking_the_chat_keep_to_their_own(store, phone):
    pytest.importorskip("black_box.hints")
    slot(store, phone, 1, NOW)
    phone.tap("👍")
    mine = posted.hook(json.dumps({"session_id": "s", "prompt": f"[notification] {phone.last['text']}"}), store.root)
    assert "<do-this-now>" in mine and "<for-the-calendar>" not in mine
    items = suggestions._load(store)
    items[0].update(state="auto", auto=True, handed="x")
    suggestions._save(store, items, "x")
    theirs = posted.hook(json.dumps({"session_id": "s", "prompt": "[notification] 📅 For your calendar:"}), store.root)
    assert "<for-the-calendar>" in theirs and "<do-this-now>" not in theirs and said._read().get("heard", []) == []
