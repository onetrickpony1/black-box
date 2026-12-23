"""Who owes whom: sums that add up in whole cents, kept item by item, said only on the day someone is seen."""

import asyncio
import json
from datetime import date, datetime, timedelta

import pytest
from test_people import event
from tests_mail import mail

from black_box import brief, jobs, mentions, money, owed, people
from black_box import mail as post
from black_box.mcp_server import build
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2027, 1, 5, 12, 0)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    return s


def receipt(store, total=24.0, merchant="Example Cinema", day="2027-01-03", currency="EUR"):
    return store.file_receipt("", merchant, day, total, currency, "going out").path


def nina(store):
    """Two things she owes for: the cinema, split, and 7.50 of the bread."""
    first = receipt(store)
    owed.add(store, ["Nina"], receipt=first, what="cinema", now=NOW)
    owed.add(store, ["Nina"], 7.5, what="the bread and cheese", now=NOW)
    return first


def spent(store):
    return money.spent(store, date(2027, 1, 1), date(2027, 1, 31))


def morning(store, events, monkeypatch, now=NOW, tmp=None, send=True):
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: events)
    sent = []
    text = brief.morning(store, Schedule(store), now, sent=sent)
    for note in sent if send else []:
        note()
    return text


def test_a_receipt_is_split_and_the_sum_shows_its_items(store):
    said = owed.add(store, ["Nina"], receipt=receipt(store), what="cinema tickets", now=NOW)
    assert said == "Nina owes you EUR 12.00 for cinema tickets."
    assert owed.add(store, ["nina"], 7.5, what="the bread", now=NOW) == "Nina owes you EUR 7.50 for bread. EUR 19.50 in all."
    assert owed.standing(store, "Nina", NOW) == "Nina owes you EUR 19.50: cinema tickets 12.00 (3 Jan), bread 7.50 (5 Jan)."
    assert owed.paid(store, now=NOW) == "Settled with Nina: EUR 19.50."  # "she paid": there is only one
    assert owed.standing(store, "Nina", NOW) == \
        "Nothing is open between you and Nina. Nina paid EUR 19.50 on 5 Jan."
    assert owed.paid(store, "Nina", now=NOW) == "Settled already. Nina paid EUR 19.50 on 5 Jan."  # said twice
    assert "Nobody owes you" in owed.standing(store, now=NOW)


@pytest.mark.parametrize("total, names, each", [(24.01, ["Nina"], 1200), (10, ["Nina", "Sam"], 333), (0.03, ["Nina"], 1)])
def test_an_odd_cent_is_the_owners_and_nothing_is_lost(store, total, names, each):
    file = receipt(store, total)
    owed.add(store, names, receipt=file, now=NOW)
    entries = json.loads((store.root / owed.FILE).read_text())["entries"]
    assert [e["cents"] for e in entries] == [each] * len(names)
    mine = spent(store)["in_all"]["EUR"]
    assert round(mine * 100) + each * len(names) == round(total * 100)


def test_payments_in_parts_and_too_much(store):
    nina(store)
    assert owed.paid(store, "Nina", 10, now=NOW) == "Nina paid EUR 10.00, so EUR 9.50 is left."
    assert owed.standing(store, "Nina", NOW) == ("Nina owes you EUR 9.50: cinema 12.00 (3 Jan), bread and cheese 7.50 "
                                                 "(5 Jan), less 10.00 Nina paid on 5 Jan.")
    assert owed.paid(store, "Nina", 10, now=NOW) == \
        "Nina paid EUR 10.00, EUR 0.50 more than was open, so you owe Nina EUR 0.50."
    assert owed.paid(store, "Nina", now=NOW) == "Settled with Nina: EUR 0.50."
    for bad in (0, -5, "ten"):
        with pytest.raises(FilingError):
            owed.add(store, ["Nina"], bad, now=NOW)


def test_floats_never_drift(store):
    for n in range(30):
        owed.add(store, ["Nina"], 0.1, what=f"thing {n}", now=NOW)
    assert owed.standing(store, "Nina", NOW).startswith("Nina owes you EUR 3.00:")
    owed.paid(store, "Nina", 2.9, now=NOW)
    assert "is left" in owed.paid(store, "Nina", 0.05, now=NOW) and owed.paid(store, "Nina", 0.05, now=NOW).startswith("Settled")


def test_currencies_are_never_added_or_turned_into_each_other(store):
    owed.add(store, ["Nina"], 12, now=NOW)
    owed.add(store, ["Nina"], 30, currency="$", what="the taxi", now=NOW)
    assert owed.standing(store, "Nina", NOW) == \
        "Nina owes you EUR 12.00 (5 Jan). Nina owes you USD 30.00 for taxi (5 Jan)."
    with pytest.raises(FilingError, match="which currency"):
        owed.paid(store, "Nina", 12, now=NOW)
    with pytest.raises(FilingError, match="never turned into"):
        owed.paid(store, "Nina", 12, "GBP", now=NOW)
    assert owed.paid(store, "Nina", 12, "EUR", now=NOW) == \
        "Nina paid EUR 12.00. Still open: Nina owes you USD 30.00 for taxi (5 Jan)."
    with pytest.raises(FilingError, match="in EUR"):
        owed.add(store, ["Nina"], 5, receipt(store), currency="USD", now=NOW)


def test_the_other_way_round_and_both_ways(store):
    assert owed.add(store, ["Luke"], 20, what="the tickets", i_owe=True, now=NOW) == "You owe Luke EUR 20.00 for tickets."
    with pytest.raises(FilingError, match="other way round"):
        owed.paid(store, "Luke", i_paid=False, now=NOW)
    assert owed.add(store, ["Luke"], 5, what="coffee", now=NOW) == \
        "Luke owes you EUR 5.00 for coffee. With what was open, you owe Luke EUR 15.00."
    assert owed.standing(store, "Luke", NOW) == \
        "You owe Luke EUR 15.00: tickets 20.00 (5 Jan), less 5.00 Luke owes for coffee (5 Jan)."
    assert owed.add(store, ["Luke"], 15, what="lunch", now=NOW).endswith("That makes you and Luke even.")
    assert "Nobody owes you" in owed.standing(store, now=NOW)


def test_only_the_owners_share_is_their_spending(store):
    file = nina(store)
    receipt(store, 10, "Lidl")
    got = spent(store)
    assert got["in_all"] == {"EUR": 22.0} and got["others_part_left_out"] == {"EUR": 12.0}
    assert "Your week: EUR 22.00 spent" in brief.digest(store, datetime(2027, 1, 9, 18, 0))
    owed.paid(store, "Nina", now=NOW)  # her money back is no income, and the rest was never the owner's
    assert spent(store)["in_all"] == {"EUR": 22.0}
    owed.undo(store, "Nina", NOW)
    owed.change(store, "Nina", "cinema", drop=True, now=NOW)  # "my treat"
    assert spent(store)["in_all"] == {"EUR": 34.0} and "others_part_left_out" not in spent(store)
    assert store.ledger()[0]["total"] == "24.00" and file  # the receipt itself says what it says


def test_when_someone_else_paid_the_receipt_counts_for_the_owners_part(store):
    file = receipt(store, 40, "Example Bistro")
    assert owed.add(store, ["Luke"], receipt=file, i_owe=True, ways=4, now=NOW) == "You owe Luke EUR 10.00 for Example Bistro."
    assert spent(store)["in_all"] == {"EUR": 10.0}
    owed.paid(store, "Luke", i_paid=True, now=NOW)
    assert spent(store)["in_all"] == {"EUR": 10.0}


def test_a_receipt_shared_out_whole_and_never_for_more_than_it_is(store):
    file = receipt(store)
    with pytest.raises(FilingError, match="more than the receipt"):
        owed.add(store, ["Nina"], 25, file, now=NOW)
    owed.add(store, ["Nina"], 20, file, now=NOW)
    with pytest.raises(FilingError, match="20.00 is owed already"):
        owed.add(store, ["Sam"], 5, file, now=NOW)
    owed.add(store, ["Nina"], receipt=file, whole=True, now=NOW)  # said again: it takes the first one's place
    assert owed.standing(store, "Nina", NOW).startswith("Nina owes you EUR 24.00 ")
    assert spent(store)["in_all"] == {"EUR": 0.0}


def test_the_same_words_twice_are_one_debt(store):
    owed.add(store, ["Nina"], 12, what="cinema", now=NOW)
    assert owed.add(store, ["Nina"], 12, what="cinema", now=NOW + timedelta(minutes=2)).startswith("Noted already")
    owed.add(store, ["Nina"], 12, what="cinema", now=NOW + timedelta(days=7))  # another evening
    assert owed.standing(store, "Nina", NOW).startswith("Nina owes you EUR 24.00")


def test_putting_right_and_undoing(store):
    nina(store)
    assert owed.change(store, "Nina", "bread", 8, now=NOW).startswith("Nina owes you EUR 20.00")
    assert owed.change(store, "Nina", "the 12 one", what="film", now=NOW).startswith("Nina owes you EUR 20.00: film 12.00")
    with pytest.raises(FilingError, match="more than one fits"):
        owed.change(store, "Nina", amount=3, now=NOW)
    with pytest.raises(FilingError, match="more than the receipt"):
        owed.change(store, "Nina", "film", 30, now=NOW)
    owed.paid(store, "Nina", now=NOW)
    assert owed.undo(store, now=NOW).startswith("Undone. Nina owes you EUR 20.00: film")
    assert "cinema 12.00" in owed.undo(store, now=NOW)
    assert "bread and cheese 7.50" in owed.undo(store, now=NOW)
    owed.add(store, ["Nina", "Sam"], 5, now=NOW)
    assert owed.undo(store, now=NOW) == ("Undone. Nina owes you EUR 19.50: cinema 12.00 (3 Jan), bread and cheese 7.50 "
                                         "(5 Jan). Nothing is open between you and Sam.")


def settled_by_email(store, old=False):
    """Nina owes 20, and an email settles it just after the owner noted something else."""
    pays(store, "Nina sent you €20.00", at=NOW + timedelta(minutes=1))
    assert owed.check(store, NOW + timedelta(minutes=2)) == ["settled with Nina"]
    if old:  # as it was kept before a step said that an email made it
        path = store.root / owed.FILE
        state = json.loads(path.read_text())
        for step in state["undo"]:
            step.pop("mail", None)
        path.write_text(json.dumps(state))


@pytest.mark.parametrize("old", [False, True])
def test_undo_that_takes_back_the_owners_own_change_and_not_an_emails(store, old):
    owed.add(store, ["Nina"], 20, what="cinema", now=NOW - timedelta(days=1))
    owed.add(store, ["Luke"], 35, what="dinner", now=NOW)
    settled_by_email(store, old)
    assert owed.undo(store, now=NOW) == "Undone. Nothing is open between you and Luke."
    assert owed.standing(store, "Nina", NOW).startswith("Nothing is open")
    assert owed.undo(store, now=NOW) == ("Undone. You owe Nina EUR 20.00 (5 Jan). That counts the EUR 20.00 Nina paid on 5 Jan, "
                                         "by an email from PayPal.")  # the cinema itself: her money came all the same
    with pytest.raises(FilingError, match="an email about Nina"):
        owed.undo(store, now=NOW)
    assert owed.undo(store, "Nina", NOW) == "Undone. Nothing is open between you and Nina."


@pytest.mark.parametrize("old", [False, True])
def test_undoing_an_earlier_change_with_someone_keeps_what_an_email_settled_since(store, old):
    owed.add(store, ["Nina"], 20, what="cinema", now=NOW - timedelta(days=1))
    owed.add(store, ["Nina"], 35, what="dinner", now=NOW)
    settled_by_email(store, old)
    assert owed.undo(store, now=NOW) == ("Undone. Nothing is open between you and Nina. That counts the EUR 20.00 Nina paid on "
                                         "5 Jan, by an email from PayPal.")
    assert owed.undo(store, "Nina", NOW) == "Undone. Nina owes you EUR 20.00 for cinema (4 Jan)."  # and no dinner


def test_letting_go_of_the_rest_leaves_the_sums_right(store):
    nina(store)
    owed.paid(store, "Nina", 10, now=NOW)
    assert owed.change(store, "Nina", "everything", drop=True, now=NOW) == "Nothing is open between you and Nina now."
    assert spent(store)["in_all"] == {"EUR": 14.0}  # 24 paid, 10 came back


def test_a_receipt_put_right_takes_the_debt_along(store):
    old = nina(store)
    server = build(store.root)

    def call(name, **args):
        return asyncio.run(server.call_tool(name, args))[1]["result"]

    day = date.today().isoformat()
    call("file_receipt", merchant="Example Cinema", date=day, total=30.0, again=True)
    said = call("forget", path=old)
    assert "For the new receipt: Nina owes you EUR 22.50: cinema 15.00" in said
    new = store.ledger()[0]["file"]
    assert money.spent(store, date.today(), date.today())["in_all"] == {"EUR": 15.0}
    assert "stays: Nina" in call("forget", path=new)  # gone for good: she still owes it
    assert owed.standing(store, "Nina").startswith("Nina owes you EUR 22.50")


def test_two_ninas_are_never_mixed_up(store):
    store.file_note("people", "Nina Borg", "Plays the cello.")
    assert owed.add(store, ["nina"], 5, now=NOW).startswith("Nina Borg owes you")
    store.file_note("people", "Nina Vella", "Lives in Gozo.")
    with pytest.raises(FilingError, match="Nina Borg or Nina Vella"):
        owed.add(store, ["Nina"], 5, now=NOW)
    with pytest.raises(FilingError, match="other person"):
        owed.add(store, ["me"], 5, now=NOW)


def test_the_brief_says_it_only_on_a_day_they_are_seen_and_not_every_day(store, monkeypatch):
    nina(store)
    assert "owes" not in morning(store, [event("Dentist", "2027-01-05")], monkeypatch)
    today = [event("Coffee with Nina", "2027-01-05")]
    text = morning(store, today, monkeypatch, send=False)  # it didn't go out: said again
    assert "- You're seeing Nina today: owes you EUR 19.50 (cinema, bread and cheese)." in text
    assert "owes you" in morning(store, today, monkeypatch)
    assert "owes you" in morning(store, today, monkeypatch)  # the same day's brief, tried again
    later = NOW + timedelta(days=1)
    assert "owes" not in morning(store, [event("Lunch with Nina", "2027-01-06")], monkeypatch, later)
    owed.add(store, ["Nina"], 3, what="coffee", now=later)
    assert "EUR 22.50" in morning(store, [event("Lunch with Nina", "2027-01-06")], monkeypatch, later)
    trip = {**event("Trip with Nina", "2027-01-20"), "end": "2027-01-25T10:00"}
    assert "owes" not in morning(store, [trip], monkeypatch, datetime(2027, 1, 22, 9))
    owed.add(store, ["Luke"], 20, what="the tickets", i_owe=True, now=NOW)
    assert "You're seeing Luke today: you owe them EUR 20.00 (tickets)." in morning(
        store, [event("Drinks with Luke", "2027-01-05")], monkeypatch)


def test_stop_telling_me_silences_the_debt_and_not_the_person(store, monkeypatch):
    store.file_note("people", "Nina", "Started a new job.", when="2027-01-02")
    nina(store)
    today = [event("Coffee with Nina", "2027-01-05")]
    assert "today: owes you EUR 19.50 (cinema, bread and cheese); Started a new job (2 Jan)." in morning(
        store, today, monkeypatch)
    assert mentions.leave_out(store, "what Nina owes me", now=NOW) == ["the money Nina owes you"]
    text = morning(store, today, monkeypatch)
    assert "owes" not in text and "Started a new job" in text
    assert "EUR 19.50" in owed.standing(store, "Nina", NOW)  # asked, it answers
    owed.paid(store, "Nina", now=NOW)
    owed.add(store, ["Nina"], 4, what="tea", now=NOW)  # another matter
    assert "owes you EUR 4.00" in morning(store, today, monkeypatch)


def pays(store, subject, sender="service@paypal.com", at=NOW + timedelta(hours=3), **more):
    return mail(store, [], at, sender="PayPal", **{"from": sender, "subject": subject, **more})


@pytest.mark.parametrize("subject", ["Nina sent you €19.50", "You've received 19,50 EUR from Nina",
                                     "Nina Vella has sent you EUR 19.50"])
def test_a_payment_email_that_clearly_matches_settles_it_quietly(store, monkeypatch, subject):
    nina(store)
    pays(store, subject)
    assert owed.check(store, NOW + timedelta(hours=4)) == ["settled with Nina"]
    assert owed.check(store, NOW + timedelta(hours=5)) == []
    assert "by an email from PayPal" in owed.standing(store, "Nina", NOW)
    text = morning(store, [event("Coffee with Nina", "2027-01-05")], monkeypatch)
    assert "You're seeing Nina today: paid you back EUR 19.50 on 5 Jan." in text
    assert "paid you back" not in morning(store, [event("Coffee with Nina", "2027-01-13")], monkeypatch,
                                          datetime(2027, 1, 13, 9))
    assert owed.undo(store, "Nina", NOW).startswith("Undone. Nina owes you EUR 19.50")  # "no, she didn't"
    assert owed.check(store, NOW + timedelta(hours=6)) == []


@pytest.mark.parametrize("subject, more", [
    ("Nina sent you €19.00", {}), ("Nina requests €19.50 from you", {}), ("Nina sent you a request for €19.50", {}),
    ("Sam sent you €19.50", {}), ("Nina sent you $19.50", {}), ("Nina sent you €19.50", {"sender": "nina@example.com"}),
    ("Nina sent you €19.50", {"forged": True}), ("Nina's payment of €19.50 to you failed", {}),
    ("Nina sent you €19.50", {"at": NOW - timedelta(hours=2)}), ("You sent €19.50 to Nina", {}),
    ("Nina sent you €19.50 (fee €0.50)", {}), ("Nina sent you €19.50", {"sender": "x@paypal.com.evil.example"})])
def test_anything_less_leaves_it_open_without_a_word(store, subject, more):
    nina(store)
    pays(store, subject, **more)
    assert owed.check(store, NOW + timedelta(hours=4)) == []
    assert owed.standing(store, "Nina", NOW).startswith("Nina owes you EUR 19.50")


def test_a_payment_company_named_by_someone_else_settles_nothing(store):
    nina(store)
    for sender in ("service@paypal.com <x@evil.example>", "service@paypal.com, <x@evil.example>"):
        name, address = post._sender(headers := post._parse(f"From: {sender}\r\n\r\n".encode()))
        pays(store, "Nina sent you €19.50", address, **({"forged": True} if post._forged(headers) else {}))
    assert owed.check(store, NOW + timedelta(hours=4)) == []


def test_an_email_can_pay_one_item_or_what_the_owner_owes(store):
    nina(store)
    pays(store, "Nina sent you €7.50")
    owed.check(store, NOW + timedelta(hours=4))
    assert owed.standing(store, "Nina", NOW).startswith("Nina owes you EUR 12.00")
    owed.add(store, ["Luke"], 20, i_owe=True, now=NOW)
    pays(store, "You sent €20.00 EUR to Luke")
    assert owed.check(store, NOW + timedelta(hours=4)) == ["settled with Luke"]


def test_an_email_about_a_payment_the_owner_told_of_is_the_same_payment(store):
    owed.add(store, ["Nina"], 20, what="the cinema", now=NOW - timedelta(hours=2))
    owed.add(store, ["Nina"], 20, what="dinner", now=NOW - timedelta(hours=1))
    owed.paid(store, "Nina", 20, now=NOW)
    pays(store, "Nina sent you €20.00", at=NOW + timedelta(minutes=1))
    for minutes in (5, 10):
        assert owed.check(store, NOW + timedelta(minutes=minutes)) == []
        assert owed.standing(store, "Nina", NOW) == (
            "Nina owes you EUR 20.00: cinema 20.00 (5 Jan), dinner 20.00 (5 Jan), less 20.00 Nina paid on 5 Jan. An email "
            "from PayPal about EUR 20.00 was taken for the payment you told me of on 5 Jan.")
    pays(store, "Nina sent you €20.00", at=NOW + timedelta(hours=3))  # and this is the other half
    assert owed.check(store, NOW + timedelta(hours=4)) == ["settled with Nina"]
    assert owed.standing(store, "Nina", NOW).startswith("Nothing is open between you and Nina. Nina paid EUR 20.00")


@pytest.mark.parametrize("said", [{"amount": 15}, {"day": "2026-12-28"}, {"now": NOW - timedelta(days=2)}])
def test_an_email_about_another_payment_still_settles(store, said):
    owed.add(store, ["Nina"], said.get("amount", 20), what="the cinema", now=NOW - timedelta(days=3))
    owed.paid(store, "Nina", **{"now": NOW, **said})
    owed.add(store, ["Nina"], 20, what="dinner", now=NOW)
    pays(store, "Nina sent you €20.00")
    assert owed.check(store, NOW + timedelta(hours=4)) == ["settled with Nina"]


def test_nothing_is_ever_sent(store, monkeypatch):
    nina(store)
    sent = []
    jobs.tick(store.root, NOW.replace(hour=15), send=lambda text, **kw: sent.append(text) or True)
    assert not any("Nina" in t for t in sent)


def test_the_person_tool_and_an_older_folder(store):
    assert spent(store)["receipts"] == 0 and owed.check(store, NOW) == []  # no owed.json yet
    store.file_note("people", "Nina", "Started a new job.", when="2027-01-02")
    assert "money" not in people.about(store, "Nina")
    nina(store)
    assert people.about(store, "Nina")["money"].startswith("Nina owes you EUR 19.50")
    (store.root / owed.FILE).write_text('{"entries": [{"who": "Nina"}]}')
    assert "money" not in people.about(store, "Nina") and spent(store)["in_all"] == {"EUR": 24.0}
    with pytest.raises(FilingError, match="won't overwrite"):
        owed.add(store, ["Nina"], 5, now=NOW)
