"""What the owner waits for from others: it closes only on proof, is said once when it comes and once when it is late, and
nothing an email says decides what is closed or where an errand goes."""

import json
from datetime import date, datetime, timedelta

import pytest
from test_errand_next import ended
from test_mail import OWNER, World
from tests_mail import mail

from black_box import brief, errands, forget, jobs, loose_ends, mentions, offers, suggestions
from black_box import mail as post
from black_box.cli import main
from black_box.errand_runner import RUN, chat, next_step
from black_box.errand_runner.session import _awaits
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 21, 11, 0)  # a Monday
DAY = timedelta(days=1)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    errands.check(s, NOW - 90 * DAY, lambda t: True)
    return s


@pytest.fixture
def started(monkeypatch):
    found = []
    monkeypatch.setattr(offers, "available", lambda: True)
    monkeypatch.setattr(loose_ends, "launch", lambda folder: found.append(folder) or "pid 1")
    return found


def tick(store, now=NOW, ok=True):
    sent = []
    loose_ends.check(store, now, lambda t: (sent.append(t) or True) if ok else False)
    return sent


def refund(store, total=18.40, merchant="Example Shop", at=NOW + DAY, order="", currency="EUR", key="k1", state="filed", **more):
    row = {"key": key, "state": state, "merchant": merchant, "date": at.date().isoformat(), "total": -total,
           "currency": currency, "order": order, "invoice": "", "file": f"receipts/{key}.md", "received": at.isoformat(),
           "at": at.isoformat(), **more}
    with (store.root / "mail-receipts.jsonl").open("a") as fh:
        fh.write(json.dumps(row) + "\n")


def kettle(store, **more):
    return loose_ends.add(store, "Example Shop", "kettle", **{"kind": "refund", "amount": 18.40, "now": NOW, **more})


def enquiry(store, **more):
    return loose_ends.add(store, "Sam Borg", **{"what": "your enquiry", "days": 1, "business_days": True, "now": NOW,
                                                                "email": "sam@borg.example", **more})


def answer(store, at=NOW + DAY, sender="Sam Borg", address="sam@borg.example", subject="Re: parking", **more):
    return mail(store, [], at=at, sender=sender, **{"from": address, "subject": subject, **more})


def open_ones(store):
    return [w["who"] for w in loose_ends._state(store)["waits"] if w["state"] == "open"]


# refunds

@pytest.mark.parametrize("got", [{}, {"merchant": "EXAMPLE SHOP LTD"}, {"order": "123-4567", "merchant": "Example"}])
def test_a_refund_that_came_is_said_once(store, got):
    kettle(store, reference="order 123-4567" if "order" in got else "")
    assert tick(store) == []
    refund(store, **got)
    assert tick(store, NOW + DAY) == ["✅ Example Shop refunded the kettle, EUR 18.40."]
    assert tick(store, NOW + DAY) == [] and tick(store, NOW + 60 * DAY) == [] and open_ones(store) == []


@pytest.mark.parametrize("written, letters", [("€", "EUR"), (" eur ", "EUR"), ("euros", "EUR"), ("", "EUR"), ("$", "USD"),
                                              ("£", "GBP")])
def test_a_currency_is_kept_as_receipts_have_it(store, written, letters):
    assert kettle(store, currency=written)["currency"] == letters
    refund(store, currency=letters)
    assert tick(store, NOW + DAY) == [f"✅ Example Shop refunded the kettle, {letters} 18.40."] and open_ones(store) == []


def test_a_wait_kept_with_a_sign_is_read_with_its_letters(store):
    kettle(store)
    path = store.root / loose_ends.FILE
    path.write_text(path.read_text().replace('"EUR"', '"€"'))
    assert loose_ends.listed(store)[0]["amount"] == "EUR 18.40"
    refund(store, currency="USD")
    assert tick(store, NOW + DAY) == [] and open_ones(store) == ["Example Shop"]
    refund(store, key="k2")
    assert tick(store, NOW + DAY) == ["✅ Example Shop refunded the kettle, EUR 18.40."]


def test_a_currency_that_cant_be_read_is_refused_in_the_chat_and_asked_about_from_an_errand(store):
    with pytest.raises(FilingError, match="three letters"):
        kettle(store, currency="beans")
    run = {"id": ended(store, {"outcome": "done"}, NOW, name="Return").name, "dry_run": False}
    awaits = {"who": "Example Shop", "kind": "refund", "what": "the kettle", "amount": 18.40}
    assert loose_ends.from_errand(store, run, {"outcome": "done", "awaits": {**awaits, "currency": "beans"}}, NOW)
    refund(store)
    assert tick(store, NOW + DAY) == ["Example Shop refunded EUR 18.40. Is that the money for the kettle? (yes / no)"]


def test_what_a_mail_alert_said_isnt_repeated(store):
    kettle(store)
    mail(store, [], at=NOW + DAY, important=True, msgid="k1", summary="They refunded EUR 18.40.")
    refund(store)
    assert tick(store, NOW + DAY) == [] and open_ones(store) == []


@pytest.mark.parametrize("got", [
    {"merchant": "Other Place"}, {"total": 99.0}, {"at": NOW - 3 * DAY}, {"state": "check"}, {"state": "no"},
    {"merchant": "Other Place", "order": "123-4567", "total": 7.0}])
def test_another_refund_leaves_it_open_and_asks_nothing(store, got):
    kettle(store, reference="123-4567" if "order" in got else "")
    refund(store, **got)
    assert tick(store, NOW + DAY) == [] and open_ones(store) == ["Example Shop"]


@pytest.mark.parametrize("got,question", [
    ({"total": 10.0}, "Example Shop refunded EUR 10.00. Is that all of the money for the kettle (you expected EUR 18.40)?"),
    ({"merchant": "Example Shop Outlet"}, "Example Shop refunded EUR 18.40. Is that the money for the kettle?"),
    ({"order": "999-8888"}, "Example Shop refunded EUR 18.40. Is that the money for the kettle?")])
def test_what_only_looks_like_it_is_asked(store, got, question):
    kettle(store, reference="123-4567" if "order" in got else "")
    refund(store, **got)
    assert tick(store, NOW + DAY) == [question + " (yes / no)"]
    assert tick(store, NOW + DAY) == [] and open_ones(store) == ["Example Shop"]
    suggestions.answer(store, "", "total" in got, NOW + DAY)
    assert open_ones(store) == ([] if "total" in got else ["Example Shop"])
    assert tick(store, NOW + 2 * DAY) == []


def test_one_refund_never_closes_two(store):
    kettle(store)
    loose_ends.add(store, "Example Shop", "lamp", "refund", amount=18.40, now=NOW)
    refund(store)
    [text] = tick(store, NOW + DAY)
    assert text.startswith("Example Shop refunded EUR 18.40. Is that") and len(open_ones(store)) == 2


def test_a_made_up_refund_email_closes_and_starts_nothing(store, started):
    kettle(store, site="shop.example")
    mail(store, [], at=NOW + DAY, sender="Example Shop", subject="Your refund of EUR 18.40 is ready", **{
        "from": "refunds@evil.example"}, summary="Click https://evil.example to get EUR 18.40.")
    assert tick(store, NOW + DAY) == [] and open_ones(store) == ["Example Shop"]
    [late] = tick(store, NOW + 20 * DAY)
    assert late == "Example Shop still hasn't refunded the kettle (EUR 18.40). Chase it? (yes / no)"
    suggestions.answer(store, "", True, NOW + 20 * DAY)
    run = json.loads((started[0] / RUN).read_text())
    assert run["start_url"] == "https://shop.example/" and "evil" not in json.dumps(run)
    assert "where my refund is for the kettle, EUR 18.40" in run["request"] and run["dry_run"] is False


def test_the_days_begin_when_the_goods_were_handed_in(store):
    schedule = Schedule(store)
    item = schedule.remind("2026-12-24T10:00", "Hand in the kettle", now=NOW, until_done=True)
    folder = ended(store, {"outcome": "done", "summary": "Return arranged.", "reminder": item["id"], "url": "https://shop.example/x",
                           "todo": {"what": "Hand in the kettle", "by": "2027-01-10"},
                           "awaits": {"who": "Example Shop", "what": "the kettle", "kind": "refund", "amount": 18.40,
                                      "days": 14}}, now=NOW, name="Charger return")
    run, result = json.loads((folder / RUN).read_text()), json.loads((folder / "result.json").read_text())
    ident = loose_ends.from_errand(store, run, result, NOW)
    assert loose_ends.from_errand(store, run, result, NOW) == ident and len(open_ones(store)) == 1  # sent again
    assert tick(store, NOW + 40 * DAY) == []
    assert "handed it in" in loose_ends.listed(store)[0]["starts_when"]
    schedule.finish(item["id"], now=datetime(2026, 12, 30, 17, 0))
    assert loose_ends.listed(store)[0]["expected_by"] == "2027-01-16"  # 14 days, and three for the post and the bank
    assert tick(store, datetime(2027, 1, 16, 12, 0)) == []
    assert "Chase it?" in tick(store, datetime(2027, 1, 17, 12, 0))[0]
    schedule.reopen(item["id"], now=datetime(2027, 1, 17, 13, 0))
    assert "expected_by" not in loose_ends.listed(store)[0]


def test_an_ended_errand_can_be_added_later_from_the_command_line(store, capsys):
    ended(store, {"outcome": "done", "summary": "Return arranged.", "url": "https://shop.example/x"}, name="Charger return")
    item = Schedule(store).remind("2099-12-24T10:00", "Hand in the kettle")
    args = ["--data", str(store.root), "waiting", "add", "Example Shop", "the kettle", "--kind", "refund", "--amount", "18.40",
            "--days", "14", "--errand", "Charger return"]
    assert main([*args, "--reminder", "nope"]) == 1
    assert main([*args, "--reminder", item["id"]]) == 0
    assert "Example Shop: the kettle, EUR 18.40, once you've handed it in" in capsys.readouterr().out
    [w] = loose_ends._state(store)["waits"]
    assert w["site"] == "shop.example" and w["since"].startswith("2027-03-01")  # the errand's own day
    assert main(["--data", str(store.root), "waiting", "came", "kettle"]) == 0 and open_ones(store) == []


# answers

@pytest.mark.parametrize("wait,got", [({}, {}), ({"email": "", "site": "www.borg.example"}, {"address": "office@mail.borg.example"}),
                                      ({"email": "sam@gmail.com"}, {"address": "sam@gmail.com"})])
def test_an_answer_from_where_it_was_sent_closes_it(store, wait, got):
    enquiry(store, **wait)
    r = answer(store, summary="There is room on Friday.", **got)
    assert tick(store, NOW + DAY) == ["✅ Sam Borg answered your enquiry. There is room on Friday."]
    assert open_ones(store) == [] and r["id"] in post.read_state()["reported"]


def test_an_answer_told_as_mail_isnt_said_again(store):
    enquiry(store)
    answer(store, important=True)
    assert tick(store, NOW + DAY) == [] and open_ones(store) == []


@pytest.mark.parametrize("got", [
    {"auto": True}, {"forged": True}, {"address": "noreply@borg.example"}, {"at": NOW - DAY}, {"address": OWNER},
    {"address": "news@borg.example", "bulk": True, "subject": "Our winter sale"}, {"address": "x@else.example", "sender": "Eve"},
    {"at": NOW + timedelta(minutes=2), "subject": "Thank you for your enquiry"},
    {"at": NOW + timedelta(minutes=2), "summary": "They received your message and will reply within a working day."}])
def test_what_is_no_answer_leaves_it_open(store, got):
    enquiry(store)
    answer(store, **got)
    assert tick(store, NOW + timedelta(hours=1)) == [] and tick(store, NOW + DAY) == []
    assert open_ones(store) == ["Sam Borg"]


def test_an_email_with_no_address_answers_nothing(store):
    enquiry(store, email="")
    answer(store, address="", sender="Eve")
    assert tick(store, NOW + DAY) == [] and open_ones(store) == ["Sam Borg"]


def test_a_shared_mail_domain_proves_nothing_but_the_name_is_asked_about(store):
    enquiry(store, email="sam@gmail.com")
    answer(store, address="other@gmail.com", sender="Someone Else")
    assert tick(store, NOW + DAY) == []
    answer(store, address="sam.borg@gmail.com")
    assert tick(store, NOW + DAY) == [
        "Sam Borg (sam.borg@gmail.com) wrote to you. Is that the answer to your enquiry? (yes / no)"]
    assert suggestions.answer(store, "", True, NOW + DAY)["done"] and open_ones(store) == []


@pytest.mark.parametrize("name", ["gmail.com", "outlook.com", "yahoo.co.uk", "live.com", "hotmail.nl"])
def test_shared_domains(name):
    assert loose_ends.shared(name) and not loose_ends.shared("borg.example")
    assert loose_ends.domain("mail.borg.com.mt") == "borg.com.mt" and loose_ends.domain("a.b.example") == "b.example"


def test_two_waits_on_one_person_are_asked_about(store):
    enquiry(store, what="the boiler")
    enquiry(store, what="the parking")
    answer(store, subject="Re: the parking")
    [text] = tick(store, NOW + DAY)
    assert "about the parking?" in text and len(open_ones(store)) == 2


def test_an_enquiry_promised_within_a_working_day_is_late_the_day_after(store, started):
    friday = datetime(2026, 12, 18, 16, 0)
    enquiry(store, now=friday, email="", site="borg.example")
    assert tick(store, datetime(2026, 12, 21, 20, 0)) == []  # Monday is the working day
    late = datetime(2026, 12, 22, 9, 0)
    assert tick(store, late - timedelta(minutes=1)) == []  # not at night
    assert tick(store, late) == ["Sam Borg still hasn't answered your enquiry. Chase it? (yes / no)"]
    assert tick(store, late + DAY) == []
    assert suggestions.answer(store, "", True, late)["errand"] == "Sam Borg chase"
    # what the chase was promised is a new date for the same wait
    folder = started[0]
    run = {**json.loads((folder / RUN).read_text())}
    loose_ends.from_errand(store, run, {"outcome": "done", "awaits": {"who": "Borg Ltd", "kind": "answer", "days": 3}}, late)
    assert open_ones(store) == ["Sam Borg"] and tick(store, late + 3 * DAY) == []
    assert len(tick(store, late + 4 * DAY)) == 1


def test_a_person_is_chased_with_an_email_the_owner_sends(store, started):
    loose_ends.add(store, "the landlord", "the boiler", now=NOW)
    assert loose_ends.listed(store)[0]["expected_by"] == "2026-12-26" and loose_ends.listed(store)[0]["nobody_said_how_long"]
    assert tick(store, NOW + 6 * DAY) == ["The landlord still hasn't answered about the boiler. Chase it? (yes / no)"]
    got = suggestions.answer(store, "", True, NOW + 6 * DAY)
    assert "email" in got["write"] and "the boiler" in got["write"] and started == []


def test_no_leaves_it_for_the_digest_only(store):
    enquiry(store)
    assert len(tick(store, NOW + 2 * DAY)) == 1
    suggestions.answer(store, "", False, NOW + 2 * DAY)
    assert tick(store, NOW + 9 * DAY) == []
    assert "**Still waiting**\n- Sam Borg still hasn't answered your enquiry, expected by 22 Dec" in brief.digest(
        store, NOW + 6 * DAY)
    assert "Sam" not in brief.morning(store, Schedule(store), NOW + 6 * DAY)


# one question at a time

def test_a_yes_always_has_one_meaning(store):
    suggestions.add(store, "add_reminder", "Remind you? (yes / no)", {}, "k", NOW + 2 * DAY)
    suggestions.push_new(store, lambda t: True, NOW + 2 * DAY)
    enquiry(store)
    loose_ends.add(store, "Luke", "the tent", now=NOW, by="2026-12-22")
    late = NOW + 2 * DAY
    assert tick(store, late) == []  # another question was asked this minute
    assert len(tick(store, late + timedelta(minutes=12))) == 1
    assert tick(store, late + timedelta(hours=1)) == []  # the second waits for the first
    suggestions.answer(store, "", False, late + timedelta(hours=1))
    assert len(tick(store, late + timedelta(hours=2))) == 1


def test_it_isnt_called_late_while_the_mail_cant_be_read(store):
    enquiry(store)
    post.save_accounts([post.Account(OWNER, "x")])
    assert tick(store, NOW + 2 * DAY) == []
    with post._state() as state:
        state["accounts"][OWNER] = {"ok": True, "checked": (NOW + 2 * DAY).isoformat()}
    assert len(tick(store, NOW + 2 * DAY)) == 1


def test_a_message_that_couldnt_go_is_tried_again(store):
    enquiry(store)
    assert tick(store, NOW + 2 * DAY, ok=False) == [] and suggestions.pending(store, NOW + 2 * DAY) == []
    assert len(tick(store, NOW + 2 * DAY)) == 1
    kettle(store)
    refund(store, at=NOW + 2 * DAY)
    assert tick(store, NOW + 2.5 * DAY) == []  # 23:00
    tick(store, NOW + 3 * DAY, ok=False)
    assert tick(store, NOW + 3 * DAY) == ["✅ Example Shop refunded the kettle, EUR 18.40."]


# after a cancellation

def cancelled(store):
    state = errands._subs_state(store.root)
    state["subscriptions"].append({"merchant": "Streamly", "key": "streamly", "item": "", "account": "", "amount": 9.99, "currency": "EUR",
                                   "period": "monthly", "last_charged": "2026-11-25", "since": "2026-01-01", "told": [], "tell": {}})
    errands._save(store.root / errands.SUBSCRIPTIONS, state)
    errands.forget_subscription(store, "Streamly", NOW)
    assert tick(store) == [] and loose_ends.listed(store) == []


def test_a_charge_after_a_cancellation_is_told(store, started):
    cancelled(store)
    refund(store, -9.99, "Streamly", at=NOW)  # the same day: it crossed
    refund(store, -30.0, "Streamly", at=NOW + 5 * DAY, key="k2", what="A gift card")
    assert tick(store, NOW + 5 * DAY) == []
    refund(store, -9.99, "Streamly", at=NOW + 6 * DAY, key="k3")
    assert tick(store, NOW + 6 * DAY) == [
        "Streamly charged you again after you cancelled: EUR 9.99 on 27 Dec. Ask for it back? (yes / no)"]
    assert tick(store, NOW + 7 * DAY) == []
    suggestions.answer(store, "", True, NOW + 7 * DAY)
    assert "pay back EUR 9.99" in json.loads((started[0] / RUN).read_text())["request"]


def test_a_no_to_that_ends_it_and_a_charge_given_back_is_no_news(store):
    cancelled(store)
    refund(store, -9.99, "Streamly", at=NOW + 3 * DAY, key="k2")
    refund(store, 9.99, "Streamly", at=NOW + 4 * DAY, key="k3")
    assert tick(store, NOW + 4 * DAY) == []
    refund(store, -9.99, "Streamly", at=NOW + 30 * DAY, key="k4")
    assert len(tick(store, NOW + 30 * DAY)) == 1
    suggestions.answer(store, "", False, NOW + 30 * DAY)
    refund(store, -9.99, "Streamly", at=NOW + 60 * DAY, key="k5")
    assert tick(store, NOW + 60 * DAY) == [] and open_ones(store) == []


# the owner's word

def test_the_owner_closes_and_reopens(store):
    enquiry(store)
    kettle(store)
    with pytest.raises(FilingError, match="ask the owner which"):
        loose_ends.mark(store, now=NOW)
    assert "Example Shop" in loose_ends.mark(store, "the money", now=NOW)["what"]
    assert open_ones(store) == ["Sam Borg"]
    assert len(tick(store, NOW + 2 * DAY)) == 1
    loose_ends.mark(store, "", "came", NOW + 2 * DAY)  # "he did"
    assert open_ones(store) == [] and suggestions.pending(store, NOW + 2 * DAY) == []
    loose_ends.mark(store, "", "open", NOW + 2 * DAY)
    assert open_ones(store) == ["Sam Borg"]
    loose_ends.mark(store, "sam", "dropped", NOW + 2 * DAY)
    assert open_ones(store) == [] and len(loose_ends.listed(store, True)) == 2


def test_a_bare_they_did_means_the_one_just_asked_about(store):
    kettle(store)
    enquiry(store)
    tick(store, NOW + 2 * DAY)
    loose_ends.mark(store, "", "came", NOW + 2 * DAY)
    assert open_ones(store) == ["Example Shop"]


def test_stop_telling_me_about_it(store):
    enquiry(store)
    mentions.leave_out(store, "Sam Borg", now=NOW)
    assert tick(store, NOW + 2 * DAY) == [] and loose_ends.digest_lines(store, date(2026, 12, 27)) == []
    mentions.leave_out(store, "Sam Borg", undo=True, now=NOW)
    assert len(tick(store, NOW + 2 * DAY)) == 1


def test_forgetting_takes_what_was_added_then_and_brings_nothing_back(store):
    enquiry(store)
    kettle(store)
    path = store.root / loose_ends.FILE
    was = path.read_text()
    later = NOW + DAY
    loose_ends.add(store, "Secret Shop", "zanzibar", now=later)
    loose_ends.mark(store, "kettle", "came", later)
    left = loose_ends.without(path.read_text(), was, lambda t: forget._since(t, later - timedelta(minutes=5)))
    assert "zanzibar" not in left and "you said so" not in left
    assert [w["state"] for w in json.loads(left)["waits"]] == ["open", "came"]
    assert json.loads(loose_ends.without(path.read_text(), "", lambda t: True))["waits"] == []


def test_a_broken_file_stops_nothing_else(store):
    (store.root / loose_ends.FILE).write_text("{oops")
    assert "Good morning" in brief.morning(store, Schedule(store), NOW)
    brief.digest(store, NOW)
    jobs.tick(store.root, NOW, send=lambda t, **k: True)
    enough = mentions._things(store, mentions._state(store), NOW.date())
    assert isinstance(enough, dict)
    with pytest.raises(FilingError):
        loose_ends.listed(store)


# from the errand

def test_what_finish_is_given_is_cleaned(store):
    assert _awaits(None) == {} and _awaits({"who": ""}) == {}
    assert _awaits({"who": "Example Shop", "kind": "refund", "days": "14", "amount": "x", "by": "soon", "what": ""}) == {
        "who": "Example Shop", "kind": "refund", "days": 14}


@pytest.mark.parametrize("outcome,dry", [("failed", False), ("declined", False), ("ready", False), ("done", True)])
def test_an_errand_that_did_nothing_waits_for_nothing(store, outcome, dry):
    run = {"id": "x", "dry_run": dry}
    assert loose_ends.from_errand(store, run, {"outcome": outcome, "awaits": {"who": "A Shop"}}, NOW) == ""


def test_the_errands_last_message_keeps_it_and_says_nothing_of_it(store):
    folder = ended(store, {"outcome": "done", "summary": "Sent.", "url": "https://borg.example/thanks",
                           "awaits": {"who": "Sam Borg", "kind": "answer", "what": "your enquiry", "days": 1,
                                      "business_days": True}}, name="Enquiry")
    said = []

    class Channel:
        def say(self, text, shot=None):
            said.append(text)
            return True

    run, result = json.loads((folder / RUN).read_text()), json.loads((folder / "result.json").read_text())
    next_step.tell(Channel(), folder, run, result, None, NOW)
    assert said == ["✅ Enquiry: Sent."] and open_ones(store) == ["Sam Borg"]
    assert chat.name_of(folder) == "Enquiry"


def test_the_errands_own_tool_passes_it_on(store):
    import asyncio

    from test_errand_runner import errand, session

    from black_box.errand_runner.tools import build

    folder = errand(store)
    s, _ = session(folder)
    asyncio.run(build(folder, s).call_tool("finish", {
        "outcome": "done", "summary": "Return arranged.", "details": "none",
        "awaits": {"who": "Example Shop", "kind": "refund", "what": "the kettle", "amount": 18.40, "days": 14}}))
    assert json.loads((folder / "result.json").read_text())["awaits"] == {
        "who": "Example Shop", "kind": "refund", "what": "the kettle", "amount": 18.40, "days": 14}


def test_the_mail_poll_marks_automatic_and_forged_mail(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.poll()
    for name, value in (("Auto-Submitted", "auto-replied"), ("Authentication-Results", "mx.example; dmarc=fail"), ("X-Y", "1")):
        world.boxes[OWNER].add(f"From: Sam <sam@borg.example>\r\nSubject: {name}\r\nMessage-ID: <{name}@b>\r\n{name}: {value}"
                               "\r\n\r\nHello".encode())
    from test_mail import NOW as at

    rows = world.poll(at + timedelta(minutes=6))
    assert [(r.get("auto"), r.get("forged")) for r in rows] == [(True, None), (None, True), (None, None)]
