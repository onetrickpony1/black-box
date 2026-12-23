"""The evening before and the evening after, coming home, leaving, and a day with nothing open. Made-up names."""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from black_box import (ahead, all_clear, bills, brief, calendar, errands, evening, hours, jobs, lists, loose_ends, mail, mentions,
                       money, offers, posted, suggestions, there_and_back, travel, trips)
from black_box.schedule import Schedule
from black_box.store import Store
from tests_mail import mail as email
from tests_mail import parcel

DAY = datetime(2026, 12, 30)  # a Wednesday, with the turn of the year just ahead
AT_ONCE = ahead.at_once
MORNING, EVENING = DAY.replace(hour=9), DAY.replace(hour=20)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Amsterdam"))

    class Box:
        store = Store(tmp_path / "box")
        readable = True

        def __init__(self):
            self.store.init()
            self.root, self.sched = self.store.root, Schedule(self.store)
            self.events, self.sent = [], []

        def event(self, title, start, end="", where="", **more):
            if not end:
                end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat(timespec="minutes") if "T" in start else \
                    str(date.fromisoformat(start) + timedelta(days=1))
            self.events.append({"title": title, "start": start, "end": end, "all_day": "T" not in start, "where": where,
                                "description": "", **more})

        def known(self, cfg, first, last, now=None, root=None):
            if not self.readable:
                raise calendar.Unread("not now")
            return {"events": [e for e in self.events if calendar._overlaps(e, first, last)], "as_of": "", "missing": [],
                    "old": False, "refused": []}

        def send(self, text, voice=False):
            self.sent.append(text)
            return True

        def tick(self, now, send=None):
            """The whole minute tick; gives what it posted."""
            self.sent = []
            jobs.tick(self.root, now, send or self.send)
            return self.sent

        def checkin(self, now=EVENING):
            """The check-in and tomorrow's line, as they are posted."""
            return evening.with_tomorrow(self.store, self.sched, evening.question(self.store, now), now)

        def person(self, name):
            self.store.file_note("people", name, "A friend.", when="2026-01-01")

        def trip(self, *legs):
            """(place, zone, leaves, lands) of each journey in the calendar."""
            trips._write({"trips": [{"kind": "journey", "title": f"To {place}", "place": place, "tz": zone, "start": out,
                                     "end": there} for place, zone, out, there in legs]})

        def around(self, now):
            self.sent = []
            there_and_back.tick(self.store, now, self.send)
            return self.sent

    b = Box()
    monkeypatch.setattr(ahead, "at_once", b.known)
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: sorted(
        (e for e in b.events if calendar._overlaps(e, day, end or day)), key=lambda e: e["start"]) if b.readable else None)
    return b


# the evening looks ahead

def test_an_early_exam_is_said_the_evening_before(box):
    box.event("Statistics exam", "2026-12-31T09:00", "2026-12-31T11:00", "room C1.04")
    assert box.checkin() == brief.CHECKIN + "\nTomorrow starts early: Statistics exam 09:00, room C1.04."


@pytest.mark.parametrize("title, start, says", [
    ("Dentist", "2026-12-31T08:00", "Tomorrow starts early: Dentist 08:00."),
    ("Dentist", "2026-12-31T10:30", "Tomorrow morning: Dentist 10:30."),
    ("Dentist", "2026-12-31T10:31", ""),
    ("Biology exam", "2026-12-31T14:00", "Tomorrow: Biology exam 14:00."),
    ("Hand in essay", "2026-12-31", "Tomorrow: Hand in essay."),
    ("Train to Antwerp", "2026-12-31T11:40", "Tomorrow morning: Train to Antwerp 11:40."),
    ("Personal training", "2026-12-31T11:40", ""),
    ("Flight to Malta", "2026-12-31T02:30", "Tonight: Flight to Malta 02:30."),
    ("Fireworks", "2026-12-31T00:00", ""),  # that is tonight's plan, not an early morning
    ("Dentist", "2027-01-01T08:00", ""), ("Nina's birthday", "2026-12-31", ""),
])
def test_what_counts_as_an_unusual_morning(box, title, start, says):
    box.event(title, start)
    assert evening.tomorrow(box.store, box.sched, EVENING) == says


def test_the_first_morning_of_a_new_year(box):
    box.event("Swim in the sea", "2027-01-01T08:15")
    assert evening.tomorrow(box.store, box.sched, datetime(2026, 12, 31, 20)) == "Tomorrow starts early: Swim in the sea 08:15."


def test_what_comes_every_week_or_every_day_is_no_news(box):
    for week in range(-2, 3):
        box.event("Physio", f"{date(2026, 12, 31) + timedelta(weeks=week)}T08:30")
    for day in (29, 30, 31):
        box.event("Early shift", f"2026-12-{day}T07:00")
    box.event("Statistics lecture 5", "2026-12-31T08:45")
    box.event("Statistics lecture 6", "2027-01-05T11:00")  # another hour and day: still the lecture of every week
    assert box.checkin() == brief.CHECKIN


def test_two_things_and_a_reminder_about_one_of_them(box):
    box.event("Plumber", "2026-12-31T08:00")
    box.event("Biology exam", "2026-12-31T09:30")
    box.sched.remind("2026-12-31T07:30", "The plumber comes at 8", now=MORNING)
    box.sched.remind("2026-12-31T07:00", "Pills", repeat="daily", now=MORNING)
    box.sched.remind("2026-12-31T08:30", "Call the bank", until_done=True, now=MORNING)
    assert evening.tomorrow(box.store, box.sched, EVENING) == "Tomorrow starts early: Plumber 08:00, then Biology exam 09:30."
    box.events.clear()
    assert evening.tomorrow(box.store, box.sched, EVENING) == "Tomorrow starts early: 07:30 The plumber comes at 8."


def test_the_brief_leaves_it_to_the_evening_except_a_journey(box):
    box.event("Dentist", "2026-12-31T08:00")
    [text] = box.tick(MORNING)
    assert text == "Good morning. Nothing on today."
    box.readable = False  # what the brief knew is still said when the calendar can't be read tonight
    assert box.tick(EVENING)[-1] == brief.CHECKIN + "\nTomorrow starts early: Dentist 08:00."


def test_a_train_the_brief_said_is_a_time_for_the_alarm_in_the_evening(box):
    box.event("Train to Antwerp", "2026-12-31T07:10", where="Platform 2")
    assert "Train to Antwerp tomorrow 07:10" in box.tick(MORNING)[0]
    assert box.tick(EVENING) == [brief.CHECKIN + "\nTime to set an alarm: Train to Antwerp 07:10, Platform 2."]


def test_a_flight_from_the_mail_is_said_once_though_it_is_in_the_calendar_too(box):
    email(box.store, [FLIGHT], at=datetime(2026, 12, 1))
    box.event("Flight to Malta (XX 10)", "2026-12-31T07:10")
    assert evening.tomorrow(box.store, box.sched, EVENING) == "Tomorrow starts early: XX10 Amsterdam to Malta 07:10."


def test_with_the_check_in_off_or_skipped_it_comes_alone_and_only_for_what_is_before_the_brief(box):
    box.event("Biology exam", "2026-12-31T14:00")
    box.sched.skip("checkin", DAY.date(), now=MORNING)
    box.tick(MORNING)
    assert box.tick(EVENING) == []
    box.sched.set_job("checkin", off=True)
    box.events.clear()
    box.event("Dentist", "2027-01-01T08:00")
    tomorrow = EVENING + timedelta(days=1)
    assert box.tick(tomorrow - timedelta(minutes=1)) == []
    assert box.tick(tomorrow, lambda t: False) == []  # it couldn't go out
    assert box.tick(tomorrow + timedelta(minutes=1)) == ["🌅 Tomorrow starts early: Dentist 08:00."]
    assert box.tick(tomorrow + timedelta(minutes=2)) == []


def test_it_can_be_left_out_and_then_the_brief_says_it_again(box):
    box.event("Dentist", "2026-12-31T08:00")
    mentions.leave_out(box.store, "tomorrow", now=MORNING)
    assert box.checkin() == brief.CHECKIN
    assert "Dentist tomorrow 08:00" in brief.morning(box.store, box.sched, MORNING)


def test_abroad_it_is_the_owners_morning(box):
    travel.set_location(box.store, "Tokyo", now=MORNING)
    box.event("Call with Sam", "2026-12-31T00:30")  # 08:30 in Tokyo
    assert evening.tomorrow(box.store, box.sched, datetime(2026, 12, 30, 12)) == "Tomorrow starts early: Call with Sam 08:30."


def test_an_unread_calendar_adds_nothing(box):
    box.readable = False
    assert box.checkin() == brief.CHECKIN


# the check-in about the day

def test_the_check_in_names_what_was_on(box):
    box.person("Nina Vella")
    box.event("Statistics exam", "2026-12-30T09:00")
    box.event("Lunch with Nina", "2026-12-30T12:30")
    box.event("Haircut", "2026-12-30T16:00")  # from nobody they told of: left alone
    box.event("Dinner with Nina", "2026-12-30T19:30", "2026-12-30T22:00")  # still going on
    assert box.checkin() == "🌙 How was today? Lunch with Nina, and the Statistics exam."


@pytest.mark.parametrize("title", ["Hospital with Nina", "Nina's birthday", "Nina's funeral", "Statistics lecture with Nina"])
def test_what_isnt_named(box, title):
    box.person("Nina")
    box.event(title, "2026-12-30T12:30")
    assert box.checkin() == brief.CHECKIN


def test_a_name_that_is_also_a_word_and_a_day_in_somebody_elses_calendar(box):
    box.person("Will")
    box.event("They will call", "2026-12-30T12:30")
    box.person("Nina")
    box.event("Lunch Nina and Bo", "2026-12-30T12:30", calendars=["Nina"])
    assert box.checkin() == brief.CHECKIN


def test_what_was_called_off_isnt_asked_about(box, monkeypatch):
    monkeypatch.setattr(ahead, "at_once", AT_ONCE)
    monkeypatch.setattr(ahead, "_parts", lambda: [{"start": date(2026, 1, 1), "end": date(2027, 12, 1), "at": MORNING, "events": [
        {"title": "Lunch with Nina", "start": "2026-12-30T12:30", "end": "2026-12-30T13:30", "all_day": False, "where": "",
         "description": "", "calendar": ""}]}])
    box.person("Nina")
    assert evening.hooks(box.store, EVENING) == "Lunch with Nina"
    calendar.skip("Lunch with Nina", DAY.date(), now=MORNING)
    assert evening.hooks(box.store, EVENING) == ""


def test_a_plan_told_to_the_chat_is_named_and_one_called_off_isnt(box):
    from black_box import plans

    said = plans.plan(box.store, "Choir practice", "2026-12-30T17:00", now=MORNING)
    box.event("Choir practice", "2026-12-30T17:00")
    assert box.checkin() == "🌙 How was today? Choir practice."
    plans.plan(box.store, change=said["id"], off=True, now=MORNING)
    box.events.clear()
    assert box.checkin() == brief.CHECKIN


def at(monkeypatch, moment):
    """Filing happens at this moment, for git and for the inbox."""
    stamp = moment.astimezone().isoformat()
    monkeypatch.setenv("GIT_COMMITTER_DATE", stamp)
    monkeypatch.setenv("GIT_AUTHOR_DATE", stamp)


def test_a_day_already_told_is_only_asked_for_more_and_not_chased(box, monkeypatch):
    at(monkeypatch, DAY.replace(hour=15))
    box.store.file_note("things", "Statistics exam", "Passed, 8.5", when="2026-12-30")
    box.event("Statistics exam", "2026-12-30T09:00")
    assert box.checkin() == "🌙 How was today? The Statistics exam."  # one thing told isn't the day
    for shop in ("Example Shop", "Corner Cafe"):
        box.store.file_receipt("", shop, "2026-12-30", 4)
    [text] = box.tick(EVENING)
    assert text == "🌙 Anything to add about today? I have what you said about Statistics exam and two receipts."
    monkeypatch.setattr(brief, "_wrote_since", lambda since: False)
    assert box.tick(DAY.replace(hour=22)) == []


def test_receipts_alone_tell_nothing_and_a_private_note_isnt_named(box, monkeypatch):
    at(monkeypatch, DAY.replace(hour=15))
    for shop in ("Example Shop", "Corner Cafe", "Bakery"):
        box.store.file_receipt("", shop, "2026-12-30", 4)
    assert box.checkin() == brief.CHECKIN
    box.store.file_note("things", "Therapy", "Went well", when="2026-12-30")
    assert box.checkin() == "🌙 Anything to add about today? I have what you told me and three receipts."


def test_the_hours_are_still_asked_and_chased_on_a_day_already_told(box, monkeypatch):
    hours.set_up(box.store, "Clinic", start="2026-12-14", end="2027-02-26", total=200, weekly=20, now=datetime(2026, 12, 13, 12))
    at(monkeypatch, DAY.replace(hour=15))
    box.store.file_note("things", "Bike", "Fixed the chain", when="2026-12-30")
    box.store.file_note("people", "Nina", "Moved house", when="2026-12-30")
    text = box.tick(EVENING)[0]
    assert text.startswith("🌙 Anything to add about today? I have what you said about Bike and Nina.\n")
    assert "Hours today, and on what?" in text
    monkeypatch.setattr(brief, "_wrote_since", lambda since: False)
    assert box.tick(DAY.replace(hour=22)) == [evening.HOURS_ONLY]


def test_the_chat_knows_every_wording_as_the_check_in(box):
    posted.record("🌙 Anything to add about today? I have two receipts.", datetime.now())
    assert "(the evening check-in: keep what they answer word for word)" in posted.news("one", root=box.root)


# before a trip

FLIGHT = {"kind": "flight", "flight": "XX10", "from": "Amsterdam", "to": "Malta", "departs": "2026-12-31T07:10",
          "arrives": "2026-12-31T10:20", "from_tz": "Europe/Amsterdam", "to_tz": "Europe/Malta", "booking_ref": "", "checkin_opens": ""}
ROME = (("Rome", "Europe/Rome", "2027-01-15T08:00", "2027-01-15T10:20"),
        ("Amsterdam", "Europe/Amsterdam", "2027-01-19T18:00", "2027-01-19T20:30"))
SOON = datetime(2027, 1, 12, 10)


def test_one_message_before_a_trip_replaces_the_others(box, monkeypatch):
    monkeypatch.setattr(offers, "available", lambda: True)
    box.trip(*ROME)
    money.set_fixed(box.store, "Rent", 700, day="16", now=SOON)
    doc = box.root / "docs" / "id" / "id-card.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("---\ntitle: ID card\nexpires: 2027-02-02\n---\n")
    before = SOON - timedelta(days=5)
    email(box.store, [{**parcel("shipped", eta="2027-01-16", item="kettle"), "to": "Zaandam, Netherlands"}], at=before,
          sender="Example Shop")
    errands.check(box.store, before, box.send)
    assert box.sent == [] and box.around(SOON - timedelta(minutes=1)) == []
    text = ("🧳 Rome, Fri 15 to Tue 19 Jan. While you're away:\n- ID card expires Tue 2 Feb, two weeks after you're back\n"
            "- Rent (EUR 700.00) leaves your account Sat 16 Jan, so have it there by Fri 15 Jan\n- The kettle from Example Shop, due Sat 16 Jan\n"
            "Want me to ask for a later day or a pick-up point? (yes / no)")
    assert box.around(SOON) == [text]
    assert box.around(SOON + timedelta(minutes=1)) == []
    # nothing of it by itself later on
    errands.check(box.store, SOON + timedelta(minutes=5), box.send)
    assert box.sent == [] and money.ahead(box.store, SOON) == (None, None)
    assert "ID card" not in brief.morning(box.store, box.sched, SOON + timedelta(days=1))
    assert suggestions.pending(box.store, SOON)[0]["data"]["start_url"] == "https://www.dhl.com/"


def test_a_trip_with_nothing_in_it_and_one_over_the_new_year(box):
    box.trip(("Rome", "Europe/Rome", "2026-12-31T08:00", "2026-12-31T10:20"),
             ("Paris", "Europe/Paris", "2027-01-02T08:00", "2027-01-02T10:00"),
             ("Amsterdam", "Europe/Amsterdam", "2027-01-04T18:00", "2027-01-04T19:30"))
    assert box.around(DAY.replace(hour=11)) == ["🧳 Rome and Paris, Thu 31 Dec to Mon 4 Jan. Nothing falls due while you're away."]


def test_a_trip_known_late_is_told_once_and_not_at_night_unless_it_must_be(box):
    night = datetime(2027, 1, 13, 23)
    box.trip(*ROME)
    assert box.around(night) == []
    assert len(box.around(datetime(2027, 1, 14, 10))) == 1
    box.trip(("Rome", "Europe/Rome", "2027-01-16T08:00", "2027-01-16T10:20"), ROME[1])
    assert box.around(datetime(2027, 1, 14, 11)) == []  # a day later: the same trip
    box.trip(("Tokyo", "Asia/Tokyo", "2027-02-10T06:00", "2027-02-10T20:00"))
    assert box.around(datetime(2027, 2, 9, 23)) == ["🧳 Tokyo, from Wed 10 Feb. Nothing falls due in the first three weeks."]
    assert box.around(datetime(2027, 2, 9, 23, 1)) == []
    assert box.around(datetime(2027, 2, 10, 6)) == []


def test_a_day_out_and_a_trip_underway_get_no_message(box):
    box.trip(("Rome", "Europe/Rome", "2027-01-15T06:00", "2027-01-15T07:00"),
             ("Amsterdam", "Europe/Amsterdam", "2027-01-15T20:30", "2027-01-15T22:00"))
    assert box.around(SOON) == [] and box.around(datetime(2027, 1, 15, 22, 5)) == []
    box.trip(*ROME)
    assert box.around(datetime(2027, 1, 15, 12)) == []


def test_a_message_that_couldnt_go_out_or_a_broken_file_isnt_nothing(box):
    box.trip(*ROME)
    there_and_back.tick(box.store, SOON, lambda t: False)
    (box.root / "money.json").write_text("{broken")
    assert box.around(SOON) == []
    (box.root / "money.json").unlink()
    assert box.around(SOON)


def test_payments_the_months_message_told_of_arent_told_again(box):
    box.trip(*ROME)
    money.set_fixed(box.store, "Rent", 700, day="16", now=SOON)
    money.told(box.store, (date(2027, 1, 10), date(2027, 2, 9)), SOON)
    assert box.around(SOON) == ["🧳 Rome, Fri 15 to Tue 19 Jan. Nothing falls due while you're away."]


# home again

def test_coming_home_says_what_waits_and_what_the_trip_cost(box):
    box.trip(*ROME)
    travel.set_location(box.store, "Rome", now=datetime(2027, 1, 15, 11))  # on home's clock: only the name is kept
    for n, item in ((1, "kettle"), (2, "lamp")):
        email(box.store, [{**parcel("delivered", tracking=f"JD{n}", item=item), "to": "Zaandam, Netherlands"}],
              at=datetime(2027, 1, 16, 9 + n), sender="Example Shop")
        errands.check(box.store, datetime(2027, 1, 16, 12), box.send)
    for shop, total in (("Trattoria", 40), ("Museum", 12.5), ("Museum", -2.5)):
        box.store.file_receipt("", shop, "2027-01-17", total)
    box.sched.remind("2027-01-20T10:00", "Hand in the headphones (by Mon 1 Feb)", until_done=True, now=SOON)
    assert box.around(datetime(2027, 1, 19, 20, 29)) == []
    # by then a parcel is long off the list of news, but it is still waiting at home
    errands.check(box.store, datetime(2027, 1, 19, 20, 30), box.send)
    assert box.around(datetime(2027, 1, 19, 20, 30)) == [
        "🏠 Welcome home. Waiting for you: 2 parcels (kettle, lamp). Still to do: Hand in the headphones by Mon 1 Feb. "
        "The trip came to EUR 50.00 by your receipts."]
    assert travel.read(box.root)["place"] == "home"
    assert box.around(datetime(2027, 1, 19, 20, 31)) == []
    errands.check(box.store, datetime(2027, 1, 20, 9), box.send)
    assert errands._parcels_state(box.root)["parcels"] == []


def test_a_flight_home_from_a_place_on_the_same_clock(box):
    travel.set_location(box.store, "Malta", now=datetime(2026, 12, 16, 15))  # open-ended, known only from their words
    back = {**FLIGHT, "flight": "XX11", "from": "Malta", "to": "Amsterdam", "departs": "2027-01-12T07:45",
            "arrives": "2027-01-12T11:05", "from_tz": "Europe/Malta", "to_tz": "Europe/Amsterdam"}
    email(box.store, [back], at=datetime(2026, 12, 20))
    box.sent = []
    travel.tick(box.store, datetime(2027, 1, 12, 11, 5), box.send)
    box.sent.clear()
    assert box.around(datetime(2027, 1, 12, 11, 5)) == ["🏠 Welcome home. Nothing waiting."]
    assert travel.read(box.root)["place"] == "home"
    # "still away": they are, until they say otherwise, and it isn't asked again
    travel.set_location(box.store, "Malta", now=datetime(2027, 1, 12, 11, 30))
    for hour in (11, 18, 22):
        travel.tick(box.store, datetime(2027, 1, 12, hour, 35), box.send)
        assert box.around(datetime(2027, 1, 12, hour, 35)) == []
    assert travel.read(box.root)["place"] == "Malta"


def test_staying_longer_than_the_calendar_says(box):
    box.trip(*ROME)
    travel.set_location(box.store, "Rome", until="2027-01-25", now=datetime(2027, 1, 18, 11))
    assert box.around(datetime(2027, 1, 19, 20, 30)) == []
    travel.tick(box.store, datetime(2027, 1, 25, 0, 0), box.send)
    assert box.around(datetime(2027, 1, 25, 9)) == []
    assert box.around(datetime(2027, 1, 25, 18)) == ["🏠 Home again? Nothing waiting. Tell me if you're still away."]


def test_im_home_in_the_chat_is_answered_with_it_once(box):
    travel.set_location(box.store, "Malta", now=datetime(2026, 12, 17, 15))
    now = datetime(2027, 1, 7, 12)
    left = there_and_back.left_on(box.store, now)
    travel.set_location(box.store, "home", now=now)
    assert there_and_back.said_home(box.store, left, now) == "🏠 Welcome home. Nothing waiting."
    assert there_and_back.said_home(box.store, left, now + timedelta(hours=1)) == ""
    assert box.around(now + timedelta(hours=2)) == []


def test_the_chats_tool_hands_over_the_welcome(box):
    import asyncio

    from black_box import mcp_server

    travel.set_location(box.store, "Malta", now=datetime.now() - timedelta(days=9))
    tool = mcp_server.build(box.root)
    first, again = (asyncio.run(tool.call_tool("set_location", {"place_or_timezone": "home"})) for _ in range(2))
    assert "Welcome home. Nothing waiting." in str(first) and "Welcome home" not in str(again)


def test_one_receipt_is_no_trip_cost_and_what_still_waits_isnt_nothing(box):
    left, now = datetime(2027, 1, 15), datetime(2027, 1, 19, 20)
    box.store.file_receipt("", "Trattoria", "2027-01-17", 40)
    assert there_and_back.welcome(box.store, left, now) == "🏠 Welcome home. Nothing waiting."
    email(box.store, [{"kind": "reply_needed", "by": "", "what": "?"}], at=now - timedelta(days=2), thread="123")
    assert there_and_back.welcome(box.store, left, now) == "🏠 Welcome home."  # the brief says who waits
    (box.root / "parcels.json").write_text("{broken")
    assert there_and_back.welcome(box.store, left, now) == "🏠 Welcome home."


def test_a_state_file_from_elsewhere_or_broken_starts_afresh(box):
    for text in ("[]", "{broken", '{"before": [1], "home": {"at": "?"}}'):
        there_and_back.config_dir().mkdir(parents=True, exist_ok=True)
        (there_and_back.config_dir() / there_and_back.STATE).write_text(text)
        assert box.around(SOON) == []


# nothing on, and nothing open

CLEAR = "Good morning. Nothing on today, and nothing open: no bills, nothing waiting, nothing to do."


@pytest.fixture
def quiet(box, monkeypatch):
    """Everything read just now, and all of it empty."""
    account = mail.Account("owner@example.com", "not a password")
    monkeypatch.setattr(mail, "load_accounts", lambda path=None: [account])
    monkeypatch.setattr(mail, "poll_due", lambda *a, **k: False)
    mail.state_path().parent.mkdir(parents=True, exist_ok=True)
    mail.state_path().write_text(json.dumps({"accounts": {"owner@example.com": {
        "ok": True, "checked": (MORNING - timedelta(minutes=4)).isoformat()}}}))
    return box


def test_a_day_with_nothing_open_says_so(quiet):
    assert quiet.tick(MORNING) == [CLEAR]


@pytest.mark.parametrize("what", ["bill", "wait", "todo", "list", "parcel", "mail", "stale", "refused", "calendar", "broken",
                                  "question", "due", "unsorted"])
def test_anything_open_or_unread_and_it_isnt_said(quiet, monkeypatch, what):
    root, store = quiet.root, quiet.store
    if what == "bill":
        (root / "bills.json").write_text(json.dumps({"seen": {}, "bills": [
            {"id": "b1", "company": "Nordtel", "what": "", "amount": 45, "currency": "EUR", "refs": [], "due": "", "retry": "", "via": "",
             "failed": False, "last_warning": False, "state": "open", "told": ["x"], "tell": {}, "known": True, "by": "",
             "first": "2026-12-01", "last": "2026-12-29T10:00", "reminders": 1}]}))
        said = bills.brief_items(store, DAY.date(), {})
        mentions.note(store, {i["key"]: i["said"] for i in said}, None, MORNING)
        assert bills.brief_items(store, DAY.date(), mentions.read(store)["said"]) == []  # told already, and still not paid
    elif what == "wait":
        loose_ends.add(store, "Sam Borg", what="your enquiry", days=5, now=MORNING - timedelta(days=1))
    elif what == "todo":
        quiet.sched.remind("2027-03-01T10:00", "Renew the parking permit", until_done=True, now=MORNING)
    elif what == "list":
        lists.change(store, "to do", add=["fix the bike"])
    elif what == "parcel":
        email(store, [parcel("shipped")], at=MORNING - timedelta(days=2))
        errands.check(store, MORNING - timedelta(days=1), lambda t: True)
    elif what == "mail":  # told days ago, and still not answered
        email(store, [{"kind": "reply_needed", "by": "", "what": "?"}], at=MORNING - timedelta(days=6), thread="123",
              category="personal", importance="normal")
        monkeypatch.setattr(mail, "waiting", lambda *a, **k: ("", []))
    elif what == "unsorted":
        email(store, [], at=MORNING - timedelta(hours=20), unsorted=True)
    elif what in ("stale", "refused"):
        state = {"ok": what == "stale", "checked": (MORNING - timedelta(hours=9)).isoformat()}
        mail.state_path().write_text(json.dumps({"accounts": {"owner@example.com": state}}))
    elif what == "calendar":
        quiet.readable = False
    elif what == "broken":
        (root / "loose-ends.json").write_text("{broken")
    elif what == "question":
        suggestions.add(store, offers.ACTION, "Want me to?", {}, "k", MORNING)
    elif what == "due":
        (root / "docs" / "bills").mkdir(parents=True)
        (root / "docs" / "bills" / "gas.md").write_text("---\ntitle: Gas bill\ndue: 2027-01-20\n---\n")
        mentions.note(store, {c.key: {"stage": 30} for c in brief.coming(store, DAY.date())}, None, MORNING)
    [text] = [t for t in quiet.tick(MORNING) if t.startswith("Good morning")]
    assert "nothing open" not in text


def test_without_mail_or_a_calendar_it_is_as_it_was(box):
    assert box.tick(MORNING) == ["Good morning. Nothing on today."]
    assert not all_clear.nothing_open(box.store, box.sched, MORNING)
