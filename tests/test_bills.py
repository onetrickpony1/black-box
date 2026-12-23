"""Unpaid bills from the mail: kept until something shows they were paid, and nothing made up."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import bills, brief, mailreceipts
from black_box.mail import body_text
from black_box.store import FilingError, Store
from tests_mail import mail

NOW = datetime(2026, 12, 14, 10, 0)


@pytest.fixture
def world(tmp_path, monkeypatch):
    class World:
        store = Store(tmp_path / "box")
        n = 0

        def __init__(self):
            self.texts, self.answers, self.sent = {}, {}, []

        def email(self, subject, text, at=NOW, sender="Nordtel", address="noreply@nordtel.example", answer=None, **extra):
            r = mail(self.store, [], at=at, sender=sender, subject=subject, **{"from": address, "bulk": True, **extra})
            self.texts[r["id"]] = mailreceipts.Email(r["id"], "owner@example.com", at, sender, address, subject, text)
            self.answers[subject] = answer
            return r

        def ask(self, prompt, model, timeout=0):
            out = []
            for n, block in enumerate(prompt.split('<email id="e')[1:], 1):
                subject = block.split("Subject: ")[1].splitlines()[0]
                if self.answers[subject]:
                    out.append({"id": f"e{n}", **self.answers[subject]})
            return json.dumps(out)

        def check(self, now=NOW, ok=True):
            self.sent = []
            bills.check(self.store, now, lambda t: (self.sent.append(t) or True) if ok else False, ask=self.ask)
            return self.sent

    w = World()
    w.store.init()
    monkeypatch.setattr(mailreceipts, "_fetch", lambda todo, connect: [w.texts[k] for k in todo])
    return w


def unpaid(amount=48.75, **kw):
    return {"kind": "unpaid", "company": "Nordtel", "what": "internet", "amount": amount, "currency": "EUR", **kw}


def test_a_failed_direct_debit_is_told_once_and_stays_in_the_brief(world):
    world.email("Welcome", "Hello", at=NOW - timedelta(days=30))
    world.email("Herinnering niet betaalde factuur", "Betaal € 48,75", answer=unpaid(failed=True, retry="2026-12-19"))
    assert world.check() == ["💸 Payment failed: Nordtel (internet), EUR 48.75, they try again on Sat 19 Dec. Tell me when "
                             "it's paid, or if it isn't yours."]
    assert world.check(NOW + timedelta(minutes=5)) == []
    assert "**Unpaid**\n- 💸 Nordtel (internet), EUR 48.75, they try again on Sat 19 Dec" in brief.morning(
        world.store, __import__("black_box.schedule", fromlist=["Schedule"]).Schedule(world.store), NOW)


def test_a_message_waits_for_the_morning_and_for_wrong_number(world):
    night = NOW.replace(hour=3)
    world.email("Unpaid invoice", "EUR 48.75", at=night, answer=unpaid())
    assert world.check(night) == []
    assert world.check(NOW, ok=False) == []
    assert len(world.check(NOW + timedelta(minutes=5))) == 1


def test_a_sender_never_heard_of_comes_with_a_warning_and_important_mail_isnt_told_twice(world):
    world.email("Final notice", "EUR 180.00 file 778201", sender="Collect", address="x@collect.example",
                answer=unpaid(180, company="Gym", via="Collect", refs=["778201"], last_warning=True, due="2026-12-18"))
    [text] = world.check()
    assert "check it's real before you pay" in text and "Collect is collecting it. They call it the last" in text
    world.email("Unpaid: rent", "EUR 900.00", answer=unpaid(900, company="Landlord"), important=True)
    assert world.check() == [] and len(bills.listed(world.store)) == 2


@pytest.mark.parametrize("before, address, known", [
    ("friend@gmail.com", "voltix.billing@gmail.com", False), ("voltix.billing@gmail.com", "Voltix.Billing@gmail.com", True),
    ("news@mynordtel.example", "x@nordtel.example", False), ("news@mail.nordtel.example", "x@nordtel.example", True),
    ("x@nordtel.example.evil.example", "x@nordtel.example", False), ("sam@shop.co.uk", "x@other.co.uk", False),
    ("friend@gmail.com", "", False), ("", "", False)])
def test_only_a_sender_who_wrote_before_comes_without_a_warning(world, before, address, known):
    world.email("Hello", "Hello", at=NOW - timedelta(days=30), address=before)
    world.email("Final notice", "EUR 180.00", sender="Voltix", address=address, answer=unpaid(180, company="Voltix"))
    [text] = world.check()
    assert ("check it's real before you pay" not in text) is known


def test_a_forged_or_junk_email_makes_nobody_known(world):
    world.email("Hello", "Hello", at=NOW - timedelta(days=30), forged=True)
    world.email("Hello again", "Hello", at=NOW - timedelta(days=29), labels=["\\Spam"])
    world.email("Final notice", "EUR 180.00", answer=unpaid(180))
    assert "check it's real" in world.check()[0]


def test_a_stranger_who_writes_about_a_bill_that_is_real_comes_with_a_warning(world):
    world.email("Welcome", "Hello", at=NOW - timedelta(days=30))
    world.email("Unpaid invoice", "EUR 48.75", answer=unpaid())
    assert "check it's real" not in world.check()[0]
    later = NOW + timedelta(days=2)
    world.email("Final notice", "EUR 48.75", at=later, address="nordtel@gmail.com", answer=unpaid(last_warning=True))
    assert "check it's real before you pay" in world.check(later)[0]


def test_an_amount_or_number_not_in_the_email_doesnt_count(world):
    world.email("Unpaid invoice", "Please pay.", answer=unpaid(99, refs=["INV-12345"]))
    world.check()
    [bill] = bills.listed(world.store)
    assert "amount" not in bill and "references" not in bill


def test_reminders_about_one_bill_are_one_and_two_bills_are_two(world):
    for n, (text, amount, what, ref) in enumerate([("48,75 F-1001", 48.75, "internet", "F-1001"),
                                                   ("60,00 F-1001", 60, "internet", "F-1001"),  # with costs added
                                                   ("29,40", 29.4, "mobile", "")]):
        world.email(f"Unpaid invoice {n}", text, at=NOW + timedelta(hours=n),
                    answer=unpaid(amount, what=what, refs=[ref] if ref else []))
    world.check(NOW + timedelta(hours=3))
    assert sorted((b["what"], b["amount"], b["reminders"]) for b in bills.listed(world.store)) == [
        ("internet", 60.0, 2), ("mobile", 29.4, 1)]


def test_the_same_amount_next_month_is_a_new_bill(world):
    world.email("Unpaid 1", "29,40", at=NOW - timedelta(days=32), answer=unpaid(29.4, retry="2026-11-17"))
    world.email("Unpaid 2", "29,40", answer=unpaid(29.4, retry="2026-12-19"))
    bills.backfill(world.store, date(2026, 11, 1), NOW, ask=world.ask)
    assert [(b["state"], b["reminders"]) for b in bills.listed(world.store, True)] == [("unpaid", 1), ("dropped", 1)]


def test_an_email_or_a_receipt_shows_it_was_paid(world, tmp_path):
    world.email("Unpaid invoice", "EUR 48.75", answer=unpaid())
    world.check()
    world.email("Bedankt voor uw betaling", "€ 48,75", at=NOW + timedelta(days=1), answer={
        **unpaid(), "kind": "paid"})
    assert world.check(NOW + timedelta(days=1)) == ["✅ Paid: Nordtel (internet), EUR 48.75."]
    assert bills.brief_lines(world.store, NOW.date()) == []
    world.email("Unpaid again", "EUR 12.00", at=NOW + timedelta(days=2), answer=unpaid(12, what="mobile"))
    world.check(NOW + timedelta(days=2))
    slip = tmp_path / "slip.txt"
    slip.write_text("x")
    world.store.file_receipt(str(slip), "Nordtel", "2026-12-10", 12.0)  # before the reminder: another payment
    assert world.check(NOW + timedelta(days=2)) == []
    world.store.file_receipt(str(slip), "Nordtel", "2026-12-17", 12.0)
    assert world.check(NOW + timedelta(days=3)) == ["✅ Paid: Nordtel (mobile), EUR 12.00."]


def paid(amount=48.75, **kw):
    return {**unpaid(amount, **kw), "kind": "paid"}


def test_a_part_payment_leaves_the_rest_unpaid(world):
    world.email("Payment reminder", "Invoice F-1001 EUR 300.00", answer=unpaid(300, refs=["F-1001"]))
    world.check()
    day = NOW + timedelta(days=1)
    world.email("Payment received", "EUR 50.00 on invoice F-1001", at=day, answer=paid(50, refs=["F-1001"]))
    assert world.check(day) == ["💸 Part paid: Nordtel (internet), EUR 50.00. EUR 250.00 is still unpaid."]
    assert bills.brief_lines(world.store, day.date()) == ["💸 Nordtel (internet), EUR 250.00"]
    [bill] = bills.listed(world.store)
    assert bill["amount"] == 250 and bill["paid_of_it_before"] == "EUR 50.00 on 2026-12-15"
    world.email("Betaling ontvangen", "EUR 50,00 F-1001", at=day + timedelta(hours=3), answer=paid(50, refs=["F-1001"]))
    assert world.check(day + timedelta(hours=3)) == [] and bills.listed(world.store)[0]["amount"] == 250  # the same payment
    later = NOW + timedelta(days=9)
    world.email("Thank you for your payment", "EUR 250.00 F-1001", at=later, answer=paid(250, refs=["F-1001"]))
    assert world.check(later) == ["✅ Paid: Nordtel (internet), EUR 250.00."] and bills.listed(world.store) == []


@pytest.mark.parametrize("amount, text", [(300, "EUR 300.00"), (312.5, "EUR 312.50"), (None, "")])  # with costs, or not said
def test_a_whole_payment_closes_the_bill(world, amount, text):
    world.email("Payment reminder", "Invoice F-1001 EUR 300.00", answer=unpaid(300, refs=["F-1001"]))
    world.check()
    day = NOW + timedelta(days=1)
    world.email("Payment received", f"F-1001 {text}", at=day, answer=paid(amount, refs=["F-1001"]))
    assert world.check(day) == ["✅ Paid: Nordtel (internet), EUR 300.00."]


def test_the_next_reminder_says_what_is_left_after_a_part(world):
    world.email("Payment reminder", "Invoice F-1001 EUR 300.00", answer=unpaid(300, refs=["F-1001"]))
    for n, (subject, answer) in enumerate([("Payment received", paid(50, refs=["F-1001"])),
                                           ("Second reminder: invoice", unpaid(262.5, refs=["F-1001"]))], 1):
        world.email(subject, "F-1001 EUR 50.00 EUR 262.50", at=NOW + timedelta(days=n), answer=answer)
    world.check(NOW + timedelta(days=2))
    assert [(b["amount"], b["reminders"]) for b in bills.listed(world.store)] == [(262.5, 2)]


def test_a_payment_that_can_be_for_more_than_one_bill_closes_none(world):
    world.email("Unpaid invoice", "EUR 48.75", answer=unpaid())
    world.email("Unpaid invoice 2", "EUR 60.00", at=NOW + timedelta(minutes=1), answer=unpaid(60))
    world.check()
    day = NOW + timedelta(days=1)
    world.email("Thanks for your payment", "We got it", at=day, answer=paid(None))
    world.email("Payment received", "USD 60.00", at=day, answer=paid(60, currency="USD"))
    assert world.check(day) == [] and len(bills.listed(world.store)) == 2


def two_months(world):
    """Two unpaid months of one contract, EUR 29.99 each."""
    for n, number in enumerate(("F-1001", "F-1002")):
        world.email(f"Payment reminder {n}", f"{number} EUR 29.99", at=NOW + timedelta(minutes=n),
                    answer=unpaid(29.99, refs=[number]))
    assert len(world.check(NOW + timedelta(minutes=5))) == 2


def slip(world, day, note="", total=29.99):
    return world.store.file_receipt("", "Nordtel", f"2026-12-{day}", total, "EUR", "home", None, "", note).path


def left(world):
    return [b.get("references", ["none"])[0] for b in reversed(bills.listed(world.store))]


@pytest.mark.parametrize("note, still", [("", "F-1002"), ("Internet. Invoice F-1002.", "F-1001"), ("Receipt RB551204.", "F-1002")])
def test_one_receipt_pays_one_bill_and_the_next_one_the_other(world, note, still):
    two_months(world)
    slip(world, 15, note)
    assert world.check(NOW + timedelta(days=1)) == ["✅ Paid: Nordtel (internet), EUR 29.99."]
    assert left(world) == [still]
    assert world.check(NOW + timedelta(days=2)) == []
    slip(world, 16)
    assert world.check(NOW + timedelta(days=2)) == ["✅ Paid: Nordtel (internet), EUR 29.99."] and left(world) == []


def test_two_receipts_at_once_pay_the_bills_they_name(world):
    two_months(world)
    slip(world, 15)
    slip(world, 16, "Invoice F-1001.")
    assert len(world.check(NOW + timedelta(days=2))) == 2 and left(world) == []


def test_a_receipt_with_another_invoices_number_pays_neither(world):
    two_months(world)
    slip(world, 20, "Internet, December. Invoice F-1003.")
    assert world.check(NOW + timedelta(days=6)) == [] and left(world) == ["F-1001", "F-1002"]


@pytest.mark.parametrize("receipt_first", [True, False])
def test_an_email_and_the_receipt_of_one_payment_close_one_bill(world, receipt_first):
    two_months(world)
    day = NOW + timedelta(days=1)
    for step in (receipt_first, not receipt_first):
        if step:
            slip(world, 15)
        else:
            world.email("Payment received", "EUR 29.99", at=day, answer=paid(29.99))
        world.check(day)
        assert len(left(world)) == 1
        day += timedelta(hours=1)


def test_the_owners_word_takes_its_receipt_and_email_too(world):
    two_months(world)
    bills.mark(world.store, "Nordtel", "paid", NOW + timedelta(hours=1), amount=29.99)
    slip(world, 15)
    world.email("Payment received", "EUR 29.99", at=NOW + timedelta(days=1), answer=paid(29.99))
    assert world.check(NOW + timedelta(days=1)) == [] and left(world) == ["F-1002"]


def test_the_receipt_of_a_part_payment_doesnt_pay_the_rest(world):
    world.email("Payment reminder", "F-1001 EUR 100.00", answer=unpaid(100, refs=["F-1001"]))
    world.check()
    world.email("Payment received", "F-1001 EUR 50.00", at=NOW + timedelta(days=1), answer=paid(50, refs=["F-1001"]))
    slip(world, 15, total=50.0)
    for days in (1, 2):
        world.check(NOW + timedelta(days=days))
        assert [b["amount"] for b in bills.listed(world.store)] == [50]
    slip(world, 17, total=50.0)
    assert world.check(NOW + timedelta(days=3)) == ["✅ Paid: Nordtel (internet), EUR 50.00."]


def test_a_receipt_filed_again_pays_no_second_bill(world):
    two_months(world)
    first = slip(world, 15)
    world.check(NOW + timedelta(days=1))
    slip(world, 15, "Put right.")
    world.store.forget(first)
    assert world.check(NOW + timedelta(days=1)) == [] and left(world) == ["F-1002"]


def test_bills_closed_before_receipts_were_kept_with_them_still_count(world):
    two_months(world)
    slip(world, 15)
    world.check(NOW + timedelta(days=1))
    path = world.store.root / bills.FILE
    state = json.loads(path.read_text())
    for b in state["bills"]:
        b.pop("receipt", None)
    path.write_text(json.dumps(state))
    assert world.check(NOW + timedelta(days=1)) == [] and left(world) == ["F-1002"]


def test_a_bill_opened_again_isnt_closed_by_the_same_receipt(world):
    world.email("Payment reminder", "F-1001 EUR 29.99", answer=unpaid(29.99, refs=["F-1001"]))
    world.check()
    slip(world, 15)
    day = NOW + timedelta(days=1)
    world.check(day)
    bills.mark(world.store, "Nordtel", "open", day)
    assert world.check(day) == [] and left(world) == ["F-1001"]
    slip(world, 16)
    assert world.check(day + timedelta(days=1)) == ["✅ Paid: Nordtel (internet), EUR 29.99."]


def test_the_owners_word_settles_it_for_good(world):
    world.email("Unpaid invoice", "EUR 48.75", answer=unpaid())
    world.check()
    assert bills.mark(world.store, "nordtel", "not_mine", NOW)["state"] == "not_mine"
    world.email("Unpaid invoice, reminder", "EUR 48.75", at=NOW + timedelta(days=3), answer=unpaid())
    assert world.check(NOW + timedelta(days=3)) == [] and bills.listed(world.store) == []
    with pytest.raises(FilingError, match="no unpaid bill"):
        bills.mark(world.store, "nordtel", "paid", NOW)


def test_two_bills_from_one_company_are_never_guessed_between(world):
    world.email("Unpaid 1", "EUR 45.00 A-1111", answer=unpaid(45, refs=["A-1111"]))
    world.email("Unpaid 2", "EUR 45.00 A-2222", answer=unpaid(45, refs=["A-2222"]))
    world.check()
    with pytest.raises(FilingError, match="Ask the owner which"):
        bills.mark(world.store, "Nordtel", "paid", NOW)


def test_bills_nobody_writes_about_drop_off(world):
    world.email("Unpaid 1", "EUR 48.75", answer=unpaid(retry="2026-12-19"))
    world.check()
    world.check(NOW + timedelta(days=10))
    assert "they were to try again on Sat 19 Dec" in bills.brief_lines(world.store, date(2026, 12, 24))[0]
    world.check(NOW + timedelta(days=20))
    assert bills.listed(world.store) == []


def test_old_mail_scams_and_adverts_say_nothing(world):
    world.email("Unpaid invoice", "EUR 48.75", answer=unpaid(), backfill=True)
    world.email("Overdue account!", "EUR 999.00", answer={"kind": "scam"})
    assert world.check() == [] and len(bills.listed(world.store)) == 1


def test_an_email_claude_didnt_answer_for_is_tried_again_later(world):
    world.email("Unpaid invoice", "EUR 48.75")
    assert world.check() == []
    world.answers["Unpaid invoice"] = unpaid()
    assert world.check(NOW + timedelta(minutes=1)) == []  # not straight away
    assert len(world.check(NOW + timedelta(minutes=30))) == 1


def test_an_email_whose_plain_part_says_it_is_html_is_read_from_the_html():
    raw = ("Subject: x\nMIME-Version: 1.0\nContent-Type: multipart/alternative; boundary=b\n\n--b\n"
           "Content-Type: text/plain\n\nUw e-mailapplicatie ondersteunt geen HTML.\n--b\nContent-Type: text/html\n\n<p>"
           + "U heeft een niet betaalde factuur. Betaal vandaag 48,75. " * 5 + "</p>\n--b--\n").encode()
    assert "Betaal vandaag 48,75" in body_text(raw)


def test_a_pressing_bill_in_older_mail_is_told_at_once_and_the_rest_waits(world):
    world.email("Final notice", "EUR 180.00", at=NOW - timedelta(days=4), backfill=True,
                answer=unpaid(180, company="Gym", via="Collect", last_warning=True, due="2026-12-12"))
    world.email("Overdue rent", "EUR 900.00", at=NOW - timedelta(days=5), backfill=True,
                answer=unpaid(900, company="Landlord", due="2026-12-10"))
    world.email("Unpaid invoice", "EUR 48.75", at=NOW - timedelta(days=3), backfill=True, answer=unpaid())
    bills.backfill(world.store, date(2026, 12, 1), NOW, ask=world.ask)
    [text] = world.check()  # one message, however many
    assert text.startswith("💸 Unpaid and pressing, from older mail:\n- Gym (internet), EUR 180.00, was due Sat 12 Dec, "
                           "Collect is collecting it") and "Landlord" in text and "Nordtel" not in text
    assert world.check(NOW + timedelta(minutes=5)) == []


def test_bills_from_while_the_inbox_couldnt_be_read_are_kept_and_told_in_one_message(world):
    late = {"late": NOW.isoformat(timespec="seconds"), "seen": NOW}
    world.email("Final notice", "EUR 180.00", at=NOW - timedelta(days=9), **late,
                answer=unpaid(180, company="Gym", last_warning=True))
    world.email("Last reminder: invoice", "EUR 900.00", at=NOW - timedelta(days=5), **late,
                answer=unpaid(900, company="Landlord", last_warning=True))
    world.email("Unpaid invoice", "EUR 48.75", at=NOW - timedelta(days=6), answer=unpaid(), **late)
    [text] = world.check()
    assert "Gym (internet), EUR 180.00, last warning (that sender is new to you: check it's real before you pay)\n" in text
    assert "Landlord (internet), EUR 900.00, last warning\n" in text and "Nordtel" not in text
    assert len(bills.listed(world.store)) == 3 and world.check(NOW + timedelta(minutes=5)) == []


def test_one_settled_later_in_the_same_old_mail_is_not_told(world):
    world.email("Final notice", "EUR 180.00", at=NOW - timedelta(days=9),
                answer=unpaid(180, company="Gym", last_warning=True))
    world.email("Payment received", "EUR 180.00", at=NOW - timedelta(days=4),
                answer={"kind": "paid", "company": "Gym", "amount": 180, "currency": "EUR"})
    bills.backfill(world.store, date(2026, 12, 1), NOW, ask=world.ask)
    assert world.check() == []


def test_bills_the_owner_heard_about_elsewhere_arent_announced(world):
    world.email("Final notice", "EUR 180.00", at=NOW - timedelta(days=4), answer=unpaid(180, last_warning=True))
    bills.backfill(world.store, date(2026, 12, 1), NOW, ask=world.ask)
    assert bills.told(world.store, NOW) == 1
    assert world.check() == [] and len(bills.listed(world.store)) == 1


def test_a_bill_settled_before_it_was_told_isnt_news_when_it_is_paid(world):
    paid = {"kind": "paid", "company": "Nordtel", "what": "internet", "amount": 48.75, "currency": "EUR"}
    world.email("Payment failed", "EUR 48.75", answer=unpaid(failed=True), important=True)  # told as mail
    world.email("Payment received", "EUR 48.75", at=NOW + timedelta(minutes=4), answer=paid)
    assert world.check(NOW + timedelta(minutes=5)) == [] and bills.listed(world.store) == []
    later = NOW + timedelta(days=30)
    world.email("Payment failed", "EUR 48.75 again", at=later, answer=unpaid(failed=True))
    assert len(world.check(later)) == 1
    world.email("Payment received", "EUR 48.75 again", at=later + timedelta(minutes=4), answer=paid)
    assert world.check(later + timedelta(minutes=5)) == ["✅ Paid: Nordtel (internet), EUR 48.75."]


@pytest.mark.parametrize("subject", ["Laatste herinnering: uw factuur", "Incasso niet gelukt", 
                                     "Final reminder: your bill", "Your account is in arrears", "Disconnection notice"])
def test_reminders_to_pay_are_known_by_their_subject(subject):
    assert bills.UNPAID.search(subject) and not bills.SETTLED.search(subject)


@pytest.mark.parametrize("subject", ["Betaalbevestiging", "Je factuur is betaald", "Uw betaling is verwerkt"])
def test_dutch_words_for_a_payment_that_arrived_are_known(subject):
    assert bills.SETTLED.search(subject) and not bills.UNPAID.search(subject)
