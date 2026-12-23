"""A reminder is ticked off only for what the owner really said about it, and a wrong one is seen and undone."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from black_box import brief, posted, said
from black_box.config import config_dir
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 20, 22, 38)
SENT = datetime(2026, 12, 21, 11, 0)


@pytest.fixture
def sched(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return Schedule(store, ran_path=tmp_path / "tick.json")


def hears(text, at):
    posted.hook(json.dumps({"session_id": "s", "prompt": text}))
    data = said._read()
    data["heard"][-1]["at"] = at.isoformat()
    said._save(data)


def two(sched):
    return [sched.remind(SENT.isoformat(), text, now=NOW, until_done=True, about="harbourmail")
            for text in ("Set up 2FA for the harbourmail email account", "Make an app password for the harbourmail email account")]


def tick(sched, at):
    out = []

    def send(text):
        posted.record(text, at)
        out.append(text)
        return True
    sched.tick(send, {}, at)
    return out


def test_what_happened_on_sunday_is_refused_until_the_owner_was_asked(sched):
    fa, app = two(sched)
    hears("Summarise my mail today", NOW + timedelta(minutes=5))
    later = NOW + timedelta(minutes=9)
    hears("I set up 2fa tonight", later)
    with pytest.raises(FilingError, match="bare yes is enough"):
        sched.finish(fa["id"], later, said="I set up 2fa tonight")
    with pytest.raises(FilingError):  # nor in another way
        sched.cancel(fa["id"], said="I set up 2fa tonight", now=later)
    with pytest.raises(FilingError):
        sched.change(fa["id"], text="Set up the harbourmail email account", said="I set up 2fa tonight", now=later)
    assert len(sched.reminders()) == 2
    hears("yes that one", later + timedelta(minutes=2))
    sched.finish(fa["id"], later + timedelta(minutes=2), said="yes that one")
    assert [r["id"] for r in sched.reminders()] == [app["id"]]


def test_after_no_a_later_done_isnt_the_answer(sched):
    fa, app = two(sched)
    hears("hello", NOW)
    hears("I set up 2fa tonight", NOW + timedelta(minutes=9))
    with pytest.raises(FilingError):
        sched.finish(fa["id"], NOW + timedelta(minutes=9), said="I set up 2fa tonight")
    hears("no that was my other account", NOW + timedelta(minutes=10))
    tick(sched, SENT)
    hears("done", SENT + timedelta(minutes=5))
    for item in (fa, app):
        with pytest.raises(FilingError):
            sched.finish(item["id"], SENT + timedelta(minutes=5), said="done")


def test_what_the_chat_makes_up_doesnt_count(sched):
    fa, _ = two(sched)
    hears("hello", NOW)
    hears("I set up 2fa tonight", NOW + timedelta(minutes=1))
    for words in ("I set up 2fa for harbourmail", "", "yes"):
        with pytest.raises(FilingError):
            sched.finish(fa["id"], NOW + timedelta(minutes=1), said=words)


ORDER = "Collect the La Cucina order from Pelican, Bankside (order N42): a teapot for Olga. Ask for a gift receipt."


def test_a_correction_goes_in_without_asking_and_any_name_in_it_will_do(sched):
    item = sched.remind(SENT.isoformat(), ORDER, now=NOW, until_done=True, about="La Cucina")
    hears("hello", NOW)
    hears("Go to riverside depot for pelican stuff. Ask for sam.", NOW + timedelta(minutes=1))
    sched.change(item["id"], text=ORDER.replace(", Bankside", " at the Riverside Depot") + " Ask for Sam.", now=NOW,
                 said="")
    assert "It was" not in tick(sched, SENT)[0]
    assert sched.reopen(item["id"])["text"] == ORDER
    hears("got the pelican stuff", NOW + timedelta(minutes=9))
    sched.finish(item["id"], said="got the pelican stuff")


def test_a_yes_counts_however_the_chat_quotes_it(sched):
    item = sched.remind(SENT.isoformat(), ORDER, now=NOW, until_done=True, about="La Cucina")
    hears("hello", NOW)
    hears("that is sorted", NOW + timedelta(minutes=1))
    with pytest.raises(FilingError):
        sched.finish(item["id"], NOW + timedelta(minutes=1), said="that is sorted")
    hears("Yes", NOW + timedelta(minutes=2))
    sched.finish(item["id"], NOW + timedelta(minutes=2), said="that is sorted. Yes (about the order)")


@pytest.mark.parametrize("question, answer, fits", [
    ("Did you set up the app password for harbourmail too?", "yep", True),
    ("Did you set up the app password for harbourmail too?", "I set up 2fa tonight", False),
    ("Google sent alerts about your mim account.", "yes", False), ("Want the harbourmail reminder at 9?", "", False)])
def test_yes_to_a_question_that_names_it(sched, tmp_path, question, answer, fits):
    _, app = two(sched)
    log = tmp_path / "chat.jsonl"
    log.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": question}]}})
                   + '\n{"type": "system"}\nbroken')
    posted.hook(json.dumps({"session_id": "s", "prompt": "hello"}))
    posted.hook(json.dumps({"session_id": "s", "prompt": answer, "transcript_path": str(log)}))
    if fits:
        sched.finish(app["id"], said=answer)
    else:
        with pytest.raises(FilingError):
            sched.finish(app["id"], said=answer)


def test_a_yes_that_waited_answers_what_was_asked_before_it_came(sched, tmp_path):
    _, app = two(sched)
    now, log = datetime.now(), tmp_path / "chat.jsonl"

    def said_at(minutes, text):
        at = (now - timedelta(minutes=minutes)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return json.dumps({"type": "assistant", "timestamp": at, "message": {"content": [{"type": "text", "text": text}]}})

    log.write_text(said_at(9, "Shall I look up the weather?") + "\n"
                   + said_at(2, "Did you set up the app password for harbourmail too?"))
    came = (now - timedelta(minutes=5)).astimezone().isoformat()
    yes = f"[The user sent a message at {came} and it waited until now. It follows.]\nyes"
    posted.hook(json.dumps({"session_id": "s", "prompt": yes, "transcript_path": str(log)}))
    assert said._read()["heard"][-1]["after"] == "Shall I look up the weather?"
    with pytest.raises(FilingError):
        sched.finish(app["id"], said="yes")


@pytest.mark.parametrize("words, which", [
    ("2fa is on for harbourmail now", "fa"), ("made the app password for harbour mail", "app"),
    ("harbourmail is done", ""), ("both done for harbourmail", "fa app"), ("2fa is on for mim now", "")])
def test_naming_the_account_ticks_off_the_one_it_fits(sched, words, which):
    items = dict(zip(("fa", "app"), two(sched), strict=True))
    hears("hello", NOW)
    hears(words, NOW + timedelta(minutes=9))
    for name, item in items.items():
        if name in which.split():
            sched.finish(item["id"], said=words)
        else:
            with pytest.raises(FilingError):
                sched.finish(item["id"], said=words)
            said._save({**said._read(), "asked": {}})


def test_two_go_out_in_one_message_and_done_after_it_says_which(sched):
    fa, app = two(sched)
    [text] = tick(sched, SENT)
    assert text.count("⏰") == 2
    hears("done", SENT + timedelta(hours=3))
    with pytest.raises(FilingError):
        sched.finish(fa["id"], SENT + timedelta(hours=3), said="done")
    hears("the 2fa", SENT + timedelta(hours=4))
    sched.finish(fa["id"], SENT + timedelta(hours=4), said="the 2fa")
    [text] = tick(sched, SENT + timedelta(days=1))
    assert "Still to do (since Mon 21 Dec): Make an app password" in text
    assert "Ticked off: Set up 2FA for the harbourmail email account." in text and "the 2fa" not in text
    assert "it comes back" in text
    [text] = tick(sched, SENT + timedelta(days=2))
    assert "Ticked off" not in text  # said once
    assert sched.reopen(now=SENT + timedelta(days=2, hours=1))["id"] == fa["id"]
    assert sched.reminders()[0]["when"][:10] == "2026-12-24" and len(sched.reminders()) == 2


def test_a_plain_done_right_after_one_reminder_is_enough_and_the_brief_says_so(sched):
    item = sched.remind(SENT.isoformat(), "Call Pelican", now=NOW, until_done=True, about="Pelican")
    hears("hello", NOW)
    tick(sched, SENT)
    posted.record("📅 Something else", SENT + timedelta(minutes=5))
    hears("done", SENT + timedelta(hours=1))
    sched.finish(item["id"], SENT + timedelta(hours=1), said="done")
    line = "Ticked off: Call Pelican."
    assert sched.ticked_off(SENT + timedelta(hours=21)) == [line]
    assert sched.ticked_off(SENT + timedelta(hours=45)) == []
    assert brief._section("Reminders", [line])


def test_a_shortened_one_shows_what_it_was_and_comes_back_whole(sched):
    item = sched.remind(SENT.isoformat(), "Buy milk and stamps", now=NOW, until_done=True)
    hears("hello", NOW)
    hears("got the milk", NOW + timedelta(minutes=5))
    sched.change(item["id"], text="Buy stamps", said="got the milk", now=NOW)
    [text] = tick(sched, SENT)
    assert "It was: Buy milk and stamps." in text
    assert "It was" not in tick(sched, SENT + timedelta(days=1))[0]
    assert sched.reopen(item["id"])["text"] == "Buy milk and stamps"


def test_right_after_setting_one_it_can_be_put_right_but_not_ticked_off(sched):
    hears("remind me tomorrow to call the bank about the card", NOW)
    item = sched.remind(SENT.isoformat(), "Call the bank about the card", now=NOW, until_done=True, about="bank")
    said.made(item["id"], NOW + timedelta(seconds=20))
    hears("no, never mind", NOW + timedelta(minutes=1))
    with pytest.raises(FilingError):
        sched.finish(item["id"], said="no, never mind")
    said._save({**said._read(), "asked": {}})
    sched.cancel(item["id"], said="no, never mind")
    assert sched.reminders() == []


def test_a_new_time_or_added_words_need_no_words_of_the_owner(sched):
    item = sched.remind(SENT.isoformat(), "Call the bank", now=NOW, until_done=True)
    sched.change(item["id"], "2026-12-22T10:00", "Call the bank on 123", now=NOW, said="")


def test_about_must_be_in_the_text(sched):
    with pytest.raises(FilingError, match="about"):
        sched.remind(SENT.isoformat(), "Set up 2FA", now=NOW, until_done=True, about="harbourmail")
    # one that isn't is left out when another is
    assert sched.remind(SENT.isoformat(), "Pay the gym", now=NOW, about="gym, Voltix")["about"] == "gym"


def test_messages_are_kept_without_secrets_and_forgotten(sched):
    for n in range(30):
        said.heard(f"message {n}", NOW + timedelta(minutes=n))
    said.heard("my password=hunter2secret", NOW + timedelta(hours=1))
    text = (config_dir() / said.FILE).read_text()
    assert len(said._read()["heard"]) == said.KEPT and "hunter2secret" not in text
    assert (config_dir() / said.FILE).stat().st_mode & 0o777 == 0o600
    said.forget(NOW + timedelta(minutes=30), lambda at, start: datetime.fromisoformat(at) >= start)
    assert "password" not in (config_dir() / said.FILE).read_text()


def test_a_message_that_names_an_open_reminder_brings_it_along(sched):
    item = sched.remind(SENT.isoformat(), ORDER, now=NOW, until_done=True, about="La Cucina")
    two(sched)
    shown = posted.hook(json.dumps({"prompt": "Go to riverside depot for pelican stuff"}), sched.root)
    assert item["id"] in shown and "harbourmail" not in shown
    assert posted.hook(json.dumps({"prompt": "what's 15% of 80"}), sched.root).count("<") == 2  # only the time
    (sched.root / "reminders.json").write_text("{oops")
    assert posted.hook(json.dumps({"prompt": "pelican"}), sched.root).count("<") == 2


NADIA = "Email Nadia back about the club meetings"
APP = "Make an app password for the harbourmail email account (after the 2FA). Store it well."


def batch(sched):
    items = [sched.remind(SENT.isoformat(), text, now=NOW, until_done=True, about=about) for text, about in (
        (NADIA, "Nadia"), ("Set up 2FA for the harbourmail email account", "harbourmail"), (APP, "harbourmail"))]
    hears("hello", NOW)
    [text] = tick(sched, SENT)
    return items, text


def answers(answer, question, at, tmp_path):
    log = tmp_path / "chat.jsonl"
    log.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": question}]}}))
    posted.hook(json.dumps({"session_id": "s", "prompt": answer, "transcript_path": str(log)}))
    data = said._read()
    data["heard"][-1]["at"] = at.isoformat()
    said._save(data)


@pytest.mark.parametrize("answer, which", [("the 2fa one", 1), ("app password", 2), ("nadia", 0), ("the shop one", None),
                                           ("the account one", None)])
def test_the_answer_to_which_one_picks_the_one_it_fits(sched, tmp_path, answer, which):
    items, _ = batch(sched)
    hears("done", SENT + timedelta(minutes=5))
    answers(answer, "Which one: emailing Nadia, setting up 2FA, or the app password?", SENT + timedelta(minutes=6), tmp_path)
    for n, item in enumerate(items):
        if n == which:
            sched.finish(item["id"], SENT + timedelta(minutes=6), said=answer)
        else:
            with pytest.raises(FilingError):
                sched.finish(item["id"], SENT + timedelta(minutes=6), said=answer)
            said._save({**said._read(), "asked": {}})


def test_a_yes_about_another_account_still_isnt_enough(sched, tmp_path):
    items, _ = batch(sched)
    hears("hello again", SENT + timedelta(minutes=5))
    answers("I set up 2fa tonight", "Did you make the app password for harbourmail?", SENT + timedelta(minutes=6), tmp_path)
    for item in items:
        with pytest.raises(FilingError):
            sched.finish(item["id"], SENT + timedelta(minutes=6), said="I set up 2fa tonight")


@pytest.mark.parametrize("words, which", [("done 2", {1}), ("1 and 3", {0, 2}), ("the second one", {1}), ("3 is done", {2}),
                                          ("done", set()), ("done at 2 with the shop", set())])
def test_the_lines_of_a_batch_are_numbered_and_the_number_is_enough(sched, words, which):
    items, text = batch(sched)
    assert "⏰ 1. Email Nadia" in text and "⏰ 3. Make an app password" in text
    hears("whats the weather", SENT + timedelta(minutes=30))  # the number still counts a message later
    hears(words, SENT + timedelta(hours=1))
    for n, item in enumerate(items):
        if n in which:
            sched.finish(item["id"], SENT + timedelta(hours=1), said=words)
        else:
            with pytest.raises(FilingError):
                sched.finish(item["id"], SENT + timedelta(hours=1), said=words)
            said._save({**said._read(), "asked": {}})


def test_one_reminder_alone_has_no_number(sched):
    sched.remind(SENT.isoformat(), "Call Bakery", now=NOW, until_done=True)
    assert tick(sched, SENT) == ["⏰ Call Bakery"]


def test_undo_right_after_a_yes_to_a_suggestion_cancels_that_reminder(sched):
    from black_box import suggestions

    now = datetime.now()
    when = (now + timedelta(days=3)).isoformat(timespec="minutes")
    suggestions.add(sched.store, "add_reminder", "Remind you? (yes / no)", {"when": when, "text": "Pay the gym"}, "k")
    posted.hook(json.dumps({"session_id": "s", "prompt": "yes"}))
    suggestions.answer(sched.store, "", True)
    [item] = sched.reminders()
    posted.hook(json.dumps({"session_id": "s", "prompt": "actually undo that"}))
    sched.cancel(item["id"], said="actually undo that")
    assert sched.reminders() == []


def test_what_they_named_themselves_isnt_repeated_in_the_brief(sched):
    item = sched.remind(SENT.isoformat(), "Call Bakery", now=NOW, until_done=True, about="Bakery")
    hears("called bakery", SENT)
    sched.finish(item["id"], SENT, said="called bakery")
    assert sched.ticked_off(SENT + timedelta(hours=1)) == []


PICKUP = "Collect the lamp from Nordlys, Harbour Road (order N7, already paid). Ask for a gift receipt."


def pickup(sched):
    """The order's reminder went out, and the owner answers with another place for it."""
    old = sched.remind(SENT.isoformat(), PICKUP, now=NOW, until_done=True, about="lamp")
    sched.remind(SENT.isoformat(), "Email Nina about the club", now=NOW, until_done=True, about="Nina")
    said._save({**said._read(), "made": {}})
    hears("hello", NOW)
    hears("Go to the central depot for the nordlys stuff. Ask for Tom.", SENT + timedelta(minutes=5))
    return old


@pytest.mark.parametrize("question", [
    "", "Shall I cancel the old reminder and set a new one?", "Do you want me to update it? Say yes and I'll change the reminder.",
    "Should I cancel the old Nordlys reminder?"])
def test_a_bare_yes_replaces_a_reminder_even_once_the_new_one_is_there(sched, tmp_path, question):
    old = pickup(sched)
    at = SENT + timedelta(minutes=6)
    answers("Yes", question, at, tmp_path)
    new = sched.remind((SENT + timedelta(days=1)).isoformat(), "Collect the lamp from Nordlys at the central depot. Ask for Tom.",
                       now=at, until_done=True, about="lamp, Nordlys")
    said.made(new["id"], at + timedelta(seconds=20))
    sched.cancel(old["id"], said="Yes", now=at + timedelta(seconds=30))
    assert old["id"] not in [r["id"] for r in sched.reminders()] and len(sched.reminders()) == 2


@pytest.mark.parametrize("question", [
    "Want me to look up the weather?", "Shall I tick off the reminder to email Nina?", "Nordlys wrote to you.",
    "Shall I cancel the Nina reminder or the Nordlys one?"])
def test_a_bare_yes_to_something_else_closes_nothing(sched, tmp_path, question):
    old = pickup(sched)
    answers("yes", question, SENT + timedelta(minutes=6), tmp_path)
    with pytest.raises(FilingError):
        sched.cancel(old["id"], said="yes", now=SENT + timedelta(minutes=6))


def test_a_refusal_gives_the_question_and_any_yes_to_it_settles_it(sched, tmp_path):
    old = pickup(sched)
    at = SENT + timedelta(hours=2)
    answers("yes", "Anything else?", at, tmp_path)
    with pytest.raises(FilingError) as refused:
        sched.cancel(old["id"], said="yes", now=at)
    question = 'Do you mean this one: "Collect the lamp from Nordlys, Harbour Road (order N7, already paid)"?'
    assert question in str(refused.value) and "change_reminder" in str(refused.value)
    answers("yes", "Sorry, which one?", at + timedelta(minutes=1), tmp_path)  # even when the chat asked it badly
    sched.cancel(old["id"], said="yes", now=at + timedelta(minutes=1))
    assert [r["text"] for r in sched.reminders()] == ["Email Nina about the club"]


def test_no_the_other_one_isnt_a_yes_to_the_one_asked_about(sched, tmp_path):
    old = pickup(sched)
    at = SENT + timedelta(hours=2)
    hears("that is sorted", at)
    with pytest.raises(FilingError):
        sched.finish(old["id"], at, said="that is sorted")
    answers("no, the other one", "Is this one done: the lamp?", at + timedelta(minutes=1), tmp_path)
    with pytest.raises(FilingError):
        sched.finish(old["id"], at + timedelta(minutes=1), said="no, the other one")
