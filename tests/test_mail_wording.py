"""What the owner sees of their mail on a locked phone: who and what first, each matter once, and nothing wrong."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import errands, mail as mail_module, mailreceipts, money, suggestions
from test_mail import NOW, OTHER, OWNER, World, message
from test_one_matter import charge, verdicts
from tests_mail import mail, parcel


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


@pytest.fixture
def store(world):
    errands.check(world.store, NOW - timedelta(days=90), lambda t: True)
    return world.store


def tick(store, at):
    sent = []
    errands.check(store, at, lambda t: sent.append(t) or True)
    return sent


@pytest.mark.parametrize("name, address, said", [
    ("NO REPLY Example Shop B.V.", "no-reply@example.nl", "Example Shop"),
    ("noreply", "noreply@example.co.uk", "Example"),
    ("returns@example.nl", "returns@example.nl", "Example"), ("", "nina.b@gmail.com", "nina.b@gmail.com"),
    ("Borg, Nina", "nina@uni.example.com", "Nina Borg"), ("DHL EXPRESS", "no-reply@dhl.example", "DHL Express"),
    ("'Nina Borg'", "nina@x.example.com", "Nina Borg"), ("", "", "someone")])
def test_a_sender_is_called_what_a_person_would_call_them(name, address, said):
    assert mail_module.sender({"from_name": name, "from": address}) == said


@pytest.mark.parametrize("name, summary, said", [
    ("Nina Borg", "Nina asks for the photos.", "📧 Nina Borg asks for the photos."),
    ("Nina Borg", "Nina Vella is coming too.", "📧 Nina Borg: Nina Vella is coming too."),  # another Nina
    ("Telco", "Your Telco payment bounced.", "📧 Your Telco payment bounced."),
    ("Town Hall", "They need your form.", "📧 Town Hall: They need your form."),
    ("The Shop", "The shop closes.", "📧 The shop closes."), ("Al", "", "📧 Al: Dinner?")])
def test_the_sender_is_said_once(world, name, summary, said):
    r = {"id": "1", "from_name": name, "from": "x@x.example", "summary": summary, "subject": "Re: Fwd: Dinner?"}
    assert mail_module.push_text(r) == said


def test_a_deadline_the_summary_has_already_isnt_said_again(world):
    r = {"id": "1", "from_name": "Desk", "from": "x@x.example", "summary": "Send the form by 23 December."}
    assert mail_module.push_text({**r, "deadline": "2026-12-23"}) == "📧 Desk: Send the form by 23 December."
    assert "(by Mon 28 Dec)" in mail_module.push_text({**r, "deadline": "2026-12-28"})
    assert "(or it ends 15 days after Sun 13 Dec)" in mail_module.push_text(
        {**r, "deadline": "or it ends 15 days after 2026-12-13"})


def test_the_account_is_named_only_when_there_are_several(world):
    r = {"id": "1", "to": "uni", "from_name": "Desk", "from": "x@x.example", "summary": "The desk is shut."}
    assert mail_module.push_text(r) == "📧 The desk is shut."
    mail_module.save_accounts([mail_module.Account(OWNER, "right"), mail_module.Account(OTHER, "right", "uni")])
    assert mail_module.push_text(r) == "📧 The desk is shut (to uni)."


def test_a_very_long_subject_is_cut_at_a_word():
    said = mail_module.subject_of({"subject": "RE: " + "Something about nothing " * 12})
    assert len(said) <= 111 and said.endswith(("about…", "nothing…", "Something…"))


@pytest.mark.parametrize("written, amount", [
    ("12,50", 12.5), ("1.234,50", 1234.5), ("1,234.50", 1234.5),
    ("1,234", 1234.0), ("1 234,5", 1234.5), ("9.99", 9.99)])
def test_an_amount_written_the_dutch_way_isnt_a_hundred_times_too_much(written, amount):
    [fact] = mail_module.clean_facts([charge("Telco") | {"amount": written}])
    assert fact["amount"] == amount == errands._amount(written)


def test_an_amount_that_isnt_in_the_email_is_left_out(world):
    world.poll()
    for subject, body in (("One", "You pay € 12,50 a month."), ("Two", "You pay € 12,50 a month.")):
        world.boxes[OWNER].add(message("Streamly <billing@streamly.example>", subject, body))
    world.answer = verdicts(One={"facts": [charge("Streamly", 12.5)]}, Two={"facts": [charge("Filmly", 21.5)]})
    one, two = world.poll(now=NOW + timedelta(minutes=5))
    assert one["facts"][0]["amount"] == 12.5 and two["facts"][0]["amount"] == ""


def test_an_account_that_can_be_read_again_is_said_once_and_only_if_it_was_said_to_fail(world):
    world.poll()
    box = world.boxes[OWNER]
    box.password = "changed"
    world.poll(now=NOW + timedelta(minutes=5))
    box.password = "right"
    world.poll(now=NOW + timedelta(minutes=10))
    assert world.sent == []  # a hiccup
    box.password = "changed"
    for minutes in (15, 20, 25, 30):
        world.poll(now=NOW + timedelta(minutes=minutes))
    box.password = "right"
    for minutes in (35, 40):
        world.poll(now=NOW + timedelta(minutes=minutes))
    assert [t[0] for t in world.sent] == ["⚠", "✅"] and "again" in world.sent[1]


def digest(store, now=NOW + timedelta(hours=9)):
    lines, _ = mail_module.digest(store, now)
    filed, _ = mailreceipts.digest_lines(store, now)
    return mail_module.evening_text(store, now, lines, filed) if lines or filed else ""


def test_the_evening_digests_first_line_says_who_and_whether_it_matters(store):
    mail(store, [], sender="Nina Borg", summary="Nina says thanks.", important=False)
    assert digest(store) == "📧 In the mail, nothing urgent: Nina Borg says thanks."
    mail(store, [], sender="Al Vella", summary="Al wants a call.", important=False)
    assert digest(store).splitlines()[0] == "📧 In the mail, nothing urgent: Nina Borg and Al Vella."
    mail(store, [], sender="Town Hall", summary="They need your form.", important=True)
    assert digest(store).splitlines()[0] == "📧 In the mail, worth a look: Town Hall."


def test_the_digest_leaves_out_sign_in_links_adverts_and_receipts_that_were_filed(store):
    mail(store, [], sender="Streamly", summary="A sign-in link.", subject="Your secure link to Streamly",
         important=False, **{"from": "no-reply@streamly.example"})
    mail(store, [], sender="Campus", summary="Campus advertises a sale.", important=False)
    bought = mail(store, [], sender="Example Shop", summary="Your receipt for EUR 12.50.", important=False)
    row = {"key": bought.get("msgid") or bought["id"], "state": "filed", "at": NOW.isoformat(),
           "merchant": "Example Shop", "date": "2026-12-20", "total": 12.5, "currency": "EUR"}
    back = {**row, "key": "other", "merchant": "Shoply", "total": -5.0}
    (store.root / mailreceipts.FILE).write_text(json.dumps(row) + "\n" + json.dumps(back) + "\n")
    assert digest(store) == "🧾 Filed 1 receipt, EUR 12.50 (Example Shop)\n🧾 Money back, EUR 5.00 (Shoply)"


# one matter, one message

def everything(world, facts, at=NOW + timedelta(minutes=5), **more):
    """What is sent for one email from a carrier, by the mail and by the parcels."""
    errands.check(world.store, NOW - timedelta(days=90), lambda t: True)
    world.poll()
    world.boxes[OWNER].add(message("DHL <noreply@dhl.example>", "Parcel"), when=at)
    world.answer = verdicts(Parcel={"important": True, "summary": "Your parcel needs you.", "facts": facts, **more})
    world.poll(now=at)
    world.sent += tick(world.store, at) + tick(world.store, at + timedelta(minutes=31))
    return world.sent


def test_a_parcel_to_collect_by_a_day_is_one_message_and_no_reminder_question(world):
    [text] = everything(world, [parcel("ready") | {"pickup": "Kiosk", "collect_by": "2026-12-24"},
                                {"kind": "deadline", "what": "Collect the parcel", "due": "2026-12-24"}])
    assert text.startswith("📦 Ready to collect: Headphones") and "until Thu 24 Dec" in text
    assert suggestions.pending(world.store, NOW + timedelta(minutes=10)) == []


def test_customs_to_pay_by_a_day_is_the_mails_with_its_reminder(world):
    [text] = everything(world, [parcel("customs"), {"kind": "deadline", "what": "Pay the duty", "due": "2026-12-28"}])
    assert text.startswith("📧 ") and text.endswith("(yes / no)")


# parcels

def test_out_for_delivery_isnt_said_the_day_after(store):
    night = datetime(2026, 12, 20, 22, 30)
    mail(store, [parcel("out_for_delivery")], at=night)
    assert tick(store, night) == []
    assert tick(store, datetime(2026, 12, 21, 9, 30)) == []


def test_a_parcel_delivered_late_in_the_evening_is_said_with_its_day(store):
    mail(store, [parcel("delivered")], at=datetime(2026, 12, 20, 22, 30))
    assert tick(store, datetime(2026, 12, 21, 9, 30)) == ["📦 Delivered yesterday: Headphones from Shop."]


@pytest.mark.parametrize("eta", ["2025-12-23", "2026-12-01", "2028-01-02"])
def test_an_expected_day_that_cant_be_right_is_no_day(store, eta):
    mail(store, [parcel("shipped", eta=eta)])
    tick(store, NOW)
    assert "expected" not in errands.parcels(store, NOW)[0]


def test_a_parcel_due_weeks_ahead_stays_until_after_its_day(store):
    mail(store, [parcel("ordered", eta="2027-01-25")])
    tick(store, NOW)
    [p] = errands.parcels(store, datetime(2027, 1, 24, 10))
    assert "expected_day_has_passed" not in p
    assert errands.arriving(store, date(2027, 1, 24)) == ["📦 Arriving tomorrow: Headphones from Shop (DHL)"]
    assert errands.parcels(store, datetime(2027, 1, 28, 10))[0]["expected_day_has_passed"] is True
    assert errands.parcels(store, datetime(2027, 2, 16, 10)) == []


def test_a_parcel_waiting_to_be_collected_isnt_said_every_morning_for_ever(store):
    mail(store, [parcel("ready")])
    tick(store, NOW)
    assert errands.arriving(store, date(2026, 12, 30)) and not errands.arriving(store, date(2027, 1, 4))


def test_a_delay_isnt_said_twice_in_one_message(store):
    mail(store, [parcel("delayed", eta="2026-12-23")], summary="The shop says your headphones are delayed.")
    [text] = tick(store, NOW + timedelta(minutes=11))
    assert text == "📦 Delayed: Headphones from Shop (DHL), now expected Wed 23 Dec."


# how much was spent

def test_what_was_spent_is_added_up_with_refunds_taken_off_and_currencies_apart(store):
    for merchant, day, amount, currency in (("Example Shop", "2026-12-01", 40, "EUR"),
                                            ("EXAMPLE SHOP", "2026-12-02", 10, "EUR"),
                                            ("Example Shop", "2026-12-03", -15, "EUR"),
                                            ("Cloudly", "2026-12-04", 3, "USD"),
                                            ("Example Shop", "2026-11-30", 99, "EUR")):
        store.file_receipt("", merchant, day, amount, currency, "home")
    got = money.spent(store, date(2026, 12, 1), date(2026, 12, 31), "merchant")
    assert got["in_all"] == {"EUR": 35.0, "USD": 3.0} and got["receipts"] == 4
    assert got["totals"]["EUR"] == {"Example Shop": 35.0}
    assert got["refunds_taken_off"] == {"EUR": 15.0} and got["paid_before_refunds"] == {"EUR": 50.0, "USD": 3.0}
    assert "refunds_taken_off" not in money.spent(store, date(2026, 11, 1), date(2026, 11, 30))
