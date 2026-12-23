"""Parcels and subscriptions, from the facts on mail records and the receipts ledger: one message per change that
matters, warnings before renewals and trials, and nothing guessed."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import brief, errands, jobs
from black_box.schedule import Schedule
from black_box.store import FilingError, Store
from tests_mail import mail, parcel

NOW = datetime(2026, 12, 20, 10, 0)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    errands.check(s, NOW - timedelta(days=90), lambda t: True)  # the first look, which is quiet, is long ago
    return s


def charge(merchant, amount, currency="EUR", recurring="monthly", renews="", trial_ends="", price_change="", **more):
    return {"kind": "charge", "merchant": merchant, "amount": amount, "currency": currency, "recurring": recurring,
            "renews": renews, "trial_ends": trial_ends, "price_change": price_change, **more}


def run(store, now=NOW, ok=True, wait=True):
    """The ticks at `now` and, with wait, half an hour on, when everything that waits a little has gone."""
    sent = []
    for at in (now, now + timedelta(minutes=30))[:2 if wait else 1]:
        errands.check(store, at, lambda t: (sent.append(t) or True) if ok else False)
    return sent


# parcels

def test_a_parcel_is_told_once_when_out_for_delivery_and_once_when_delivered(store):
    mail(store, [parcel("shipped", eta="2026-12-21")], at=NOW - timedelta(days=1), sender="Amazon")
    assert run(store, NOW - timedelta(days=1)) == []  # shipped: no message
    assert errands.arriving(store, date(2026, 12, 20)) == ["📦 Arriving tomorrow: Headphones from Amazon (DHL)"]
    mail(store, [parcel("out_for_delivery", tracking="jd 0001")], at=NOW, sender="DHL Express")
    assert run(store) == ["📦 Out for delivery today: Headphones from Amazon."]
    assert run(store, NOW + timedelta(minutes=1)) == []  # once
    assert errands.arriving(store, date(2026, 12, 20)) == ["📦 Arriving today: Headphones from Amazon (DHL)"]
    later = NOW + timedelta(hours=4)
    mail(store, [parcel("delivered")], at=later, sender="DHL")
    assert run(store, later) == ["📦 Delivered: Headphones from Amazon."]
    assert errands.arriving(store, later.date()) == []
    assert [p["status"] for p in errands.parcels(store, later)] == ["delivered"]
    assert errands.parcels(store, later + timedelta(days=3)) == []  # gone three days after
    log = store._git("log", "--format=%s").stdout
    assert "Kept up to date: parcels" in log


@pytest.mark.parametrize("missed", [True, False])
def test_a_second_day_out_for_delivery_is_told_and_a_second_email_that_day_isnt(store, missed):
    mail(store, [parcel("out_for_delivery", item="Kettle")], at=NOW, sender="DHL")
    assert run(store) == ["📦 Out for delivery today: Kettle."]
    if missed:
        evening = NOW + timedelta(hours=8)
        mail(store, [parcel("failed", item="Kettle")], at=evening, sender="DHL")
        [text] = run(store, evening + timedelta(minutes=31))
        assert text.startswith("📦 Missed delivery: Kettle")
    again = NOW + timedelta(days=2)
    mail(store, [parcel("out_for_delivery", item="Kettle")], at=again, sender="DHL")
    assert run(store, again) == ["📦 Out for delivery today: Kettle."]
    mail(store, [parcel("out_for_delivery", item="Kettle")], at=again + timedelta(hours=1), sender="DHL")
    assert run(store, again + timedelta(hours=1)) == []
    mail(store, [parcel("delivered", item="Kettle")], at=again + timedelta(hours=3), sender="DHL")
    assert run(store, again + timedelta(hours=3)) == ["📦 Delivered: Kettle."]


def test_a_parcel_told_by_an_older_version_is_read_the_same(store):
    mail(store, [parcel("out_for_delivery", item="Kettle")], at=NOW, sender="DHL")
    errands.check(store, NOW, lambda t: False)
    path = store.root / "parcels.json"
    state = json.loads(path.read_text())
    [p] = state["parcels"]
    p["tell"] = {"out_for_delivery": next(iter(p["tell"].values()))}  # as it was queued before the day was in the key
    path.write_text(json.dumps(state))
    assert run(store, NOW + timedelta(minutes=20)) == ["📦 Out for delivery today: Kettle."]
    mail(store, [parcel("out_for_delivery", item="Kettle")], at=NOW + timedelta(hours=1), sender="DHL")
    assert run(store, NOW + timedelta(hours=2)) == []


def test_the_order_email_and_the_carriers_email_are_one_parcel(store):
    mail(store, [parcel("ordered", tracking="", item="Desk lamp", carrier="")], at=NOW - timedelta(days=2),
         sender="IKEA")
    mail(store, [parcel("shipped", tracking="1Z999", item="Desk lamp", carrier="UPS")], at=NOW, sender="UPS")
    run(store)
    [only] = errands.parcels(store, NOW)
    assert only["from"] == "IKEA" and only["tracking"] == "1Z999" and only["status"] == "on its way"


def test_a_delay_says_what_to_do_and_isnt_repeated(store):
    mail(store, [parcel("delayed", eta="2026-12-23")], summary="Pick a new delivery day on the DHL site.")
    assert run(store) == [("📦 Delayed: Headphones from Shop (DHL), now expected Wed 23 Dec. Pick a new delivery day "
                           "on the DHL site.")]
    mail(store, [parcel("delayed", eta="2026-12-23")], at=NOW + timedelta(hours=1))
    assert run(store, NOW + timedelta(hours=1)) == []
    mail(store, [parcel("customs", eta="2026-12-23", item="Headphones") | {"action": "Pay EUR 4.50 duty online."}],
         at=NOW + timedelta(hours=2))
    assert run(store, NOW + timedelta(hours=2)) == [
        "📦 Held at customs: Headphones from Shop (DHL). Pay EUR 4.50 duty online."]


def test_old_or_backfilled_mail_is_filed_quietly_and_stale_parcels_drop_off(store):
    mail(store, [parcel("out_for_delivery", tracking="A1")], at=NOW - timedelta(days=2))
    mail(store, [parcel("delivered", tracking="B2")], at=NOW, backfill=True)
    assert run(store) == []
    assert len(errands.parcels(store, NOW)) == 2
    assert errands.parcels(store, NOW + timedelta(days=21)) == []


def test_a_message_that_couldnt_be_sent_is_tried_again(store):
    mail(store, [parcel("out_for_delivery")])
    assert run(store, ok=False) == []
    assert run(store, NOW + timedelta(minutes=31)) == ["📦 Out for delivery today: Headphones from Shop."]
    assert run(store, NOW + timedelta(minutes=32)) == []


def test_records_without_facts_or_with_junk_facts_are_skipped(store):
    mail(store, None)
    mail(store, ["nonsense", {"kind": "parcel"}, {"kind": "parcel", "item": "Cable", "status": "teleported"}])
    assert run(store) == []
    assert [p["status"] for p in errands.parcels(store, NOW)] == ["known of"]


# subscriptions

def test_a_price_rise_is_told_once_the_old_price_was_settled(store):
    mail(store, [charge("Netflix", 12.99)], at=NOW - timedelta(days=3))
    mail(store, [charge("Spotify", 10.99)])
    assert run(store) == []  # they know what they signed up for
    month = NOW + timedelta(days=30)
    mail(store, [charge("Spotify", 10.99)], at=month)
    assert run(store, month) == []
    later = NOW + timedelta(days=61)
    mail(store, [charge("Spotify", 11.99)], at=later)
    assert run(store, later) == ["📈 Spotify went up from EUR 10.99 to EUR 11.99 a month."]
    subs = errands.subscriptions(store, later)
    spotify = next(s for s in subs["subscriptions"] if s["merchant"] == "Spotify")
    assert spotify["amount"] == 11.99 and spotify["last_charged"] == "2027-02-19"
    assert spotify["next_renewal"] == "2027-03-19"


def test_one_off_purchases_are_not_subscriptions_and_amounts_are_never_guessed(store):
    mail(store, [charge("Lidl", 23.40, recurring="")])
    mail(store, [charge("Gym", None)])
    assert run(store) == []
    subs = errands.subscriptions(store, NOW)
    assert [s["merchant"] for s in subs["subscriptions"]] == ["Gym"]
    assert "amount" not in subs["subscriptions"][0] and subs["per_month"] == {}


def test_the_digest_sums_up_subscriptions_a_month(store):
    mail(store, [charge("Netflix", 12.00), charge("Adobe", 120.00, recurring="yearly"),
                 charge("Club", 3.00, currency="GBP", recurring="weekly")])
    run(store)
    assert errands.digest_lines(store, NOW.date()) == ["- Subscriptions: EUR 22.00, GBP 13.00 a month (3 subscriptions)"]
    text = brief.digest(store, NOW)
    assert "- Subscriptions: EUR 22.00, GBP 13.00 a month (3 subscriptions)" in text


@pytest.mark.parametrize("taken, then", [
    (["2027-01-31", "2027-02-28"], date(2027, 3, 31)), (["2027-01-30", "2027-02-28", "2027-03-30"], date(2027, 4, 30)),
    (["2027-01-31", "2027-02-28", "2027-03-28"], date(2027, 4, 28)),  # they moved it
    (["2027-01-28", "2027-02-28"], date(2027, 3, 28)), (["2027-04-30"], date(2027, 5, 30))])
def test_a_short_month_doesnt_move_the_day_it_is_taken(store, taken, then):
    for day in taken:
        at = datetime.fromisoformat(f"{day}T08:00")
        mail(store, [charge("Streamio", 9.99)], at=at)
        run(store, at)
    [sub] = errands._subs_state(store.root)["subscriptions"]
    assert errands.next_renewal(sub, date.fromisoformat(taken[-1]) + timedelta(days=1)) == then


def test_the_day_is_kept_for_a_subscription_from_before_it_was_noted(store):
    mail(store, [charge("Streamio", 9.99)], at=datetime(2027, 1, 31, 8))
    run(store, datetime(2027, 1, 31, 8))
    path = store.root / "subscriptions.json"
    state = json.loads(path.read_text())
    del state["subscriptions"][0]["day"]
    path.write_text(json.dumps(state))
    mail(store, [charge("Streamio", 9.99)], at=datetime(2027, 2, 28, 8))
    run(store, datetime(2027, 2, 28, 8))
    assert errands.next_renewal(errands._subs_state(store.root)["subscriptions"][0], date(2027, 3, 1)) == date(2027, 3, 31)


def test_a_yearly_renewal_is_warned_three_days_before_in_the_day_only(store):
    mail(store, [charge("Adobe", 239.88, recurring="yearly", renews="2026-12-24")], at=NOW - timedelta(days=2),
         seen=NOW - timedelta(days=2))
    run(store, NOW - timedelta(days=2))
    night = datetime(2026, 12, 21, 3, 0)
    assert run(store, night) == []
    assert run(store, night.replace(hour=9)) == ["🔁 Adobe renews for a year on Thu 24 Dec: EUR 239.88."]
    assert run(store, night.replace(hour=12)) == []
    assert (date(2026, 12, 24), "Adobe renews (EUR 239.88)") in brief.upcoming(store, date(2026, 12, 21))


def test_a_free_trial_is_warned_the_day_before_it_turns_paid(store):
    mail(store, [charge("Duolingo", 9.99, trial_ends="2026-12-27")])
    assert run(store) == ["🆕 Free trial started: Duolingo, paid from Sun 27 Dec (EUR 9.99 a month)."]
    assert errands.subscriptions(store, NOW)["per_month"] == {}  # free for now
    assert run(store, datetime(2026, 12, 25, 10, 0)) == []
    assert run(store, datetime(2026, 12, 26, 10, 0)) == [
        ("⏳ The free trial of Duolingo turns paid tomorrow: then it costs EUR 9.99 a month.")]
    assert errands.subscriptions(store, datetime(2026, 12, 28))["per_month"] == {"EUR": 9.99}


def test_a_forgotten_subscription_stays_gone_until_it_charges_again(store):
    mail(store, [charge("Netflix", 12.99)])
    run(store)
    assert errands.forget_subscription(store, "netflix") == "Netflix"
    assert run(store, NOW + timedelta(minutes=1)) == []
    assert errands.subscriptions(store, NOW)["subscriptions"] == []
    with pytest.raises(FilingError):
        errands.forget_subscription(store, "Netflix")
    later = NOW + timedelta(days=30)
    mail(store, [charge("Netflix.com", 12.99)], at=later)
    assert run(store, later) == []
    assert [s["merchant"] for s in errands.subscriptions(store, later)["subscriptions"]] == ["Netflix.com"]
    assert "Forgot the subscription to Netflix" in store._git("log", "--format=%s").stdout


def test_receipts_alone_make_a_monthly_subscription_and_count_as_charges(store, tmp_path):
    img = tmp_path / "r.jpg"
    img.write_bytes(b"x")
    for day in ("2026-09-05", "2026-10-05", "2026-11-05"):
        store.file_receipt(str(img), "Gym Plus", day, 30.00)
    assert run(store) == []  # the first look finds what was there already, quietly
    [gym] = errands.subscriptions(store, NOW)["subscriptions"]
    assert gym["merchant"] == "Gym Plus" and gym["amount"] == 30.0 and gym["found_in"] == "receipts"
    store.file_receipt(str(img), "Gym Plus", "2026-12-19", 35.00)
    assert run(store) == ["📈 Gym Plus went up from EUR 30.00 to EUR 35.00 a month."]
    for day in ("2026-10-01", "2026-10-15", "2026-11-01"):
        store.file_receipt(str(img), "Lidl", day, 30.00)  # not a month apart
    run(store)
    assert [s["merchant"] for s in errands.subscriptions(store, NOW)["subscriptions"]] == ["Gym Plus"]


def test_a_broken_file_is_never_overwritten(store):
    (store.root / "parcels.json").write_text("{oops", encoding="utf-8")
    mail(store, [parcel("out_for_delivery")])
    with pytest.raises(FilingError):
        run(store)
    assert (store.root / "parcels.json").read_text() == "{oops"
    assert "Arriving" not in brief.morning(store, Schedule(store), NOW)  # the brief still goes out


def test_the_tick_tells_you_and_the_brief_says_what_is_arriving(store):
    sent = []
    jobs.tick(store.root, now=NOW - timedelta(minutes=2), send=lambda t: True)
    mail(store, [parcel("out_for_delivery")], at=NOW - timedelta(minutes=1))
    done = jobs.tick(store.root, now=NOW + timedelta(minutes=10), send=lambda t: sent.append(t) or True)
    assert "parcels and subscriptions" in done
    assert "📦 Out for delivery today: Headphones from Shop." in sent
    text = brief.morning(store, Schedule(store), NOW)
    assert "**Arriving**\n- 📦 Today: Headphones from Shop (DHL)" in text


def test_renewal_warnings_keep_daytime_hours_where_the_owner_is(store, monkeypatch):
    from zoneinfo import ZoneInfo

    from black_box import travel

    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Amsterdam"))
    mail(store, [charge("Adobe", 239.88, recurring="yearly", renews="2026-12-24")], at=NOW - timedelta(days=2),
         seen=NOW - timedelta(days=2))
    run(store, NOW - timedelta(days=2))
    travel.set_location(store, "New York", now=NOW - timedelta(days=2))
    assert run(store, datetime(2026, 12, 21, 9, 0)) == []  # 03:00 in New York
    assert run(store, datetime(2026, 12, 21, 15, 0)) == ["🔁 Adobe renews for a year on Thu 24 Dec: EUR 239.88."]
