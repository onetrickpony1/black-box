"""One answer to "what are you keeping an eye on?": every kind, what comes first in time first, and short."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import caretaker, checks, loose_ends, mail, usage, watching
from black_box.store import Store

NOW = datetime(2026, 12, 22, 12, 0)  # a Tuesday
TODAY = NOW.date()


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return store


def parcel(ident, item, status="shipped", eta="", **more):
    return {"id": ident, "item": item, "merchant": "", "carrier": "DHL", "tracking": ident, "status": status, "eta": eta,
            "updated": NOW.isoformat(), "told": [], "tell": {}, "live": True, **more}


def fill(box):
    checks.begin(box, "a table for two at the bistro", "2026-12-25T20:00", "The bistro", now=NOW - timedelta(days=1))
    items = checks._load(box)
    items[0]["looks"] = {"day": TODAY.isoformat(), "n": 3}
    checks.path(box).write_text(json.dumps(items))
    loose_ends.add(box, "Example Shop", "the kettle", "refund", since="2026-12-17", now=NOW)
    (box.root / "parcels.json").write_text(json.dumps({"parcels": [
        parcel("1", "Lamp"), parcel("2", "Books", eta="2026-12-29"), parcel("3", "Shoes", "delivered", delivered=TODAY.isoformat())]}))
    (box.root / "subscriptions.json").write_text(json.dumps({"subscriptions": [
        {"key": "filmly", "merchant": "Filmly", "item": "", "account": "", "trial_ends": "2026-12-28", "source": "mail"}]}))
    pdf = box.root / "p.pdf"
    pdf.write_bytes(b"%PDF passport")
    box.file_doc(str(pdf), "id", "Passport", expires="2027-03-12")


def test_everything_in_one_line_the_first_to_happen_first(box):
    fill(box)
    got = watching.watching(box, NOW)
    assert got == {"say": "The bistro (until Fri, looked 3 times today); the Filmly trial (turns paid on Mon 28 Dec); 2 parcels on their "
                          "way; the refund for the kettle (day 6 of about 17); Passport (runs out on Fri 12 Mar)."}


def test_nothing_is_said_as_nothing(box):
    assert watching.watching(box, NOW) == {"say": "Nothing special right now."}
    mail.save_accounts([mail.Account("owner@example.com", "right")])
    assert watching.watching(box, NOW)["say"] == "Nothing special right now, only your mail and your calendar, as always."


def test_what_is_late_or_comes_today_is_first(box):
    fill(box)
    loose_ends.add(box, "the landlord", "the boiler", "answer", by="2026-12-20", now=NOW - timedelta(days=9))
    state = json.loads((box.root / "parcels.json").read_text())
    state["parcels"][0]["status"] = "out_for_delivery"
    state["parcels"].append(parcel("4", "Mug", "ready", collect_by="2026-12-23"))
    (box.root / "parcels.json").write_text(json.dumps(state))
    said = watching.watching(box, NOW)["say"].split("; ")
    assert said[:3] == ["Lamp (comes today)", "an answer from the landlord about the boiler (late, expected by Sun 20 Dec)",
                        "mug (ready to collect, until tomorrow)"]
    assert "books (expected on Tue 29 Dec)" in said


def test_more_than_can_be_read_out_is_counted(box):
    fill(box)
    for n in range(5):
        loose_ends.add(box, f"Shop {n}", f"thing {n}", "refund", by=f"2027-01-0{n + 1}", now=NOW)
    got = watching.watching(box, NOW)
    assert got["say"].count(";") == watching.SAID and got["say"].endswith("; and 3 more, further off.") and len(got["more"]) == 3
    assert "Passport" in got["more"][-1]


def test_a_pause_and_what_doesnt_work_are_said(box):
    fill(box)
    ends = int((NOW + timedelta(days=1)).timestamp())
    usage.note(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "utilization": 0.95, "resetsAt": ends,
                                                                         "rateLimitType": "seven_day"}}), NOW)
    caretaker.save_state({"problems": {"mail:x": {"label": "mail to work", "told": NOW.isoformat()}, "disk": {"label": "d", "told": ""}}})
    say = watching.watching(box, NOW)["say"]
    assert say.startswith("The bistro (until Fri, paused until tomorrow 12:00 for Claude's limit); ")
    assert say.endswith("Not working right now: mail to work.")


def test_a_part_that_cant_be_read_is_named_and_the_rest_is_said(box, monkeypatch):
    fill(box)
    monkeypatch.setattr(watching, "_parcels", None)
    monkeypatch.setattr(loose_ends, "_state", lambda store: 1 / 0)
    say = watching.watching(box, NOW)["say"]
    assert "The bistro" in say and say.endswith("I couldn't look at what others owe you and the parcels.")


def test_a_gift_and_what_the_owner_left_out_stay_out(box):
    box.file_receipt("", "Toy Shop", "2026-12-20", 20.0, category="gifts", return_by="2027-01-05")
    assert watching.watching(box, NOW) == {"say": "Nothing special right now."}
