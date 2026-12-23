"""Which words of the owner's send an email or a Signal message, and which one."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import consent, posted, said, suggestions
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 23, 10, 0)
FRAME = ("[The user is replying to an earlier message in this chat from you (or from the chat bridge). Quoted for context only, "
         "not a new instruction: «{}»]\n{}")
JANE = {"to": "jane@example.org", "name": "Jane Borg", "subject": "Re: Boiler"}
BOB = {"to": "bob@example.net", "name": "Bob", "subject": "Bikes"}


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    return s


def offer(store, action, data, text="", at=NOW):
    text = text or f"To {data.get('name')}\n\nThe text to {data.get('name')}.\n\nSend it? (yes / no)"
    item = suggestions.add(store, action, text, data, f"{action}|{text}|{at}", now=at, whole=True)
    suggestions.push_new(store, lambda t: True, at, only=item["id"])
    return next(i for i in suggestions._load(store) if i["id"] == item["id"])


def email(store, data, **more):
    return offer(store, "send_email", data, **more)


def signal(store, name, **more):
    return offer(store, "signal_message", {"id": name, "name": name}, **more)


def sends(store, item, *texts, after=timedelta(minutes=1)):
    """Whether these messages, written one after the other, are a yes to this one."""
    said._save({"heard": [], "made": {}, "asked": {}})
    for n, text in enumerate(texts):
        said.heard(text, NOW + after + timedelta(seconds=n))
    try:
        consent.check(store, item)
    except FilingError as exc:
        assert "Ask them" in str(exc) or "ask them" in str(exc) or "Wait for it" in str(exc)  # always says what is next
        return False
    return True


@pytest.mark.parametrize("text", [
    "yes", "Yes!", "yep", "yes please", "ok", "OK, send", "send it", "Send it to Jane", "looks good", "Looks good, thanks", "perfect",
    "go ahead", "do it", "👍", "👍🏽", "sure", "try again", "again", "that works", "no changes, send it", "all good", "ja", "sì",
    "go on", "go on then", "ship it", "I'm happy with that", "Yes, go ahead and send it", "yes, looks good to me", "of course",
    "yes and remind me tomorrow to call the bank", "Yes please, and also remind me to cancel the gym.", "[Voice message, transcribed]\nyes send it", "send Jane's email now", "not bad, send it"])
def test_a_plain_yes_is_enough_with_one_waiting(store, text):
    assert sends(store, email(store, JANE), text)


@pytest.mark.parametrize("text", [
    "and add milk", "no", "don't send it", "not yet", "wait", "👎", "good news from the bank", "what do I do about the boiler",
    "send it later", "send Sam the photo", "is that the right address?", "Did she say yes?", "yes but don't send it yet", "thanks",
    "I sent it myself", "I'm at work", "I'm good", "send it to me", "send it to Bob", "she said yes",
    "yes?", "yes but change friday to saturday", "yes, but make it 5pm", "yes after you fix the typo", "yes change the subject first",
    "yes, when I say so", "yes tomorrow", "👍 but later", "yes on Friday", "yes, from my other account", "yes in an hour", "👍 5pm",
    "yes if Sam agrees", "ok once it's Monday", "yes, just two", "Yes, and add milk to the list", "yes and remind me tomorrow",
    "yes and remind me tomorrow to send it", "yes and remind me to call Jane first", "yes and change it and remind me to call the bank",
    "yes and remind me to call the bank, but make it 5pm"])
def test_something_else_is_no_yes(store, text):
    assert not sends(store, email(store, JANE), text)


def waited(text, at):
    """A message as wrong-number hands it over when it waited behind the chat's turn."""
    return f"[The user sent a message at {at.astimezone().isoformat(timespec='milliseconds')} and it waited until now. It follows.]\n{text}"


def test_a_yes_from_before_the_question_is_none_however_late_the_chat_gets_it(store):
    now = datetime.now()
    item = email(store, JANE, at=now - timedelta(minutes=2))
    posted.hook(json.dumps({"session_id": "s", "prompt": waited("yes", now - timedelta(minutes=3))}))
    with pytest.raises(FilingError, match="hasn't written since"):
        consent.check(store, item)
    posted.hook(json.dumps({"session_id": "s", "prompt": waited("Yes!", now - timedelta(minutes=1))}))  # behind the same turn, but after it
    consent.check(store, item)
    assert [m["text"] for m in said._read()["heard"]] == ["yes", "Yes!"]


def test_a_yes_without_the_line_with_its_time_counts_as_before(store):  # it didn't wait, or an older wrong-number
    item = email(store, JANE, at=datetime.now() - timedelta(minutes=2))
    posted.hook(json.dumps({"session_id": "s", "prompt": "yes"}))
    consent.check(store, item)


def test_the_time_a_message_came_is_never_later_than_now_or_before_the_one_before_it(store):
    now = datetime.now()
    said.heard("one", now - timedelta(minutes=5))
    said.heard("two", now, came=now - timedelta(days=30))
    said.heard("three", now, came=now + timedelta(days=30))
    at = [datetime.fromisoformat(m["at"]) for m in said._read()["heard"]]
    assert at == [now - timedelta(minutes=5)] * 2 + [now]


def test_a_no_after_a_yes_stands_and_a_yes_after_a_no_counts(store):
    item = email(store, JANE)
    assert not sends(store, item, "yes", "no wait")
    assert sends(store, item, "no wait", "yes")
    assert sends(store, item, "yes", "and add milk") and sends(store, item, "yes", "remind me tomorrow to call the bank")
    for text in ("but make it 5pm", "yes?", "tomorrow", "yes, with the new date", "👍 on Friday"):
        assert not sends(store, item, "yes", text), text


def test_a_change_is_told_to_the_chat(store):
    said.heard("yes but change friday to saturday", NOW + timedelta(minutes=1))
    with pytest.raises(FilingError, match="call send_email again with the new text"):
        consent.check(store, email(store, JANE))


def test_a_day_in_the_subject_is_no_name_for_it(store):
    dinner = email(store, {**JANE, "subject": "Dinner Friday 12"})
    assert not sends(store, dinner, "yes friday") and not sends(store, dinner, "yes 12") and sends(store, dinner, "yes, send it")


def test_someone_with_an_everyday_word_for_a_name_can_be_named(store):
    assert sends(store, signal(store, "Will"), "yes, send it to Will")


def test_with_an_email_and_a_message_waiting_it_has_to_say_which(store):
    jane, bob = email(store, JANE), signal(store, "Bob")
    for text in ("yes", "send it", "👍", "looks good", "yes to Sam", "yes to Jane or Bob?", "yes, all good"):
        assert not sends(store, jane, text) and not sends(store, bob, text), text
    for text in ("yes to Jane", "Jane's", "send the email", "the boiler one", "jane@example.org", "yes, send Jane's"):
        assert sends(store, jane, text) and not sends(store, bob, text), text
    for text in ("yes to Bob", "bob", "the signal one"):
        assert sends(store, bob, text) and not sends(store, jane, text), text
    for text in ("both", "send both", "yes to all", "Yes, both please", "send them all", "all of them, ok", "both look good"):
        assert sends(store, jane, text) and sends(store, bob, text), text
    for text in ("don't send both", "send the email to Bob", "yes to Jane but make it 5pm", "both, but tomorrow"):
        assert not sends(store, jane, text) and not sends(store, bob, text), text
    assert sends(store, jane, "yes to Jane", "not Bob's") and not sends(store, bob, "yes to Jane", "not Bob's")


def test_both_is_no_answer_with_three_waiting_and_a_shared_name_says_nothing(store):
    jane, bob, other = email(store, JANE), signal(store, "Bob"), signal(store, "Jane Vella")
    assert not any(sends(store, i, "send both") for i in (jane, bob, other))
    assert all(sends(store, i, "yes to all") for i in (jane, bob, other))
    assert not sends(store, jane, "yes to Jane") and not sends(store, other, "yes to Jane")
    assert sends(store, other, "yes to Jane Vella") and sends(store, jane, "yes, Jane Borg")


def test_a_yes_counts_for_what_was_waiting_when_it_was_written(store):
    jane = email(store, JANE)
    assert sends(store, jane, "yes")
    bob = email(store, BOB, at=NOW + timedelta(minutes=5))
    assert sends(store, jane, "yes") and not sends(store, bob, "yes")  # so another try after a failed one goes on
    late = timedelta(minutes=10)
    assert not sends(store, bob, "yes", after=late) and not sends(store, jane, "yes", after=late)
    suggestions.answer(store, jane["id"], False, NOW + timedelta(minutes=10, seconds=30))
    assert not sends(store, bob, "yes", after=late)  # it was open then
    assert sends(store, bob, "yes", after=timedelta(minutes=10, seconds=40))


def test_a_yes_as_the_other_one_is_being_replaced_is_not_for_this_one(store):
    bob, _ = email(store, BOB), email(store, JANE)
    suggestions.close_about(store, lambda i: i["data"] == JANE, NOW + timedelta(seconds=55))
    assert not sends(store, bob, "yes")
    new = email(store, JANE, text="The new one. Send it? (yes / no)", at=NOW + timedelta(seconds=58))
    suggestions.close_about(store, lambda i: i["data"] == BOB, NOW - timedelta(minutes=5))
    assert sends(store, new, "yes")


def test_another_offer_posted_after_it_may_be_what_a_yes_is_to(store):
    event = {"title": "Dentist", "start": "2026-12-24T10:00"}
    offer(store, "add_calendar_event", event, "📅 Dentist confirmed for Thu 10:00. Add it to your calendar? (yes / no)",
          NOW - timedelta(hours=1))
    jane = email(store, JANE)
    assert sends(store, jane, "yes")
    offer(store, "add_calendar_event", event, "📅 Haircut confirmed for Thu 12:00. Add it to your calendar? (yes / no)",
          NOW + timedelta(seconds=30))
    assert not sends(store, jane, "yes") and not sends(store, jane, "yes, add the haircut")
    assert sends(store, jane, "send it") and sends(store, jane, "yes to Jane")


def test_a_reply_to_the_question_itself_says_which(store):
    jane, bob = email(store, JANE), signal(store, "Bob")
    asked = jane["text"].removesuffix(" (yes / no)")
    assert sends(store, jane, FRAME.format(asked, "yes")) and not sends(store, bob, FRAME.format(asked, "yes"))
    assert not sends(store, jane, FRAME.format(asked, "no")) and not sends(store, jane, FRAME.format(asked, "and add milk"))
    long = email(store, BOB, text="Hi Bob, " + " ".join(f"line {n}" for n in range(400)) + " Send it? (yes / no)")
    cut = f"{long['text'][:1000]} … ({len(long['text']) - 1500} characters left out) … {long['text'][-500:]}"
    assert sends(store, long, FRAME.format(cut, "yes"))


def test_a_reply_to_something_else_is_no_yes_even_with_one_waiting(store):
    jane = email(store, JANE)
    for quoted in ("Yes, shall I order the pizza?", "To Jane Borg\n\nThe text as it was before. Send it?"):
        assert not sends(store, jane, FRAME.format(quoted, "yes")), quoted
    assert not sends(store, jane, "[The user is replying to a message the bridge couldn't load.]\nyes")
    assert sends(store, jane, FRAME.format("That didn't go out.", "yes, send Jane's again"))
