"""What leaves the account: one message a month, a few days ahead, with only amounts that are known, and the fixed
payments the owner names in the chat."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import errands, jobs, mentions, money
from black_box.schedule import Schedule
from black_box.store import FilingError, Store
from tests_mail import mail

NOW = datetime(2026, 12, 20, 10, 0)


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return store


def sub(merchant, item="", amount=None, last="", period="monthly", **more):
    return {"merchant": merchant, "key": f"{merchant}|{item}".lower(), "item": item, "account": "me@example.com",
            "amount": amount, "currency": "EUR" if amount else "", "period": period, "last_charged": last, "renews": "",
            "trial_ends": "", "price_change": "", "since": "2026-09-01", "source": "mail", "told": [], "tell": {},
            "times": 2, "last_amount": amount, **more}


def bill(company, amount, **more):
    return {"id": "b1", "company": company, "via": "", "what": "", "amount": amount, "currency": "EUR", "refs": [],
            "due": "", "retry": "", "failed": False, "last_warning": False, "state": "open", "closed": "", "by": "",
            "first": "2026-12-10T08:00", "last": "2026-12-10T08:00", "reminders": 1, "known": True, "told": ["x"],
            "tell": {}, **more}


def fill(store, *subs, owed=()):
    (store.root / "subscriptions.json").write_text(json.dumps(
        {"subscriptions": list(subs), "forgotten": {}, "seen": {}, "filled": errands.FILLED}))
    (store.root / "bills.json").write_text(json.dumps({"bills": list(owed), "seen": {}}))


TELCO = (sub("Telco", "Telco Thuis", 40.0, billed="2026-12-04"),
         sub("Telco", "Telco Mobiel", 20.0, billed="2026-12-04", bounced="2026-12-14"))
PLANS = (sub("Robotics", "Robo Pro", 18.0, "2026-12-06"), sub("Robotics", "Robo Max", 90.0, "2026-12-10"))


def days(store, start=NOW, count=100):
    out = []
    for n in range(count):
        now = start + timedelta(days=n)
        text, covers = money.ahead(store, now)
        if text:
            out.append((now.date(), text))
            money.told(store, covers, now)
    return out


def test_the_message_comes_once_a_few_days_before_the_first_payment(store):
    fill(store, *TELCO, *PLANS)
    assert days(store, count=30) == [(date(2026, 12, 28), (
        "💳 EUR 168.00 leaves your account 4 to 14 Jan: Telco internet, two Robo plans and Telco mobile. "
        "Telco mobile bounced on 14 Dec, so top up by Thu 31 Dec."))]  # Friday is New Year's Day, then the weekend


def test_nothing_to_pay_is_no_message(store):
    assert days(store) == []
    fill(store, sub("Registrar", "example.com", 9.0, "2026-01-10", "yearly"))  # has a message of its own
    assert days(store) == []
    # over long ago, or a trial nobody was ever charged for
    fill(store, sub("Gone", amount=5.0, last="2026-08-01"), sub("Trial", amount=5.0, trial_ends="2026-11-01"))
    assert days(store) == []


def test_an_amount_is_never_made_up_and_currencies_are_kept_apart(store):
    fill(store, sub("Water", last="2026-12-05"), sub("Films", amount=9.99, last="2026-12-06"),
         sub("Cloud", amount=3.0, last="2026-12-07", currency="USD"), sub("New plan", amount=1.0, last="2026-12-08", times=0))
    [(_, text)] = days(store, count=20)
    assert text.startswith("💳 At least EUR 9.99 and USD 3.00 leave your account 5 to 8 Jan: Water, Films, Cloud "
                           "and New plan. "
                           "I don't know how much Water and New plan will be.")
    fill(store, sub("Water", last="2026-12-05"))
    (store.root / money.FILE).unlink()
    assert "5 Jan: Water. I don't know how much. Have it there by Mon 4 Jan." in days(store, count=20)[0][1]


@pytest.mark.parametrize("one", [sub("Streamio", amount=9.99, last="2027-01-31"),  # and none has the day noted yet
                                 sub("Streamio", amount=9.99, billed="2027-01-31")])
def test_looking_ahead_over_a_short_month_keeps_the_day(store, one):
    fill(store, one)
    found = money.payments(store, date(2027, 2, 1), date(2027, 5, 31), date(2027, 2, 1))
    assert [str(p["when"]) for p in found] == ["2027-02-28", "2027-03-31", "2027-04-30", "2027-05-31"]
    fill(store, {**one, "day": 31, **{k: "2027-02-28" for k in ("last_charged", "billed") if one.get(k)}})
    assert money.month(store, "2027-03", datetime(2027, 3, 2, 10))["still_to_leave"][0]["date"] == "2027-03-31"


def test_a_round_starts_after_the_longest_gap_and_goes_over_the_end_of_the_month(store):
    for name, amount, day in (("rent", 700, "30"), ("internet", 40, "2"), ("gym", 25, "5")):
        money.set_fixed(store, name, amount, day, now=NOW)
    got = days(store)
    assert [d for d, _ in got] == [date(2026, 12, 26), date(2027, 1, 26), date(2027, 2, 23), date(2027, 3, 22)]
    assert got[0][1].startswith("💳 EUR 765.00 leaves your account 30 Dec to 5 Jan: rent, internet and gym. ")
    assert got[2][1].startswith("💳 EUR 765.00 leaves your account 28 Feb to 5 Mar: ")


def test_a_yearly_one_just_before_the_round_goes_with_it(store):
    fill(store, sub("Registrar", "example.com", 9.0, "2025-12-29", "yearly"), *PLANS)
    [(day, text)] = days(store, count=30)
    assert day == date(2026, 12, 25) and "29 Dec to 10 Jan: example.com (Registrar) and two Robo plans" in text


def test_a_second_try_counts_and_a_bill_to_pay_by_hand_is_said_apart(store):
    fill(store, *PLANS, owed=[bill("Telco", 20.0, what="mobile", retry="2027-01-04", failed=True),
                              bill("Dentist", 45.0, id="b2", due="2027-01-08"), bill("Old", 5.0, id="b3")])
    [(_, text)] = days(store, count=30)
    assert "💳 EUR 128.00 leaves" in text and "Telco (mobile, second try) and two Robo plans." in text
    assert text.endswith("Yours to pay: Dentist, EUR 45.00, by Fri 8 Jan.") and "Old" not in text


@pytest.mark.parametrize("first, last", [
    (date(2027, 1, 4), date(2026, 12, 31)), (date(2026, 12, 28), date(2026, 12, 24)), (date(2027, 3, 30), date(2027, 3, 25)),
    (date(2027, 1, 14), date(2027, 1, 13)), (date(2028, 4, 18), date(2028, 4, 13))])
def test_money_moves_on_banking_days_only(first, last):
    assert money.last_day_to_pay_in(first) == last


def test_the_owner_names_changes_and_drops_a_fixed_payment(store):
    assert money.set_fixed(store, "rent", 700, "1st", now=NOW) == "Added: rent, EUR 700.00 a month, next on Fri 1 Jan"
    assert money.set_fixed(store, "Rent", 720, now=NOW) == "Changed: rent, EUR 720.00 a month, next on Fri 1 Jan"
    assert "next on Thu 31 Dec (beside rent)" in money.set_fixed(store, "car insurance", 50, "last", now=NOW)
    assert "Added: insurance" in money.set_fixed(store, "insurance", 12, "3", now=NOW)
    said = money.set_fixed(store, "water", 30, every="quarterly", now=NOW)
    assert "Added: water" in said and "a guess" in said
    assert "next on Fri 25 Dec" in money.set_fixed(store, "cleaner", 40, "friday", "weekly", now=NOW)
    assert "a year, next on Mon 1 Mar" in money.set_fixed(store, "tax", 90, "2027-03-01", "yearly", "€", now=NOW)
    assert money.set_fixed(store, "tax", drop=True, now=NOW) == "Dropped: tax"
    for wrong in ({"name": "tax", "drop": True}, {"name": " "}, {"name": "x", "amount": -1}, {"name": "x", "day": "40"},
                  {"name": "x", "every": "hourly"}, {"name": "x", "currency": "euros"}):
        with pytest.raises(FilingError):
            money.set_fixed(store, now=NOW, **wrong)
    assert [f["name"] for f in money._state(store)["fixed"]] == ["rent", "car insurance", "insurance", "water", "cleaner"]


def test_the_owners_word_counts_instead_of_the_mails(store):
    fill(store, sub("Acme", "health insurance 2027", period="yearly", billed="2026-11-18"), *TELCO)
    assert "instead of what the mail says about Acme health insurance 2027" in \
        money.set_fixed(store, "health insurance", 150, "28", now=NOW)
    assert "Telco internet and Telco mobile as well" in money.set_fixed(store, "Telco", 60, "4", now=NOW)
    money.set_fixed(store, "Telco", drop=True, now=NOW)
    got = money.month(store, "2027-01", NOW)
    assert [p["name"] for p in got["still_to_leave"]] == ["Telco internet", "Telco mobile", "health insurance"]
    assert got["still_to_leave_in_all"] == {"EUR": 210.0}


def test_this_month_says_what_went_and_what_is_to_come(store):
    fill(store, *TELCO, *PLANS, sub("Films", amount=9.99, last="2026-11-28"))
    money.set_fixed(store, "rent", 700, "2026-12-01", now=NOW)
    got = money.month(store, now=NOW)
    assert [(p["date"], p["name"]) for p in got["still_to_leave"]] == [("2026-12-28", "Films")]
    assert [p["name"] for p in got["gone_already"]] == ["rent", "Telco internet", "Telco mobile", "Robo Pro", "Robo Max"]
    with pytest.raises(FilingError):
        money.month(store, "next", NOW)


def taken(store, merchant, day, amount=9.99, item="", state="paid", recurring="monthly", **more):
    mail(store, [{"kind": "charge", "merchant": merchant, "item": item, "amount": amount, "currency": "EUR",
                  "recurring": recurring, "state": state}], at=datetime.fromisoformat(f"{day}T08:00"), sender=merchant, **more)


def went(got):
    return [(p["date"], p["name"], p["amount"]) for p in got["gone_already"]]


def test_a_month_gone_by_has_what_was_charged_again_since(store):
    money.set_fixed(store, "rent", 700, "2026-10-01", now=NOW - timedelta(days=90))
    for day in ("2026-10-05", "2026-11-05", "2026-12-05"):
        taken(store, "Streamio", day)
    taken(store, "Streamio", "2026-11-06", subject="Your receipt")  # a second email about the same charge
    taken(store, "Streamio", "2026-11-20", state="failed")
    errands.refill(store, NOW)
    got = money.month(store, "2026-11", NOW)
    assert went(got) == [("2026-11-01", "rent", 700), ("2026-11-05", "Streamio", 9.99)] and "due_but_not_seen" not in got
    assert went(money.month(store, now=NOW))[1:] == [("2026-12-05", "Streamio", 9.99)]


def test_a_weekly_one_is_there_each_week_also_from_receipts(store):
    for day in ("2026-12-01", "2026-12-08", "2026-12-15"):
        taken(store, "Veg Box", day, 12.0, recurring="weekly")
    store.file_receipt("", "Veg Box", "2026-12-08", 12.0, "EUR", "groceries")  # the same, photographed
    store.file_receipt("", "Veg Box", "2026-12-10", 55.0, "EUR", "groceries")  # something else from them
    errands.refill(store, NOW)
    assert went(money.month(store, now=NOW)) == [(f"2026-12-{d}", "Veg Box", 12.0) for d in ("01", "08", "15")]


def test_a_cancelled_one_still_left_the_account_then(store):
    taken(store, "Streamio", "2026-11-05")
    errands.refill(store, NOW)
    errands.forget_subscription(store, "Streamio", NOW)
    assert went(money.month(store, "2026-11", NOW)) == [("2026-11-05", "Streamio", 9.99)]
    assert went(money.month(store, now=NOW)) == []


def test_a_charge_nothing_shows_is_said_apart_and_never_as_gone(store):
    fill(store, sub("Streamio", amount=9.99, last="2026-12-01", since="2026-10-01"),
         sub("Late", amount=5.0, last="2026-11-08", since="2026-11-08"))
    taken(store, "Streamio", "2026-10-30", account="me@example.com")  # the bank was two days early
    got = money.month(store, "2026-11", NOW)
    assert went(got) == [("2026-11-08", "Late", 5.0)] and "due_but_not_seen" not in got
    fill(store, sub("Streamio", amount=9.99, last="2026-12-02", since="2026-08-02"), sub("Late", amount=5.0, last="2026-11-08",
                                                                                      since="2026-11-08"))
    got = money.month(store, "2026-09", NOW)
    assert got["gone_already"] == [] and got["due_but_not_seen"] == [
        {"date": "2026-09-02", "name": "Streamio", "currency": "EUR", "amount": 9.99}]
    assert [p["date"] for p in money.month(store, now=NOW)["due_but_not_seen"]] == ["2026-12-08"]


def test_the_owners_word_counts_instead_in_a_month_gone_by_too(store):
    for day in ("2026-11-05", "2026-12-05"):
        taken(store, "Streamio", day)
    errands.refill(store, NOW)
    money.set_fixed(store, "Streamio", 10.99, "2026-11-05", now=NOW)
    got = money.month(store, "2026-11", NOW)
    assert went(got) == [("2026-11-05", "Streamio", 10.99)] and "due_but_not_seen" not in got


def test_leave_out_covers_a_fixed_payment(store):
    money.set_fixed(store, "rent", 700, "1", now=NOW)
    assert mentions.leave_out(store, "rent", now=NOW) == ["rent (fixed payment)"]
    assert days(store, count=30) == []
    assert money.month(store, "2027-01", NOW)["still_to_leave_in_all"] == {"EUR": 700.0}  # when they ask, it counts


def tick(store, now, up=True):
    sent = []
    jobs.tick(store.root, now=now, send=lambda t, **k: up and (sent.append(t) or True))
    return [t for t in sent if t.startswith("💳")]


def test_the_job_sends_it_once_and_again_only_when_it_didnt_get_through(store):
    fill(store, *TELCO, *PLANS)
    day = datetime(2026, 12, 28, 10, 0)
    assert tick(store, day, up=False) == []
    assert len(tick(store, day + timedelta(minutes=1))) == 1
    assert tick(store, day + timedelta(minutes=2)) == [] and tick(store, day + timedelta(days=1)) == []


def test_it_can_be_turned_off_and_moved(store):
    fill(store, *TELCO, *PLANS)
    schedule = Schedule(store)
    schedule.set_job("money", off=True)
    assert tick(store, datetime(2026, 12, 28, 12, 0)) == []
    schedule.set_job("money", at="20:00")
    assert tick(store, datetime(2026, 12, 29, 12, 0)) == []
    assert len(tick(store, datetime(2026, 12, 29, 20, 0))) == 1


def test_the_brief_doesnt_say_a_payment_the_message_says_that_day(store):
    fill(store, sub("Telco", "Telco Mobiel", 20.0, "2026-12-05", bounced="2026-12-01"))
    today = date(2027, 1, 4)
    schedule = Schedule(store)
    assert errands.heads_up(store, today) == []  # the message comes at 10:00
    schedule.set_job("money", off=True)
    assert "Telco Mobiel takes EUR 20.00 tomorrow" in errands.heads_up(store, today)[0]
    schedule.set_job("money")
    money.told(store, (date(2026, 12, 29), date(2027, 1, 28)), datetime(2027, 1, 1, 10))
    assert errands.heads_up(store, today)  # told days ago: a word the day before is worth it
    money.told(store, (date(2027, 1, 6), date(2027, 2, 5)), datetime(2027, 1, 4, 10))
    assert errands.heads_up(store, today)  # told today, but of the round after it


def test_a_broken_file_stops_neither_the_brief_nor_the_tick(store):
    fill(store, sub("Telco", "Telco Mobiel", 20.0, "2026-12-05", bounced="2026-12-01"))
    (store.root / money.FILE).write_text("{oops")
    assert errands.heads_up(store, date(2027, 1, 4))
    sent = []
    jobs.tick(store.root, now=datetime(2027, 1, 4, 10, 0), send=lambda t, **k: sent.append(t) or True)
    assert any(t.startswith("Good morning") for t in sent)
    with pytest.raises(FilingError):
        money.set_fixed(store, "rent", 700, "1")
    (store.root / money.FILE).write_text('{"fixed": [{"name": "x"}, 3], "told_until": 7}')
    assert money._state(store)["fixed"] == [] and money.ahead(store, datetime(2027, 1, 3, 10))[0]


def test_erasing_a_stretch_takes_new_fixed_payments_and_keeps_what_was_told(store):
    money.set_fixed(store, "rent", 700, "1", now=NOW)
    was = (store.root / money.FILE).read_bytes()
    money.set_fixed(store, "rent", 720, now=NOW)
    money.set_fixed(store, "gym", 25, "3", now=NOW)
    money.told(store, (date(2026, 12, 21), date(2027, 1, 27)), NOW)
    data, gone = money.without((store.root / money.FILE).read_bytes(), was)
    state = json.loads(data)
    assert [(f["name"], f["amount"]) for f in state["fixed"]] == [("rent", 700)] and gone == 1
    assert state["told_until"] == "2027-01-27"
    assert json.loads(money.without(data, None)[0])["fixed"] == []


def test_erasing_a_stretch_gets_past_a_broken_file():
    assert money.without(b"{oops", b'{"fixed": []}') == (b'{"fixed": []}', 0)
    assert money.without(b"{oops", None) == (b"{}\n", 0)
