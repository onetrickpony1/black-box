"""Messages to people over Signal: said to be from the assistant, after a yes, and nothing else is read."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import said, suggestions, texts
from black_box.config import Config, config_dir
from black_box.forget import _since
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 22, 17, 0)
SAM, LUKE = "11111111-aaaa", "22222222-bbbb"
PEOPLE = [{"uuid": SAM, "number": "+35699000001", "name": "Sam Borg"}, {"uuid": LUKE, "number": "+35699000002", "name": "Luke"},
          {"uuid": "3", "number": "+35699000003", "name": "Luke Work"}, {"uuid": "4", "number": "+35699000004", "name": "Me"},
          {"uuid": "5", "number": "+35699000005", "name": "", "profile": {"givenName": "Ana", "familyName": "Vella"}}]


class Phone:
    def __init__(self):
        self.runs, self.sent, self.incoming, self.result, self.chat, self.up = [], [], [], "SUCCESS", [], True
        self.heard = [{"at": NOW.isoformat(), "text": "tell them"}]

    def run(self, args, stdin="", timeout=60):
        self.runs.append(args[0])
        if args[0] == "listContacts":
            return PEOPLE
        if args[0] == "receive":
            if isinstance(self.incoming, Exception):
                raise self.incoming
            came, self.incoming = self.incoming, []
            return came
        self.sent.append((args[-1], stdin))
        return [{"timestamp": 1, "results": [{"type": self.result}]}]

    def post(self, text):
        self.chat.append(text)
        return self.up


@pytest.fixture
def phone(monkeypatch):
    p = Phone()
    monkeypatch.setattr(texts, "_run", p.run)
    monkeypatch.setattr(texts, "program", lambda: "signal-cli")
    monkeypatch.setattr(texts, "account", lambda: "+35699000004")
    monkeypatch.setattr(texts, "load_config", lambda: Config(signal_name="Alex", signal_without_asking=[SAM]))
    monkeypatch.setattr(said, "_read", lambda: {"heard": p.heard})
    return p


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    return s


def came(who, text="ok", at=NOW + timedelta(minutes=2), **more):
    return {"envelope": {"sourceUuid": who, "timestamp": int(at.timestamp() * 1000), "dataMessage": {"message": text, **more}}}


def ask(store, phone, to, text, now=NOW):
    return texts.message(store, to, text, phone.post, now)


def yes(store, phone, at, text="yes", sid=""):
    phone.heard.append({"at": at.isoformat(), "text": text})
    return suggestions.answer(store, sid, True, at)


def test_most_people_are_written_to_only_after_a_yes_to_the_exact_text(store, phone):
    out = ask(store, phone, "luke", "Alex is\nlate")
    assert "Not sent yet" in out and phone.sent == []
    assert phone.chat == ["💬 To Luke: \"🤖 Alex's assistant: Alex is late\" Send it? (yes / no)"]
    done = yes(store, phone, NOW + timedelta(minutes=1))
    assert phone.sent == [(LUKE, "🤖 Alex's assistant: Alex is late")] and "Sent to Luke" in done["done"]


def test_the_question_shows_what_is_sent_markdown_and_all(store, phone):
    text = "Sign up with [the form](https://forms.example/x_1) *today*, <b>4_5</b> `or` not"
    ask(store, phone, "Luke", text)
    assert phone.chat == ["💬 To Luke: \"🤖 Alex's assistant: Sign up with \\[the form\\](https://forms.example/x_1) "
                          "\\*today\\*, <\u2060b>4_5<\u2060/b> \\`or\\` not\" Send it? (yes / no)"]
    yes(store, phone, NOW + timedelta(minutes=1))
    assert phone.sent == [(LUKE, f"🤖 Alex's assistant: {text}")]


def test_nothing_invisible_is_in_a_message_or_a_name(store, phone, monkeypatch):
    turned = "Pay\u202e 05 \u2066euro\u2069 \u200bnow\u00ad\U000e0041\ufeff"
    monkeypatch.setitem(PEOPLE[1], "name", "Lu\u200bke\u202e")
    ask(store, phone, "Luke", turned)
    yes(store, phone, NOW + timedelta(minutes=1))
    assert phone.sent == [(LUKE, "🤖 Alex's assistant: Pay 05 euro now")]
    assert phone.chat == ["💬 To Luke: \"🤖 Alex's assistant: Pay 05 euro now\" Send it? (yes / no)"]
    with pytest.raises(FilingError, match="password"):
        ask(store, phone, "Luke", "the pass\u200bword is hunter2-Xk9!pq")


def test_a_long_message_full_of_signs_is_shown_to_its_end(store, phone):
    ask(store, phone, "Luke", "*" * 690 + " the end")
    assert phone.chat[-1].endswith(' the end" Send it? (yes / no)')
    yes(store, phone, NOW + timedelta(minutes=1))
    assert phone.sent[0][1].endswith(" the end")


def test_a_reply_to_a_question_with_signs_in_it_is_still_a_yes_to_that_one(store, phone):
    ask(store, phone, "Luke", "See [this](https://a.example/x) *now*")
    ask(store, phone, "Ana", "Two")
    sid = next(i["id"] for i in suggestions._load(store) if i["data"]["name"] == "Luke")
    yes(store, phone, NOW + timedelta(minutes=1), f"[The user is replying to your message: «{phone.chat[0]}»]\nyes", sid)
    assert [who for who, _ in phone.sent] == [LUKE]


def test_the_chat_cannot_say_yes_for_the_owner(store, phone):
    ask(store, phone, "Luke", "Does Friday work?")
    sid = suggestions.pending(store, NOW)[0]["id"]
    with pytest.raises(FilingError, match="only their own yes"):
        suggestions.answer(store, sid, True, NOW + timedelta(minutes=1))
    assert phone.sent == [] and suggestions.pending(store, NOW)[0]["id"] == sid
    yes(store, phone, NOW + timedelta(minutes=2), "looks good", sid)
    assert len(phone.sent) == 1


def test_one_yes_never_sends_two_messages(store, phone):
    ask(store, phone, "Luke", "One")
    ask(store, phone, "Ana", "Two")
    luke, ana = (next(i["id"] for i in suggestions._load(store) if i["data"]["name"] == n) for n in ("Luke", "Ana Vella"))
    for sid in (luke, ana):
        with pytest.raises(FilingError, match="who it is to") as told:
            yes(store, phone, NOW + timedelta(minutes=1), sid=sid)
        assert "👍" not in str(told.value)  # a message to a person has no buttons
    assert phone.sent == []
    yes(store, phone, NOW + timedelta(minutes=2), "Ana's", ana)
    assert [who for who, _ in phone.sent] == ["5"]


def test_a_no_or_a_new_text_sends_nothing_of_the_old_one(store, phone):
    ask(store, phone, "Luke", "One")
    ask(store, phone, "Luke", "Two", NOW + timedelta(minutes=1))
    assert len(suggestions.pending(store, NOW + timedelta(minutes=2))) == 1
    yes(store, phone, NOW + timedelta(minutes=2))
    assert [t for _, t in phone.sent] == ["🤖 Alex's assistant: Two"]
    ask(store, phone, "Luke", "Three", NOW + timedelta(minutes=3))
    suggestions.answer(store, "", False, NOW + timedelta(minutes=4))
    assert len(phone.sent) == 1


def test_only_who_the_config_names_is_written_to_at_once_and_never_without_the_owner(store, phone, monkeypatch):
    assert "Sent to Sam Borg" in ask(store, phone, "Sam", "Hello")
    assert phone.sent == [(SAM, "🤖 Alex's assistant: Hello")] and phone.chat == []
    monkeypatch.setattr(said, "_read", lambda: {"heard": [{"at": (NOW - timedelta(hours=2)).isoformat()}]})
    with pytest.raises(FilingError, match="only they can ask"):
        ask(store, phone, "Sam", "Hello")
    assert len(phone.sent) == 1


def test_who_is_meant(store, phone):
    assert texts.find("Ana Vella")["id"] == "5" and texts.find("+35699000001")["id"] == SAM
    with pytest.raises(FilingError, match="nobody called"):
        texts.find("Bob")
    with pytest.raises(FilingError, match="more than one"):
        texts.find("l", [{"id": "1", "name": "L A", "number": ""}, {"id": "2", "name": "L B", "number": ""}])


def test_a_typo_or_an_accent_still_finds_who_is_meant_but_is_never_written_to_unasked(store, phone):
    with pytest.raises(FilingError, match="Close: Luke, Luke Work"):
        ask(store, phone, "Luek", "Hi")
    people = [{"id": "1", "name": "Zoë Ħabib", "number": ""}, {"id": "2", "name": "Mum", "number": ""},
              {"id": "3", "name": "Marta", "number": ""}, {"id": "4", "name": "Maria", "number": ""}]
    assert texts.find("zoe habib", people)["id"] == "1" and texts.find("my mum", people)["id"] == "2"
    assert texts.who_is("Zeo", people)[1] is False
    with pytest.raises(FilingError, match="Close: Marta, Maria"):  # could be either
        texts.who_is("Marya", people)
    assert "Not sent yet" in ask(store, phone, "Sma Borg", "Hi") and phone.sent == []  # Sam is one written to at once
    assert phone.chat[-1].startswith("💬 To Sam Borg: ")


def test_a_yes_that_fails_can_be_said_again(store, phone):
    ask(store, phone, "Luke", "Hi")
    phone.result = "NETWORK_FAILURE"
    with pytest.raises(FilingError, match="still open"):
        yes(store, phone, NOW + timedelta(minutes=1))
    phone.result = "SUCCESS"
    assert "Sent to Luke" in yes(store, phone, NOW + timedelta(minutes=2), "try again")["done"]


def test_without_signal_the_owner_gets_the_text_and_no_command(store, phone, monkeypatch):
    def fails():
        raise texts.SignalError(texts.NOT_SET_UP)

    monkeypatch.setattr(texts, "contacts", fails)
    with pytest.raises(FilingError, match="send themselves") as error:
        ask(store, phone, "Luke", "Hi")
    assert "signal-cli" not in str(error.value) and "signal link" not in str(error.value)


def test_passwords_long_texts_and_a_message_without_its_label_are_not_sent(store, phone):
    for text in ("", "x" * 701, "the password is hunter2-Xk9!pq"):
        with pytest.raises(FilingError):
            ask(store, phone, "Sam", text)
    with pytest.raises(FilingError, match="who is writing"):
        texts._deliver(SAM, "Sam", "Hello, it's me", NOW)
    assert phone.sent == []


def test_a_question_that_cant_be_posted_leaves_nothing_open(store, phone):
    phone.up = False
    with pytest.raises(FilingError, match="couldn't be posted"):
        ask(store, phone, "Luke", "Hi")
    assert suggestions.pending(store, NOW) == []


def test_a_failed_message_says_so_and_can_be_tried_again(store, phone):
    phone.result = "UNREGISTERED_FAILURE"
    with pytest.raises(FilingError, match="didn't go out"):
        ask(store, phone, "Sam", "Hi")
    assert texts._state()["talks"] == {}


def test_only_the_answer_of_who_was_written_to_is_passed_on(store, phone):
    ask(store, phone, "Sam", "Is Friday fine?")
    phone.incoming = [came(LUKE, "a secret"), came(SAM, "in a group", groupInfo={"groupId": "g"}),
                      came(SAM, "older", NOW - timedelta(hours=1)), came(SAM, "Friday is fine"),
                      came(SAM, None, reaction={"emoji": "👍"}), {"envelope": {"sourceUuid": SAM, "typingMessage": {}}}]
    texts.listen(store, phone.post, NOW + timedelta(minutes=3))
    assert phone.chat == ["💬 Sam Borg: \"Friday is fine\"", "💬 Sam Borg: 👍"]
    kept = (config_dir() / texts.STATE).read_text()
    assert "secret" not in kept and "Friday" not in kept and "group" not in kept


def test_it_stops_reading_when_the_owner_writes_themselves_and_after_a_day(store, phone):
    ask(store, phone, "Sam", "Hi")
    own = {"envelope": {"sourceUuid": "4", "syncMessage": {"sentMessage": {"destinationUuid": SAM, "message": "it's me"}}}}
    phone.incoming = [came(SAM, "one"), own, came(SAM, "two")]
    texts.listen(store, phone.post, NOW + timedelta(minutes=3))
    assert phone.chat == ["💬 Sam Borg: \"one\""]
    ask(store, phone, "Sam", "Hi again")
    phone.incoming = [came(SAM, "late", NOW + timedelta(hours=25))]
    texts.listen(store, phone.post, NOW + timedelta(hours=25))
    assert len(phone.chat) == 1


def test_with_nobody_to_hear_from_it_only_looks_now_and_then(store, phone):
    for minute in range(0, 120, 10):
        texts.listen(store, phone.post, NOW + timedelta(minutes=minute))
    assert phone.runs == ["receive"]
    texts.listen(store, phone.post, NOW + timedelta(hours=7))
    assert phone.runs == ["receive"] * 2


def test_an_answer_waits_until_the_chat_can_be_reached(store, phone):
    ask(store, phone, "Sam", "Hi")
    phone.incoming, phone.up = [came(SAM, "yes")], False
    assert texts.listen(store, phone.post, NOW + timedelta(minutes=3)) == []
    phone.up = True
    assert texts.listen(store, phone.post, NOW + timedelta(minutes=4)) == ["an answer from Sam Borg"]
    assert texts.listen(store, phone.post, NOW + timedelta(minutes=5)) == []


def test_a_broken_link_is_told_after_two_days(store, phone):
    texts.listen(store, phone.post, NOW)
    phone.incoming = texts.SignalError("Signal couldn't be reached")
    texts.listen(store, phone.post, NOW + timedelta(hours=7))
    assert texts.problem(NOW + timedelta(hours=8)) == ""
    assert "couldn't be reached" in texts.problem(NOW + timedelta(days=3))


def test_forgetting_ends_the_listening(store, phone):
    ask(store, phone, "Sam", "Hi")
    texts.forget(NOW - timedelta(minutes=5), _since)
    assert texts._state()["talks"] == {} and texts._state()["sent"] == []


def test_what_signal_cli_prints_is_read_and_never_shown_in_an_error(tmp_path, monkeypatch):
    fake = tmp_path / "signal-cli"
    fake.write_text("#!/bin/sh\ncase \"$*\" in *listContacts*) echo '[{\"uuid\":\"u\",\"name\":\"Ana\"}]';;"
                    " *) echo 'private words' >&2; exit 3;; esac\n")
    fake.chmod(0o755)
    monkeypatch.setattr(texts, "program", lambda: str(fake))
    (texts.folder() / "data").mkdir(parents=True)
    (texts.folder() / "data/accounts.json").write_text(json.dumps({"accounts": [{"number": "+1"}]}))
    assert texts.contacts() == [{"id": "u", "name": "Ana", "number": ""}]
    with pytest.raises(texts.SignalError) as err:
        texts._run(["receive"])
    assert "private" not in str(err.value)


# the people whose messages are kept

@pytest.fixture
def remembered(monkeypatch, phone):
    monkeypatch.setattr(texts, "load_config", lambda: Config(signal_name="Alex", signal_without_asking=[SAM],
                                                             signal_remember=[SAM]))
    return phone


def own(who, text, at=NOW, **more):
    return {"envelope": {"sourceUuid": "4", "syncMessage": {"sentMessage": {
        "destinationUuid": who, "message": text, "timestamp": int(at.timestamp() * 1000), **more}}}}


def told(phone, now=NOW):
    return [(m["from"], m["text"]) for m in texts.lately("Sam", now)["messages"]]


def test_only_the_two_sided_chat_with_who_is_remembered_is_kept(store, remembered):
    remembered.incoming = [came(SAM, "When do you land?", NOW - timedelta(hours=2)), own(SAM, "Soon", NOW - timedelta(hours=1)),
                           came(LUKE, "a secret"), own(LUKE, "another"), came(SAM, "in a group", groupInfo={"groupId": "g"}),
                           own(SAM, "to the group", groupInfo={"groupId": "g"}), came(SAM, "look once", viewOnce=True)]
    assert told(remembered) == [("Sam Borg", "When do you land?"), ("the owner", "Soon")]
    kept = (config_dir() / texts.KEPT).read_text()
    assert not any(w in kept for w in ("secret", "another", "group", "look once"))
    assert (config_dir() / texts.KEPT).stat().st_mode & 0o077 == 0
    ask(store, remembered, "Sam", "Alex lands at 10:40")
    assert told(remembered)[-1] == ("you, as the assistant", "🤖 Alex's assistant: Alex lands at 10:40")


def test_nobody_elses_messages_can_be_asked_for_and_only_the_owner_asks(remembered, monkeypatch):
    with pytest.raises(FilingError, match="aren't kept"):
        texts.lately("Luke", NOW)
    monkeypatch.setattr(said, "_read", lambda: {"heard": []})
    with pytest.raises(FilingError, match="only they can ask"):
        texts.lately("Sam", NOW)


def test_kept_messages_go_after_a_week_when_they_disappear_and_when_they_are_deleted(store, remembered):
    first = came(SAM, "old", NOW - timedelta(days=6, hours=23))
    stamp = int(NOW.timestamp() * 1000)
    remembered.incoming = [first, came(SAM, "gone in an hour", NOW, expiresInSeconds=3600), came(SAM, "oops", NOW)]
    assert [t for _, t in told(remembered)] == ["old", "gone in an hour", "oops"]
    texts.listen(store, remembered.post, NOW + timedelta(hours=2))
    kept = (config_dir() / texts.KEPT).read_text()
    assert "old" not in kept and "gone" not in kept and "oops" in kept
    remembered.incoming = [came(SAM, None, NOW + timedelta(minutes=1), remoteDelete={"timestamp": stamp})]
    texts.listen(store, remembered.post, NOW + timedelta(hours=9))
    assert "oops" not in (config_dir() / texts.KEPT).read_text()


def test_an_edit_replaces_and_taking_someone_off_the_list_clears_theirs(store, remembered, monkeypatch):
    stamp = int(NOW.timestamp() * 1000)
    edit = {"envelope": {"sourceUuid": SAM, "timestamp": stamp + 5, "editMessage": {
        "targetSentTimestamp": stamp, "dataMessage": {"message": "at 8", "timestamp": stamp + 5}}}}
    remembered.incoming = [came(SAM, "at 7", NOW), edit]
    assert [t for _, t in told(remembered)] == ["at 8"]
    monkeypatch.setattr(texts, "load_config", lambda: Config(signal_name="Alex"))
    texts.listen(store, remembered.post, NOW + timedelta(minutes=1))
    assert json.loads((config_dir() / texts.KEPT).read_text()) == []


def test_forgetting_takes_out_kept_messages_too(remembered):
    remembered.incoming = [came(SAM, "early", NOW - timedelta(hours=3)), came(SAM, "late", NOW)]
    told(remembered)
    texts.forget(NOW - timedelta(minutes=10), _since)
    assert [t for _, t in told(remembered)] == ["early"]
