"""One matter gives one message, and what is known from mail is right: Dutch mail, parcels told by the shop and the
carrier, subscriptions per account and item, failed payments, and older mail read again quietly."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import errands, mail as mail_module, suggestions
from black_box.schedule import Schedule
from black_box.store import Store
from test_mail import OWNER, World, message
from tests_mail import NOW, mail, parcel


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    errands.check(s, NOW - timedelta(days=90), lambda t: True)
    return s


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def tick(store, at):
    sent = []
    errands.check(store, at, lambda t: sent.append(t) or True)
    return sent


def settle(store, at):
    return tick(store, at) + tick(store, at + timedelta(minutes=31))


def charge(merchant, amount=None, item="", state="paid", currency="EUR", recurring="monthly", **more):
    return {"kind": "charge", "merchant": merchant, "item": item, "state": state, "currency": currency,
            "recurring": recurring, **({"amount": amount} if amount else {}), **more}


def names(store, at):
    return [(s["name"], s.get("account"), s.get("amount")) for s in errands.subscriptions(store, at)["subscriptions"]]


# Dutch

@pytest.mark.parametrize("subject", [
    "Je pakket komt vandaag", "We hebben je gemist", "Je pakket is bezorgd", "Je maandelijkse factuur van Telco Mobiel",
    "Herinnering niet betaalde factuur", "Uw rekening is volledig betaald", "Bevestiging van je afspraak",
    "Je bestelling is onderweg", "Je zending ligt klaar", "Incasso mislukt: openstaand bedrag"])
def test_dutch_orders_and_bills_are_read(subject):
    assert mail_module.transactional(subject, "Voorbeeld", "info@example.nl", [])


@pytest.mark.parametrize("subject", [
    "20% korting op je bestelling", "Gratis bezorging dit weekend", "Laatste kans: bestel nu", "Nieuwsbrief december",
    "Levering op tijd voor kerst? Nu bestellen", "De beste aanbiedingen", "Win een reis"])
def test_dutch_adverts_are_not(subject):
    assert not mail_module.transactional(subject, "Voorbeeld", "info@example.nl", [])


# parcels

def test_a_tracking_number_in_the_subject_ties_the_emails_together(store):
    mail(store, [parcel("shipped", tracking="", item="Desk lamp")], sender="DHL",
         subject="Je pakket JVGL01234567890123456789 is onderweg")
    mail(store, [parcel("delivered", tracking="JVGL01234567890123456789", item="")], sender="DHL",
         at=NOW + timedelta(hours=2))
    tick(store, NOW + timedelta(hours=3))
    [only] = errands.parcels(store, NOW + timedelta(hours=3))
    assert only["item"] == "Desk lamp" and only["status"] == "delivered"


def test_a_missed_parcel_going_to_a_pick_up_point_is_not_offered_again(store):
    mail(store, [parcel("failed")])
    assert tick(store, NOW + timedelta(minutes=1)) == []  # the carrier often settles it within minutes
    mail(store, [parcel("to_pickup")], at=NOW + timedelta(minutes=5), sender="DHL")
    [text] = settle(store, NOW + timedelta(minutes=5))
    assert text.startswith("📦 Going to a pick-up point: Headphones") and "yes / no" not in text
    assert suggestions.pending(store, NOW + timedelta(hours=1)) == []
    later = NOW + timedelta(hours=5)
    mail(store, [parcel("ready") | {"pickup": "Kiosk, Example Street 1", "collect_by": "2026-12-24"}], at=later,
         sender="DHL")
    [text] = settle(store, later)
    assert text.startswith("📦 Ready to collect: Headphones") and "Example Street 1, until Thu 24 Dec" in text


def test_a_missed_delivery_with_a_new_day_says_the_day_and_offers_nothing(store):
    mail(store, [parcel("failed", eta="2026-12-21") | {"window": "10:00-18:00"}])
    [text] = settle(store, NOW)
    assert "They come again tomorrow, 10:00 to 18:00." in text and "yes / no" not in text


def test_several_parcels_in_one_round_are_one_message(store):
    for n, item in enumerate(("Desk lamp", "Notebook", "Kettle")):
        mail(store, [parcel("out_for_delivery", tracking=f"JD000{n}", item=item)], at=NOW + timedelta(minutes=n))
    [text] = settle(store, NOW + timedelta(minutes=3))
    assert text.startswith("📦 3 parcels out for delivery today:") and text.count("\n- ") == 3


def test_the_shop_and_the_carrier_telling_the_same_thing_is_one_message(store):
    mail(store, [parcel("delivered", item="") | {"shop": "Shoply"}], sender="DHL")
    mail(store, [parcel("delivered", tracking="", item="Desk lamp", carrier="")], sender="Shoply",
         at=NOW + timedelta(minutes=6))
    [text] = settle(store, NOW + timedelta(minutes=7))
    assert text == "📦 Delivered: Desk lamp from Shoply."
    assert len(errands.parcels(store, NOW + timedelta(hours=1))) == 1


def test_out_for_delivery_on_a_later_day_is_only_on_its_way(store):
    mail(store, [parcel("out_for_delivery", eta="2026-12-23")])
    assert settle(store, NOW) == []
    assert errands.parcels(store, NOW)[0]["status"] == "on its way"


def test_a_forwarded_email_does_not_make_its_sender_the_shop(store):
    mail(store, [parcel("shipped", tracking="", item="Water bottles", carrier="Clear Springs")], sender="Sam Vella",
         subject="Fwd: Your delivery")
    tick(store, NOW)
    assert "from" not in errands.parcels(store, NOW)[0]


def test_parcels_wait_for_the_morning(store):
    night = datetime(2026, 12, 20, 23, 30)
    mail(store, [parcel("delivered")], at=night)
    assert settle(store, night) == []
    assert len(tick(store, datetime(2026, 12, 21, 9, 30))) == 1


# subscriptions

def test_the_same_service_on_two_accounts_is_two_entries_and_is_said_once(store):
    mail(store, [charge("Streamly", 12, "Streamly Pro")], to="work", account="work@example.com")
    assert settle(store, NOW) == []  # a new subscription isn't news to who just took it
    mail(store, [charge("Streamly", 40, "Streamly Max")], at=NOW + timedelta(days=1), to="home",
         account="home@example.com")
    at = NOW + timedelta(days=1)
    [text] = settle(store, at)
    assert text.startswith("💳 You pay for Streamly twice: ") and "on work" in text and "on home" in text
    assert settle(store, at + timedelta(days=1)) == []
    assert sorted(n for n, _, _ in names(store, at)) == ["Streamly Max", "Streamly Pro"]


def test_a_second_domain_is_not_a_price_rise(store):
    mail(store, [charge("Hostly", 7.30, "first.example", recurring="yearly")])
    mail(store, [charge("Hostly", 7.35, "second.example", recurring="yearly")], at=NOW + timedelta(days=5))
    assert settle(store, NOW + timedelta(days=5)) == []
    assert sorted(a for _, _, a in names(store, NOW + timedelta(days=5))) == [7.30, 7.35]


def test_a_failed_payment_is_not_a_charge(store):
    mail(store, [charge("Streamly", 12, "Streamly Pro")], at=NOW - timedelta(days=31))
    tick(store, NOW - timedelta(days=31))
    mail(store, [charge("Streamly", 12, "Streamly Pro", state="failed")])
    settle(store, NOW)
    [sub] = errands.subscriptions(store, NOW)["subscriptions"]
    assert sub["last_charged"] == "2026-11-19" and sub["payment_bounced"] == "2026-12-20"
    mail(store, [charge("Streamly", 12, "Streamly Pro")], at=NOW + timedelta(days=1))
    tick(store, NOW + timedelta(days=1))
    [sub] = errands.subscriptions(store, NOW + timedelta(days=1))["subscriptions"]
    assert "payment_bounced" not in sub  # it went through after all


def test_a_cancellation_by_email_takes_it_off_the_list(store):
    mail(store, [charge("Streamly", 12, "Streamly Pro")])
    tick(store, NOW)
    assert names(store, NOW)
    mail(store, [charge("Streamly", item="Streamly Pro", state="cancelled")], at=NOW + timedelta(days=2))
    tick(store, NOW + timedelta(days=2))
    assert names(store, NOW + timedelta(days=2)) == []


def test_no_renewal_is_offered_on_the_day_of_the_purchase(store):
    mail(store, [charge("Hostly", 7.30, "first.example", recurring="yearly", renews="2026-12-20")])
    assert settle(store, NOW) == []


def test_a_price_announced_for_later_leaves_the_amount_paid_alone(store):
    mail(store, [charge("Hostly", 7.30, "first.example", recurring="yearly")])
    mail(store, [charge("Hostly", 11.40, "first.example", state="upcoming", currency="USD", recurring="yearly",
                        price_change="renewal rises to US$11.40 on 1 January")], at=NOW + timedelta(days=1))
    [text] = settle(store, NOW + timedelta(days=1))
    assert text == "📈 first.example (Hostly): renewal rises to US$11.40 on 1 January."
    assert names(store, NOW + timedelta(days=1))[0][2] == 7.30


def test_an_existing_list_is_filled_from_the_records_without_a_word(tmp_path):
    s = Store(tmp_path / "old")
    s.init()
    mail(s, [charge("Hostly", 7.30, "first.example", recurring="yearly")], at=NOW - timedelta(days=40))
    (s.root / "subscriptions.json").write_text(json.dumps({"subscriptions": []}))
    assert settle(s, NOW) == []
    assert names(s, NOW) == [("first.example (Hostly)", "owner", 7.30)]


def test_the_brief_warns_the_day_before_a_charge_when_the_last_payment_bounced(store):
    start = NOW - timedelta(days=25)
    mail(store, [charge("Streamly", 12, "Streamly Pro")], at=start)
    mail(store, [charge("Hostly", 9, "Hostly Plan")], at=start)
    tick(store, start)
    mail(store, [charge("Streamly", 12, "Streamly Pro", state="failed")], at=NOW)
    tick(store, NOW)
    nxt = date.fromisoformat(next(s for s in errands.subscriptions(store, NOW)["subscriptions"]
                                  if s["name"] == "Streamly Pro")["next_renewal"])
    Schedule(store).set_job("money", off=True)  # else the month's message says it that day (test_money.py)
    [line] = errands.heads_up(store, nxt - timedelta(days=1))
    assert line.startswith("💳 Streamly Pro takes EUR 12.00 tomorrow. A payment to Streamly bounced on")
    assert errands.heads_up(store, nxt - timedelta(days=2)) == []


# mail alerts

def verdicts(**by_subject):
    def answer(prompt, ids):
        out = []
        for i in ids:
            block = prompt.split(f'<email id="{i}">', 1)[1].split("</email>", 1)[0]
            found = next((v for k, v in by_subject.items() if k in block), {})
            out.append({"id": i, "important": False, "summary": "A note.", "why": "", "deadline": "", **found})
        return json.dumps(out)
    return answer


FAILED = {"important": True, "summary": "Your payment to Streamly failed.",
          "facts": [charge("Streamly", 12, "Streamly Pro", state="failed")]}


def test_a_failed_payment_that_goes_through_within_minutes_is_not_told(world):
    world.poll()
    box = world.boxes[OWNER]
    box.add(message("Streamly <billing@streamly.example>", "Bounced"))
    world.answer = verdicts(Bounced=FAILED, Thanks={"facts": [charge("Streamly", 12, "Streamly Pro")]})
    world.poll(now=NOW + timedelta(minutes=1))
    assert world.sent == []
    box.add(message("Streamly <billing@streamly.example>", "Thanks"), when=NOW + timedelta(minutes=5))
    world.poll(now=NOW + timedelta(minutes=6))
    world.poll(now=NOW + timedelta(minutes=20))
    assert world.sent == []


def test_a_failed_payment_that_stays_failed_is_told_after_ten_minutes(world):
    world.poll()
    world.boxes[OWNER].add(message("Streamly <billing@streamly.example>", "Bounced"))
    world.answer = verdicts(Bounced=FAILED)
    world.poll(now=NOW + timedelta(minutes=1))
    world.poll(now=NOW + timedelta(minutes=15))
    assert world.sent == ["📧 Your payment to Streamly failed."]


def test_several_emails_from_one_sender_are_one_message_with_the_question_in_it(world):
    world.poll()
    box = world.boxes[OWNER]
    box.add(message("Town Hall <desk@hall.example>", "First"))
    box.add(message("Town Hall <desk@hall.example>", "Second"))
    world.answer = verdicts(
        First={"important": True, "summary": "They need your form."},
        Second={"important": True, "summary": "The form is due on 30 December.", "deadline": "2026-12-30",
                "facts": [{"kind": "deadline", "what": "Send the form", "due": "2026-12-30"}]})
    world.poll(now=NOW + timedelta(minutes=5))
    [text] = world.sent
    assert text.startswith("📧 Town Hall: They need your form.") and text.count("\n- ") == 1
    assert text.endswith("Remind you on Mon 28 Dec 09:00? (yes / no)")
    assert len(suggestions.pending(world.store, NOW + timedelta(minutes=6))) == 1  # so a plain yes settles it


def test_newsletters_alone_make_no_evening_digest(world):
    world.poll()
    world.boxes[OWNER].add(message("Shop <news@shop.example.com>", "Sale"), category="promotions")
    world.poll(now=NOW + timedelta(minutes=5))
    assert mail_module.evening(world.store, NOW + timedelta(hours=9)) == (None, [])


def test_important_mail_comes_with_what_settled_it_later(store):
    warning = mail(store, [], sender="Streamly", summary="Your payment failed.", important=True)
    later = mail(store, [], sender="Streamly", summary="Your plan is cancelled.", at=NOW + timedelta(hours=8))
    mail(store, [], sender="Other", summary="Hello.", **{"from": "x@other.example"}, at=NOW + timedelta(hours=8))
    got = mail_module.recent_records(store.root, NOW + timedelta(hours=9), 7, "", True)
    assert {r["id"] for r in got} == {warning["id"], later["id"]}
    assert next(r for r in got if r["id"] == later["id"])["after_important"] is True


def test_older_mail_is_read_again_without_a_message(world):
    world.poll()
    raw = message("Telco <noreply@telco.example>", "Je maandelijkse factuur")
    world.boxes[OWNER].add(raw, category="updates")
    [r] = world.poll(now=NOW + timedelta(minutes=5))
    path = next((world.store.root / "mail").glob("*/*/*.jsonl"))
    row = {k: v for k, v in json.loads(path.read_text()).items() if k not in ("summary", "transactional", "facts",
                                                                              "important", "why", "deadline")}
    path.write_text(json.dumps(row) + "\n")  # as it was filed when only English words were known
    world.sent.clear()
    world.answer = verdicts(factuur={"important": True, "summary": "Telco bills you 30 euros."})
    [again] = mail_module.reread(world.store, NOW.date(), NOW + timedelta(hours=1), world.connect, world.ask)
    assert again["summary"] == "Telco bills you 30 euros." and again["id"] == r["id"]
    world.poll(now=NOW + timedelta(hours=1))
    assert world.sent == []
    assert mail_module.reread(world.store, NOW.date(), NOW + timedelta(hours=2), world.connect, world.ask) == []


def test_an_email_with_two_dates_asks_one_question(world):
    world.poll()
    world.boxes[OWNER].add(message("Town Hall <desk@hall.example>", "Dates"))
    world.answer = verdicts(Dates={
        "important": True, "summary": "The form is due on 30 December and the fee on 5 January.",
        "facts": [{"kind": "deadline", "what": "Pay the fee", "due": "2027-01-05"},
                  {"kind": "deadline", "what": "Send the form", "due": "2026-12-30"}]})
    world.poll(now=NOW + timedelta(minutes=5))
    [text] = world.sent
    assert text.endswith("Remind you on Mon 28 Dec 09:00? (yes / no)")
    world.poll(now=NOW + timedelta(minutes=10))
    assert len(world.sent) == 1
