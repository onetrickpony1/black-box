"""What black-box posts by itself through a day: nothing twice, nothing stale, nothing that can be misread, and no bed-time
messages that can wait. Made-up names."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import ahead, brief, hours, plans, sheet, suggestions, there_and_back, travel
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 22, 9, 0)  # a Tuesday


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: travel.ZoneInfo("Europe/Malta"))

    class Box:
        store = Store(tmp_path / "box")
        events: list = []

        def __init__(self):
            self.store.init()
            self.sched = Schedule(self.store, ran_path=tmp_path / "tick.json")
            self.events, self.sent = [], []

        def event(self, title, start, end="", where="", description=""):
            if not end:
                end = start if "T" in start else str(date.fromisoformat(start) + timedelta(days=1))
            self.events.append({"title": title, "start": start, "end": end, "all_day": "T" not in start, "where": where,
                                "description": description})

        def brief(self, now=NOW):
            return brief.morning(self.store, self.sched, now)

        def send(self, text):
            self.sent.append(text)
            return True

        def mail(self, *facts):
            path = self.store.root / "mail/2026/12/01.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"id": "m", "time": "2026-12-01T10:00:00", "facts": facts}) + "\n")

    b = Box()
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: sorted(
        (e for e in b.events if brief.calendar._overlaps(e, day, end or day)), key=lambda e: e["start"]))
    return b


def flight(code, out, to, departs, arrives, zones, ref="ABC123"):
    return {"kind": "flight", "flight": code, "from": out, "to": to, "departs": departs, "arrives": arrives,
            "from_tz": zones[0], "to_tz": zones[1], "booking_ref": ref}


FIRST = flight("XX10", "Malta", "London", "2026-12-23T03:30", "2026-12-23T05:45", ("Europe/Malta", "Europe/London"))
NEXT = flight("XX20", "London", "New York", "2026-12-23T08:00", "2026-12-23T11:10", ("Europe/London", "America/New_York"))
BACK = flight("XX30", "New York", "Malta", "2027-01-01T19:00", "2027-01-02T08:20", ("America/New_York", "Europe/Malta"))


# the brief

def test_what_is_over_isnt_said_and_what_goes_on_says_until_when(box):
    box.event("Night shift", "2026-12-21T22:00", "2026-12-22T06:00")
    box.event("Early call", "2026-12-22T08:00", "2026-12-22T08:30")
    assert box.brief() == "Good morning. Nothing on today."
    box.event("Long shift", "2026-12-21T22:00", "2026-12-22T12:00")
    box.event("Trip to the coast", "2026-12-21", "2026-12-24")
    box.event("Dentist", "2026-12-22T11:00", "2026-12-22T11:30")
    assert box.brief() == "Good morning. Long shift until 12:00 · Dentist 11:00 · Trip to the coast (until Wed 23 Dec)."


def test_a_reminder_with_a_time_in_its_words_has_its_own_time_first(box):
    box.sched.remind("2026-12-22 18:00", "Be home by 18:30", now=NOW)
    assert box.brief() == "Good morning. 18:00 Be home by 18:30."


def test_a_day_too_full_for_the_first_line_is_listed_whole(box):
    for hour in (10, 12, 14, 16):
        box.event(f"Thing {hour}", f"2026-12-22T{hour}:00", f"2026-12-22T{hour}:30")
    text = box.brief()
    assert text.startswith("Good morning. Thing 10 10:00 · Thing 12 12:00 · Thing 14 14:00.\n\n**Today**\n- 10:00-10:30 Thing 10")
    assert text.count("\n- ") == 4


def test_a_place_is_short_enough_for_a_phone(box):
    box.event("Call", "2026-12-22T10:00", "2026-12-22T10:30", where="https://meet.example.com/abc?authuser=0")
    box.event("Dentist", "2026-12-22T11:00", "2026-12-22T11:30", where="Example Clinic, 12 Long Street, 1234 AB Exampletown, Malta")
    text = box.brief()
    assert "(online)" in text and "(Example Clinic, 12 Long Street)" in text and "http" not in text


def test_what_starts_before_tomorrows_brief_is_said_today(box):
    box.event("Train to Exampletown", "2026-12-23T07:10", "2026-12-23T09:00", where="Platform 2")
    box.event("Lunch", "2026-12-23T13:00")
    text = box.brief()
    assert text == ("Good morning. Train to Exampletown tomorrow 07:10.\n\n**Early tomorrow**\n"
                    "- 07:10-09:00 Train to Exampletown (Platform 2)")
    box.events.clear()
    for day in (22, 23, 24):  # every day's isn't news
        box.event("Swim", f"2026-12-{day}T07:00", f"2026-12-{day}T07:30")
    assert box.brief() == "Good morning. Nothing on today."


def test_coming_up_is_in_order_whatever_it_comes_from(box, tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF")
    box.store.file_doc(str(pdf), "insurance", "Travel insurance", expires="2026-12-28")
    box.event("Biology exam", "2026-12-24T09:00", "2026-12-24T11:00")
    assert "**Coming up**\n- Thu 24 Dec: Biology exam, 09:00\n- Mon 28 Dec: Travel insurance expires" in box.brief()


def test_what_asks_again_in_a_moment_is_only_counted(box):
    for what, at in (("Renew the card", "10:00"), ("Post the parcel", "10:00"), ("Buy a lamp", "17:00")):
        box.sched.remind(f"2026-12-21T{at}", what, now=NOW - timedelta(days=1), until_done=True)
    box.sched.tick(box.send, {}, now=NOW - timedelta(hours=16))  # the evening before
    assert box.brief() == "Good morning. 3 things still to do.\n\n**Still to do**\n- ⏰ Buy a lamp"


# reminders

def test_reminders_of_one_minute_are_one_message_and_only_what_can_be_answered_has_a_number(box):
    before = NOW - timedelta(days=1)
    box.sched.remind("2026-12-22T09:00", "Pay the plumber", now=before, until_done=True)
    box.sched.remind("2026-12-22T09:00", "Take the pills", now=before, repeat="daily")
    box.sched.tick(box.send, {}, now=NOW)
    assert box.sent == ["⏰ Take the pills\n⏰ Pay the plumber"]
    box.sched.remind("2026-12-23T09:00", "Call the bank", now=NOW, until_done=True)
    box.sched.tick(box.send, {}, now=NOW + timedelta(days=1))
    assert box.sent[-1].splitlines() == [
        "⏰ Take the pills", "⏰ 1. Still to do (since Tue 22 Dec): Pay the plumber", "⏰ 2. Call the bank",
        "Done (which number?), later, or stop asking?"]


def test_a_message_that_cant_go_out_keeps_all_its_reminders(box):
    for what in ("One", "Two"):
        box.sched.remind("2026-12-22T09:00", what, now=NOW - timedelta(days=1))
    box.sched.tick(lambda t: False, {}, now=NOW)
    box.sched.tick(box.send, {}, now=NOW + timedelta(minutes=1))
    assert box.sent == ["⏰ One\n⏰ Two"] and box.sched.reminders() == []


def test_a_deadlines_reminder_has_its_date_as_it_is_read_on_later_days(box):
    made = suggestions.add(box.store, "add_reminder", "x", {"due": "2026-12-23", "what": "Essay", "from": ""}, "k", NOW)
    suggestions.answer(box.store, made["id"], True, NOW)
    assert box.sched.reminders()[0]["text"] == "Essay: due Wed 23 Dec"


def test_a_date_most_of_a_year_away_has_its_year():
    assert suggestions.when_text("2027-12-20", NOW) == "Mon 20 Dec 2027"
    assert suggestions.when_text("2027-01-04T10:00", NOW) == "Mon 4 Jan 10:00"
    p = {"title": "Nina", "start": "2027-12-20T10:00", "tz": "Europe/Malta"}
    assert plans._said(p, NOW, "Europe/Malta") == "Nina, Mon 20 Dec 2027 10:00"
    assert plans._said({**p, "start": "2026-12-22T18:00"}, NOW, "Europe/Malta") == "Nina, today 18:00"


# travel

def test_a_check_in_opening_at_night_waits_for_the_morning_and_one_booking_is_one_message(box):
    box.mail(FIRST, NEXT)
    for at in ("03:30", "06:59", "07:00", "07:01", "09:00", "12:00"):
        travel.tick(box.store, datetime.fromisoformat(f"2026-12-22T{at}"), box.send)
        assert len(box.sent) == (at >= "07:00")
    assert "XX10" in box.sent[0]


def test_a_check_in_isnt_held_until_it_is_too_late(box):
    box.mail(FIRST)
    travel.tick(box.store, datetime(2026, 12, 22, 23, 0), box.send)  # the computer was off all day
    assert len(box.sent) == 1


def test_changing_planes_isnt_landing(box):
    box.mail(FIRST, NEXT)
    travel.tick(box.store, NOW, box.send)
    box.sent.clear()
    assert travel.tick(box.store, datetime(2026, 12, 23, 6, 45), box.send) == []
    assert travel.tick(box.store, datetime(2026, 12, 23, 17, 10), box.send) == ["landed XX20"]
    assert box.sent == ["🛬 Landed in New York? Your brief and reminders will follow New York time."]


def test_the_brief_says_an_early_flight_the_day_before_and_none_that_has_landed(box):
    box.mail(FIRST, BACK)
    box.event("Flight to London (XX 10)", "2026-12-23T03:30", "2026-12-23T06:45")  # Gmail puts it there too
    text = box.brief()
    assert text == ("Good morning. XX10 Malta to London tomorrow 03:30.\n\n**Travel**\n"
                    "- ✈️ Tomorrow: XX10 Malta to London, departs 03:30, lands 05:45 (local times). Booking ABC123")
    assert box.brief(datetime(2027, 1, 2, 9, 0)) == "Good morning. Nothing on today."  # it landed at 08:20
    box.events.clear()
    box.mail({"kind": "stay", "place": "Hotel Example", "city": "London", "tz": "Europe/London", "from": "2026-12-22",
              "to": "2026-12-24"})
    box.event("Stay at Hotel Example", "2026-12-22", "2026-12-25")
    box.event("Dinner at Hotel Example", "2026-12-22T19:00", "2026-12-22T21:00")
    assert box.brief() == ("Good morning. Check in at Hotel Example · Dinner at Hotel Example 19:00.\n\n**Travel**\n"
                           "- 🏨 Check in at Hotel Example, London")


def test_home_by_a_date_alone_is_asked_that_evening(box):
    travel.set_location(box.store, "London", until="2026-12-23", now=NOW)
    assert travel.tick(box.store, datetime(2026, 12, 23, 1, 0), box.send) == ["home again"]
    there_and_back.tick(box.store, datetime(2026, 12, 23, 17, 59), box.send)
    assert not travel.away(box.store.root, datetime(2026, 12, 23, 1, 0)) and box.sent == []
    there_and_back.tick(box.store, datetime(2026, 12, 23, 18, 0), box.send)
    there_and_back.tick(box.store, datetime(2026, 12, 23, 18, 1), box.send)
    assert box.sent == ["🏠 Home again? Nothing waiting. Tell me if you're still away."]


def test_away_the_digest_and_the_calendars_answers_have_the_owners_clock(box, monkeypatch):
    travel.set_location(box.store, "Tokyo", now=NOW)
    box.event("Call with Sam", "2026-12-28T20:00", "2026-12-28T21:00")  # 04:00 the next day in Tokyo
    assert "- Tue 29 Dec: Call with Sam, 04:00" in brief.digest(box.store, datetime(2026, 12, 27, 10, 0))
    monkeypatch.setattr(ahead, "at_once", lambda *a, **k: {"events": box.events, "as_of": NOW.isoformat(), "missing": [],
                                                           "old": False, "refused": []})
    out = ahead.answer(box.store.root, date(2026, 12, 28), date(2026, 12, 29), now=NOW)
    assert out["events"][0]["start"] == "2026-12-29T04:00"


# the week

def test_the_digest_says_what_comes_back_once(box):
    for n in range(10):
        box.event("Stand-up", f"{date(2026, 12, 28) + timedelta(days=n)}T09:30")
    box.event("Choir", "2026-12-29T19:00")
    box.event("Choir", "2027-01-05T19:00")
    box.event("Conference", "2027-01-04", "2027-01-08")
    assert brief.digest(box.store, datetime(2026, 12, 27, 18, 0)).split("**Next two weeks**\n")[1].splitlines() == [
        "- Mon 28 Dec: Stand-up, 09:30, and 9 more times", "- Tue 29 Dec: Choir, 19:00, and again on Tue 5 Jan",
        "- Mon 4 Jan: Conference (until Thu 7 Jan)"]


def test_a_day_that_wasnt_told_isnt_counted_as_behind(box):
    hours.set_up(box.store, "Clinic", start="2026-12-14", end="2027-02-26", total=200, weekly=20, now=datetime(2026, 12, 13, 12))
    for day in (14, 15, 17, 18):
        out = hours.log(box.store, 4, "x", now=datetime(2026, 12, day, 21))
    assert out["say"] == "Week 1: 16 h, 16 of 200. Wednesday isn't in it yet."
    assert "from 14 Dec 2026 to 26 Feb 2027" in hours._setup_text(hours._load(box.store)[0])


def test_the_sheet_fits_a_long_name_and_leaves_out_holidays_that_were_no_working_days():
    job = {"name": "Internship at the Example Clinic for Everything That Can Be Looked At Twice, Exampletown", "supervisor": "",
           "assignment": "Survey", "share": [], "total": 100, "days": "mon,tue"}
    data = sheet.hours(job, [(date(2026, 12, 21), {"hours": 6, "what": "x", "assignment": 2})], date(2026, 12, 21),
                       date(2026, 12, 31), (2, 0), 6, {"2026-12-25": "Christmas Day", "2026-12-28": "Some day"}).decode("latin-1")
    assert data.count("/B 16 Tf") == 2 and "Some day" in data and "Christmas" not in data


def test_money_back_isnt_money_spent(box):
    sunday = datetime(2026, 12, 27, 18, 0)
    box.store.file_receipt("", "Example Shop", "2026-12-22", -12)
    assert brief.digest(box.store, sunday).startswith("Your week: EUR 12.00 back, and nothing spent that I know of.")
    box.store.file_receipt("", "Example Grocer", "2026-12-23", 20, category="groceries")
    assert brief.digest(box.store, sunday).startswith("Your week: EUR 20.00 spent on groceries, EUR 12.00 back.")


# a no taken back

def offer(box, action, key, **more):
    return suggestions.add(box.store, action, f"{key}? (yes / no)", {"when": "2026-12-23T10:00", "text": key}, key, NOW, **more)["id"]


@pytest.mark.parametrize("by_id", [True, False])
def test_actually_yes_after_a_no(box, by_id):
    sid = offer(box, "add_reminder", "Essay")
    suggestions.push_new(box.store, box.send, NOW)
    suggestions.answer(box.store, "", False, NOW)
    given = sid if by_id else ""
    with pytest.raises(FilingError):
        suggestions.answer(box.store, given, False, NOW)
    assert "Reminder set" in suggestions.answer(box.store, given, True, NOW + timedelta(minutes=5))["done"]
    with pytest.raises(FilingError):  # once
        suggestions.answer(box.store, given, True, NOW + timedelta(minutes=6))
    assert len(box.sched.reminders()) == 1


def test_a_no_isnt_taken_back_late_or_when_the_offer_is_stale_or_was_final(box, monkeypatch):
    done = []
    monkeypatch.setitem(suggestions.ACTIONS, "signal_message", lambda *a: done.append(1) or {})
    ids = [offer(box, "add_reminder", "Old"), offer(box, "add_reminder", "Stale", expires=NOW + timedelta(minutes=2)),
           offer(box, "signal_message", "Tell Nina")]
    for sid in ids:
        suggestions.answer(box.store, sid, False, NOW)
    for sid, later in zip(ids, (timedelta(hours=7), timedelta(minutes=3), timedelta(minutes=1)), strict=True):
        with pytest.raises(FilingError, match="declined already"):
            suggestions.answer(box.store, sid, True, NOW + later)
    with pytest.raises(FilingError, match="no to more than one"):  # a bare yes never picks one of several
        suggestions.answer(box.store, "", True, NOW + timedelta(minutes=1))
    assert not done and not box.sched.reminders()
