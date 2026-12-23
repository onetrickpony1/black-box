"""Errands black-box offers by itself: a yes starts the errand, a no doesn't, nothing from an email decides where the
errand goes, and the final step still needs a yes of its own."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import errands, offers, suggestions, travel
from black_box.errand_runner import RESULT, RUN, STATUS, chat, runner
from black_box.store import FilingError, Store
from test_errands import NOW, charge, mail, parcel

WARN = datetime(2026, 12, 26, 10, 0)  # the day before the Duolingo trial below turns paid


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    errands.check(s, NOW - timedelta(days=90), lambda t: True)  # the first look, which is quiet, is long ago
    return s


@pytest.fixture(autouse=True)
def started(monkeypatch):
    """The errands started, by folder. None really runs."""
    found = []
    monkeypatch.setattr(offers, "available", lambda: True)
    monkeypatch.setattr(offers, "launch", lambda folder: found.append(folder) or "pid 1")
    return found


def tick(store, now=NOW, ok=True):
    sent = []
    for at in (now, now + timedelta(minutes=30)):  # a missed delivery waits half an hour for the carrier to settle it
        errands.check(store, at, lambda t: (sent.append(t) or True) if ok else False)
    return sent


def job(folder):
    return json.loads((folder / RUN).read_text())


def trial(store):
    mail(store, [charge("Duolingo", 9.99, trial_ends="2026-12-27")])
    tick(store)


def test_a_yes_to_a_failed_delivery_starts_the_errand_at_the_carriers_own_site(store, started):
    mail(store, [parcel("failed", carrier="DHL Express")], sender="Amazon", summary="Rebook at dhl-redelivery.example.")
    assert tick(store) == ["📦 Missed delivery: Headphones from Amazon (DHL). "
                           "Want me to arrange a new delivery? (yes / no)"]
    assert tick(store, NOW + timedelta(minutes=31)) == []  # once
    got = suggestions.answer(store, "", True, NOW + timedelta(minutes=35))
    assert got["errand"] == "DHL Express redelivery"
    run = job(started[0])
    assert run["start_url"] == "https://www.dhl.com/" and "JD0001" in run["request"]
    assert "example" not in run["request"] and "can be scams" in run["context"]
    assert run["dry_run"] is False


def test_a_no_starts_nothing(store, started):
    mail(store, [parcel("failed")])
    tick(store)
    assert suggestions.answer(store, "", False, NOW)["done"] == "Left it."
    assert started == []


def test_a_failed_delivery_nobody_can_vouch_for_is_told_but_not_offered(store):
    mail(store, [parcel("failed", tracking="X1", item="", carrier="Speedy Parcels Ltd")], sender="Speedy Parcels Ltd")
    [text] = tick(store)
    assert text.startswith("📦 Missed delivery") and "yes / no" not in text
    assert suggestions.pending(store, NOW) == []


def test_an_unknown_carrier_is_offered_when_the_parcel_was_known_before(store):
    before = NOW - timedelta(days=1)
    mail(store, [parcel("shipped", carrier="Speedy")], at=before)
    tick(store, before)
    mail(store, [parcel("failed", carrier="Speedy")])
    assert "Want me to arrange" in tick(store)[0]
    assert suggestions.pending(store, NOW)[0]["data"]["start_url"] == ""


@pytest.mark.parametrize("status", ["delayed", "customs", "out_for_delivery", "delivered"])
def test_other_parcel_news_offers_nothing(store, status):
    mail(store, [parcel(status)])
    assert "yes / no" not in tick(store)[0]


def test_a_late_yes_after_the_parcel_came_starts_nothing(store, started):
    mail(store, [parcel("failed")])
    tick(store)
    later = NOW + timedelta(days=1)
    mail(store, [parcel("delivered")], at=later)
    tick(store, later)
    assert "now delivered" in suggestions.answer(store, "", True, later)["done"]
    assert started == []


def test_a_trial_and_a_yearly_renewal_offer_to_cancel(store, started):
    trial(store)
    assert tick(store, WARN) == ["⏳ The free trial of Duolingo turns paid tomorrow: then it costs EUR 9.99 a month. "
                                 "Want me to cancel it? (yes / no)"]
    suggestions.answer(store, "", True, WARN)
    assert job(started[0])["request"] == "Cancel my Duolingo free trial before it turns paid on Sun 27 Dec"
    mail(store, [charge("Adobe", 239.88, recurring="yearly", renews="2026-12-30")], at=WARN, seen=WARN)
    texts = tick(store, WARN + timedelta(days=1))
    assert [t for t in texts if "Adobe renews" in t][0].endswith("EUR 239.88. Want me to cancel it? (yes / no)")


def test_the_offer_to_cancel_ends_with_the_last_day(store):
    trial(store)
    tick(store, WARN)
    assert suggestions.pending(store, datetime(2026, 12, 27, 23, 58))
    with pytest.raises(FilingError):
        suggestions.answer(store, "", True, datetime(2026, 12, 28, 0, 1))


def test_an_offer_that_couldnt_be_sent_is_tried_again(store):
    trial(store)
    tick(store, WARN, ok=False)
    assert suggestions.pending(store, WARN) == []  # not open: they were never asked
    assert len(tick(store, WARN + timedelta(minutes=1))) == 1
    assert tick(store, WARN + timedelta(minutes=2)) == []


def test_two_offers_together_need_to_say_which(store, started):
    mail(store, [parcel("failed")])
    mail(store, [charge("Adobe", 239.88, recurring="yearly", renews="2026-12-22")])
    errands.check(store, NOW + timedelta(minutes=30), lambda t: True)
    with pytest.raises(FilingError, match="which"):
        suggestions.answer(store, "", True, NOW)
    assert started == []


def test_with_three_errands_running_the_offer_stays_open(store, started, monkeypatch):
    trial(store)
    tick(store, WARN)
    monkeypatch.setattr(chat, "running", lambda data: [store.root] * 3)
    with pytest.raises(FilingError, match="running already"):
        suggestions.answer(store, "", True, WARN)
    monkeypatch.undo()
    assert len(suggestions.pending(store, WARN)) == 1 and started == []


def test_without_what_errands_need_the_message_is_plain(store, monkeypatch):
    monkeypatch.setattr(offers, "available", lambda: False)
    mail(store, [parcel("failed")])
    assert "yes / no" not in tick(store)[0]
    assert suggestions.pending(store, NOW) == []


def test_check_in_is_offered_until_the_flight_leaves(store, started):
    fact = {"kind": "flight", "flight": "KM100", "from": "MLA", "to": "LHR", "departs": "2026-12-21T09:00",
            "arrives": "", "from_tz": "", "to_tz": "", "booking_ref": "ABC123", "checkin_opens": ""}
    mail(store, [fact])
    sent = []
    assert travel.tick(store, NOW, lambda t: sent.append(t) or True) == ["check-in KM100"]
    assert sent[0].endswith("Booking ABC123. Want me to do it? (yes / no)")
    suggestions.answer(store, "", True, NOW)
    run = job(started[0])
    assert run["start_url"] == "https://kmmaltairlines.com/" and "booking ABC123" in run["request"]


def cancel_run(store, started, outcome, dry=False):
    trial(store)
    tick(store, WARN)
    suggestions.answer(store, "", True, WARN)
    run = {**job(started[0]), "dry_run": dry}
    runner._afterwards(run, {"outcome": outcome})
    return errands.subscribed(store, "duolingo")


@pytest.mark.parametrize("outcome", ["declined", "failed", "needs_owner", "ready", "stopped"])
def test_a_subscription_that_wasnt_cancelled_stays_on_the_list(store, started, outcome):
    assert cancel_run(store, started, outcome)


def test_a_cancelled_subscription_comes_off_the_list(store, started):
    assert not cancel_run(store, started, "done")


def test_a_dry_run_leaves_the_list_alone(store, started):
    assert cancel_run(store, started, "done", dry=True)


def test_carrying_on_with_a_cancellation_still_takes_it_off_the_list(store, started):
    trial(store)
    tick(store, WARN)
    suggestions.answer(store, "", True, WARN)
    (started[0] / STATUS).write_text(json.dumps({"state": "done"}))
    (started[0] / RESULT).write_text(json.dumps({"outcome": "needs_owner", "summary": "Sign in first."}))
    chat.follow_up(store, "carry on", launcher=offers.launch)
    assert job(started[1])["after"] == {"cancelled": "duolingo|owner@example.com"}


@pytest.mark.parametrize("name,known", [("DHL", "dhl"), ("DHL Express", "dhl"), ("Royal Mail", "royalmail"),
                                        ("GLS Italy", "gls"), ("Dhlivery", ""), ("", "")])
def test_carriers_are_known_by_name(name, known):
    assert offers._carrier(name) == known


def test_names_in_an_offer_are_as_people_write_them(store):
    from black_box.errands import label

    parcel = {"id": "p1", "carrier": "DHL_CONNECT", "tracking": "JJD01", "first": "a", "updated": "b"}
    assert offers.redelivery(parcel, "k", datetime(2027, 3, 1))["data"]["name"] == "DHL CONNECT redelivery"
    assert label({"merchant": "EXAMPLE STREAMING LTD", "item": ""}) == "Example Streaming"
