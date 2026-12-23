"""Where the owner is, and what that gets in the way of: parcels, appointments and what is on at home."""

import json
from datetime import date, datetime, timedelta

import pytest

from black_box import calendar, context, errands, offers, suggestions, there_and_back, travel, trips
from black_box.store import FilingError, Store
from tests_mail import mail, parcel

NOW = datetime(2026, 9, 29, 10, 0)
OUT = {"kind": "journey", "title": "Sam flight to Malta", "calendar": "Family", "start": "2026-09-24T10:15",
       "end": "2026-09-24T13:20", "place": "Malta", "tz": "Europe/Malta"}
BACK = {**OUT, "title": "Sam flight to AMS", "start": "2026-10-15T08:05", "end": "2026-10-15T11:25",
        "place": "Amsterdam", "tz": "Europe/Amsterdam"}
RESIT = {"title": "Statistics", "calendar": "Timetable", "start": "2026-10-12T09:00", "end": "2026-10-12T12:00",
         "where": "B2.14", "type": "resit"}


@pytest.fixture
def store(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Amsterdam"))
    s = Store(tmp_path / "box")
    s.init()
    return s


@pytest.fixture
def cal(monkeypatch):
    """The calendar connector: what each sort of question is answered with, and the questions asked."""
    class Cal:
        trips, clashes, day = [OUT, BACK], [], []
        asked: list[str] = []

        def ask(self, prompt, model, timeout=0):
            self.asked.append(prompt)
            answer = self.trips if "Find the trips" in prompt else self.clashes if "away from" in prompt else self.day
            return answer if isinstance(answer, str) else json.dumps(answer)

    fake = Cal()
    fake.asked = []
    monkeypatch.setattr(calendar, "_ask_connector", fake.ask)
    return fake


def look(store, now=NOW, ok=True):
    sent = []
    trips.look(store, lambda t: (sent.append(t) or True) if ok else False, now)
    return sent


def test_a_trip_in_the_calendar_is_known_from_landing_to_the_flight_back(store, cal):
    look(store)
    assert trips.coming(store.root, NOW) == [{"place": "Malta", "from": "2026-09-24T13:20", "leaves": "2026-10-15T08:05",
                                              "home_from": "2026-10-15T11:25", "known_from": "calendar: Sam flight to Malta"}]
    assert trips.on(store.root, date(2026, 10, 1), NOW)["place"] == "Malta"
    assert trips.on(store.root, date(2026, 10, 16), NOW) is None
    assert trips.on(store.root, date(2026, 10, 15), NOW) is None  # back by the middle of that day


def test_an_exam_at_home_during_a_trip_is_told_once(store, cal):
    cal.clashes = [RESIT]
    assert look(store) == ["📅 You're in Malta until Thu 15 Oct, but your calendar has something in person elsewhere:\n"
                           "- Mon 12 Oct 09:00-12:00: Statistics, resit (B2.14)"]
    assert look(store, NOW + timedelta(days=1)) == []


def test_a_message_that_couldnt_be_sent_is_tried_again(store, cal):
    cal.clashes = [RESIT]
    look(store, ok=False)
    assert not trips.due(store.root, NOW + timedelta(hours=1)) and trips.due(store.root, NOW + timedelta(hours=3))
    assert len(look(store, NOW + timedelta(hours=3))) == 1


def test_someone_elses_calendar_and_online_things_dont_count(store, cal):
    config = trips._path().parent / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('calendar_others = ["Jane"]\n')
    cal.clashes = [{**RESIT, "calendar": "JANE"}, {**RESIT, "title": "Call", "where": "Zoom"},
                   {**RESIT, "title": "Later", "start": "2026-10-17T09:00", "end": "2026-10-17T10:00"}]
    assert look(store) == []


def test_a_calendar_that_cant_be_read_is_never_taken_for_an_empty_one(store, cal):
    look(store)
    cal.trips = "I couldn't reach the calendar."
    with pytest.raises(FilingError):
        look(store, NOW + timedelta(days=1))
    assert trips.coming(store.root, NOW)  # what was known stays


def test_an_ical_address_that_cant_be_read_is_never_taken_for_no_trips(store, cal, monkeypatch):
    look(store)
    config = trips._path().parent / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('calendar_ics = ["https://calendar.example/a.ics"]\n')
    monkeypatch.setattr(calendar, "_fetch", lambda url, wait=30: b"")
    monkeypatch.setattr("black_box.diarist.ask_claude", lambda prompt, model, timeout=0: "[]")
    with pytest.raises(FilingError):
        look(store, NOW + timedelta(days=1))
    assert trips.coming(store.root, NOW)  # what was known stays
    assert "(I couldn't check your calendar for clashes.)" in offered(store)[0]


def test_a_layover_isnt_a_trip_and_a_way_out_with_no_way_back_ends(store, cal):
    cal.trips = [{**OUT, "place": "Rome", "tz": "Europe/Rome", "end": "2026-09-24T12:00"},
                 {**OUT, "start": "2026-09-24T15:00", "end": "2026-09-24T16:30"}]
    look(store)
    [only] = trips.spans(store.root, NOW)
    assert only["place"] == "Malta" and only["to"] is None
    assert trips.at(store.root, NOW + timedelta(days=30), NOW) is None


def test_what_the_owner_said_comes_first(store, cal):
    look(store)
    travel.set_location(store, "home", now=NOW)
    assert trips.at(store.root, NOW, NOW) is None
    travel.set_location(store, "Rome", until="2026-10-05", now=NOW)
    assert trips.at(store.root, NOW + timedelta(days=1), NOW)["place"] == "Rome"


def test_flights_in_the_mail_make_a_trip_too_and_a_new_one_is_looked_at_straight_away(store, cal):
    cal.trips = []
    look(store)
    assert not trips.due(store.root, NOW + timedelta(minutes=5))
    for code, there, back, tz in (("KM100", "MLA", "2026-11-09T10:00", "Europe/Malta"),
                                  ("KM101", "AMS", "2026-11-16T10:00", "Europe/Amsterdam")):
        mail(store, [{"kind": "flight", "flight": code, "from": "", "to": there, "departs": back, "to_tz": tz,
                      "arrives": back.replace("10:00", "13:00"), "from_tz": tz, "booking_ref": "", "checkin_opens": ""}],
             at=NOW)
    assert [s["place"] for s in trips.spans(store.root, NOW)] == ["Malta"]
    assert trips.due(store.root, NOW + timedelta(minutes=5))
    assert not trips.due(store.root, NOW.replace(hour=3))  # never in the night


# stays

PARIS = {"kind": "stay", "place": "Hotel Example", "city": "Paris", "tz": "Europe/Paris", "from": "2027-01-10",
         "to": "2027-01-14", "booking_ref": "HX1"}
LISBON = {**PARIS, "place": "Example Suites", "city": "Lisbon", "tz": "Europe/Lisbon", "from": "2027-01-14",
          "to": "2027-01-20", "booking_ref": "HX2"}
WINTER = datetime(2027, 1, 6, 12, 0)


def in_calendar(stay, end):
    return {"kind": "stay", "title": f"Trip {stay['city']}", "calendar": "Me", "start": stay["from"], "end": end,
            "place": stay["city"], "tz": stay["tz"]}


def fly(code, to, tz, departs, arrives, from_tz):
    return {"kind": "flight", "flight": code, "from": "", "to": to, "departs": departs, "arrives": arrives, "to_tz": tz,
            "from_tz": from_tz, "booking_ref": "FL1", "checkin_opens": ""}


def places(store, now=WINTER):
    return [(s["place"], f"{s['from']:%d %H:%M}", f"{s['back']:%d %H:%M}") for s in trips.spans(store.root, now)]


@pytest.mark.parametrize("mailed, noted", [
    ([PARIS, LISBON], []), ([LISBON, PARIS], []), ([], [in_calendar(PARIS, "2027-01-14"), in_calendar(LISBON, "2027-01-20")]),
    ([LISBON], [in_calendar(PARIS, "2027-01-14")]), ([PARIS], [in_calendar(LISBON, "2027-01-20")]),
    ([PARIS, LISBON], [in_calendar(PARIS, "2027-01-14"), in_calendar(LISBON, "2027-01-20")])])
def test_two_stays_one_after_the_other_are_one_trip(store, cal, mailed, noted):
    cal.trips = noted  # the last day of an all-day event is a day they are there
    mail(store, mailed, at=NOW)
    look(store, WINTER)
    first, second = places(store)
    assert first == ("Paris", "10 00:00", "14 00:00") and second[:2] == ("Lisbon", "14 00:00")
    assert second[2] in ("20 00:00", "21 00:00")
    [trip] = there_and_back.journeys(store.root, WINTER)
    assert trip["places"] == ["Paris", "Lisbon"] and there_and_back._dates(trip) == "Sun 10 to Wed 20 Jan"
    assert trips.on(store.root, date(2027, 1, 17), WINTER)["place"] == "Lisbon"


def test_between_two_hotels_nobody_is_welcomed_home(store):
    mail(store, [PARIS, LISBON], at=NOW)
    sent = []
    for day, hour in ((7, 12), (14, 18), (14, 20), (20, 17), (20, 18)):
        there_and_back.tick(store, datetime(2027, 1, day, hour), lambda t: sent.append(t) or True)
    assert sent == ["🧳 Paris and Lisbon, Sun 10 to Wed 20 Jan. Nothing falls due while you're away.",
                    "🏠 Home again? Nothing waiting. Tell me if you're still away."]


def test_the_same_stay_told_twice_counts_once_and_one_that_goes_on_longer_is_kept(store, cal):
    cal.trips = [in_calendar(PARIS, "2027-01-14")]
    mail(store, [PARIS, {**PARIS, "place": "Hostel Example", "to": "2027-01-15"}], at=NOW)
    look(store, WINTER)
    assert places(store) == [("Paris", "10 00:00", "15 00:00")]
    mail(store, [{**LISBON, "from": "2027-01-12"}], at=NOW)  # two bookings that overlap: away until the end of both
    assert places(store) == [("Paris", "10 00:00", "15 00:00"), ("Lisbon", "15 00:00", "20 00:00")]


def test_a_stay_where_a_flight_goes_is_that_flights(store):
    mail(store, [fly("XX1", "Paris", "Europe/Paris", "2027-01-10T11:00", "2027-01-10T12:30", "Europe/Amsterdam"),
                 fly("XX2", "Lisbon", "Europe/Lisbon", "2027-01-14T08:00", "2027-01-14T09:40", "Europe/Paris"),
                 fly("XX3", "Amsterdam", "Europe/Amsterdam", "2027-01-20T14:00", "2027-01-20T18:00", "Europe/Lisbon"),
                 PARIS, LISBON], at=NOW)
    assert places(store) == [("Paris", "10 12:30", "14 10:40"), ("Lisbon", "14 10:40", "20 18:00")]


def test_a_stay_by_train_before_or_after_a_flight_counts_on_the_day_they_go_on(store):
    lisbon = [fly("XX2", "Lisbon", "Europe/Lisbon", "2027-01-14T08:00", "2027-01-14T09:40", "Europe/Paris"),
              fly("XX3", "Amsterdam", "Europe/Amsterdam", "2027-01-20T14:00", "2027-01-20T18:00", "Europe/Lisbon")]
    brussels = {**PARIS, "place": "Example Inn", "city": "Brussels", "tz": "Europe/Brussels", "from": "2027-01-20",
                "to": "2027-01-22"}
    mail(store, [PARIS, *lisbon, brussels], at=NOW)
    assert places(store) == [("Paris", "10 00:00", "14 10:40"), ("Lisbon", "14 10:40", "20 18:00"),
                             ("Brussels", "20 18:00", "22 00:00")]
    assert [t["places"] for t in there_and_back.journeys(store.root, WINTER)] == [["Paris", "Lisbon"], ["Brussels"]]


# whose clock

HOME_IN_ROME = ("Rome", "Europe/Rome")


@pytest.fixture
def in_rome(store, monkeypatch):
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Rome"))
    return store


@pytest.mark.parametrize("to, tz, out, leaves, lands, on_there", [
    ("Tokyo", "Asia/Tokyo", "2027-01-12T08:00", "2027-01-20T07:30", "2027-01-20T18:00", "Wed 20 Jan at 07:30"),
    ("Tokyo", "Asia/Tokyo", "2027-01-12T08:00", "2027-01-20T08:00", "2027-01-20T18:00", "Wed 20 Jan at 08:00"),  # 00:00
    ("Tokyo", "Asia/Tokyo", "2027-07-12T08:00", "2027-07-20T06:30", "2027-07-20T15:00", "Tue 20 Jul at 06:30"),  # 23:30
    ("New York", "America/New_York", "2027-03-10T15:00", "2027-03-19T20:30", "2027-03-20T10:30", "Fri 19 Mar at 20:30")])
def test_the_chat_is_told_when_they_leave_on_the_clock_where_they_are(in_rome, to, tz, out, leaves, lands, on_there):
    arrived = datetime.fromisoformat(out)
    mail(in_rome, [fly("XX1", to, tz, (arrived - timedelta(days=1)).isoformat(timespec="minutes"), out, "Europe/Rome"),
                   fly("XX2", *HOME_IN_ROME, leaves, lands, tz)], at=NOW)
    now, back = arrived + timedelta(days=3), datetime.fromisoformat(lands)
    assert context.whereabouts(in_rome.root, now) == (
        f"The owner is in {to}, not at home. They leave on {on_there} ({to} time) and are home from {trips.day_text(back)} "
        f"{back:%H:%M} (Rome time).")
    [away] = trips.coming(in_rome.root, now)
    assert (away["from"], away["leaves"], away["home_from"]) == (out, leaves, lands)
    assert away["clocks"] == f"from and leaves are {to} time, home_from is Rome time"
    assert trips.away_text(trips.at(in_rome.root, now, now), now) == f"you're in {to} until {on_there[:-9]}"
    before = arrived - timedelta(days=5)
    assert context.whereabouts(in_rome.root, before) == (
        f"The owner is at home. Next trip: {to}, there from {trips.day_text(arrived)} to {on_there[:-9]}.")


def test_a_stay_known_by_its_days_stays_on_them_far_away(in_rome, cal):
    for tz, city in (("Asia/Tokyo", "Tokyo"), ("America/New_York", "New York")):
        cal.trips = [in_calendar({**PARIS, "tz": tz, "city": city}, "2027-01-13")]
        look(in_rome, WINTER)
        [away] = trips.coming(in_rome.root, WINTER)
        assert (away["from"], away["leaves"], away["home_from"]) == (
            "2027-01-10T00:00", "2027-01-14T00:00", "2027-01-14T00:00")
        assert context.whereabouts(in_rome.root, datetime(2027, 1, 12, 9)) == (
            f"The owner is in {city}, not at home until Thu 14 Jan.")


def test_an_end_date_the_owner_gave_is_that_day_where_they_are(in_rome):
    travel.set_location(in_rome, "Tokyo", until="2027-01-14", now=WINTER)
    assert context.whereabouts(in_rome.root, WINTER) == "The owner is in Tokyo, not at home until Thu 14 Jan."
    [away] = trips.coming(in_rome.root, WINTER)
    assert (away["from"], away["leaves"], away["home_from"]) == (
        "2027-01-06T20:00", "2027-01-14T00:00", "2027-01-14T00:00")


def test_a_place_the_owner_gave_counts_from_that_moment(in_rome):
    travel.set_location(in_rome, "New York", now=WINTER)
    span = trips.at(in_rome.root, WINTER, WINTER)
    assert span["place"] == "New York" and span["from"] == WINTER
    assert trips.at(in_rome.root, WINTER - timedelta(minutes=1), WINTER) is None


# parcels

def parcels(store, now=NOW):
    sent = []
    errands.check(store, now, lambda t: sent.append(t) or True)
    return sent


def test_a_parcel_due_at_home_while_away_is_told_once_with_an_offer(store, cal, monkeypatch):
    monkeypatch.setattr(offers, "available", lambda: True)
    look(store)
    mail(store, [{**parcel("shipped", eta="2026-10-01"), "to": "Zaandam, Netherlands"}], at=NOW, sender="Amazon")
    assert parcels(store) == ["📦 Headphones from Amazon arrives on Thu 1 Oct in Amsterdam, but you're in Malta until "
                              "Thu 15 Oct. Want me to ask for a later day or a pick-up point? (yes / no)"]
    assert parcels(store, NOW + timedelta(minutes=1)) == []
    [offer] = suggestions.pending(store, NOW)
    assert offer["data"]["start_url"] == "https://www.dhl.com/" and "away until Thursday 15 October" in \
        offer["data"]["request"]
    mail(store, [parcel("delivered")], at=NOW + timedelta(hours=1))
    parcels(store, NOW + timedelta(hours=1))
    assert "delivered" in offers._over(store, offer["data"]["about"])


def test_a_parcel_with_no_address_says_if_and_offers_nothing(store, cal, monkeypatch):
    monkeypatch.setattr(offers, "available", lambda: True)
    look(store)
    mail(store, [parcel("shipped", eta="2026-10-01")], at=NOW, sender="Amazon")
    assert parcels(store) == ["📦 Headphones from Amazon arrives on Thu 1 Oct. If it's going to Amsterdam: you're in "
                              "Malta until Thu 15 Oct."]


@pytest.mark.parametrize("to, eta, extra", [("Rabat, Malta", "2026-10-01", {}), ("Rome, Italy", "2026-10-01", {}),
                                            ("Zaandam, Netherlands", "2026-10-17", {}),
                                            ("Zaandam, Netherlands", "2026-10-01", {"backfill": True})])
def test_a_parcel_that_isnt_in_the_way_is_left_alone(store, cal, to, eta, extra):
    look(store)
    mail(store, [{**parcel("shipped", eta=eta), "to": to}], at=NOW, **extra)
    assert parcels(store) == []


# appointments

def offered(store, title="Dentist", start="2026-10-12T10:30", where="Museumplein, Amsterdam"):
    record = mail(store, [{"kind": "event", "title": title, "start": start, "end": "", "where": where}], at=NOW)
    return [i["text"] for i in suggestions.from_mail(store, [record], NOW)]


def test_an_appointment_says_what_it_overlaps_and_that_you_are_away(store, cal):
    look(store)
    cal.day = [RESIT, {**RESIT, "title": "Earlier", "start": "2026-10-12T07:00", "end": "2026-10-12T08:00"}]
    assert offered(store) == ["📅 Dentist confirmed for Mon 12 Oct 10:30 at Museumplein, Amsterdam. ⚠️ You're in Malta "
                              "until Thu 15 Oct. ⚠️ It overlaps Statistics (09:00-12:00). Add it to your calendar? "
                              "(yes / no)"]
    asked = len(cal.asked)
    assert offered(store) == [] and len(cal.asked) == asked  # suggested before: the calendar isn't asked again


def test_an_appointment_with_nothing_in_the_way_reads_as_before(store, cal):
    look(store)
    cal.day = [{**RESIT, "title": "Lunch, Luke", "start": "2026-10-05T12:00", "end": "2026-10-05T12:00"}]
    assert offered(store, "Lunch with Luke", "2026-10-05T12:00", "Sliema, Malta") == [
        "📅 Lunch with Luke confirmed for Mon 5 Oct 12:00 at Sliema, Malta. Add it to your calendar? (yes / no)"]


def test_a_calendar_that_couldnt_be_checked_is_said(store, cal):
    cal.day = "no"
    assert "(I couldn't check your calendar for clashes.)" in offered(store)[0]


def test_the_brief_says_when_the_calendar_couldnt_be_read(store, cal, monkeypatch):
    from black_box import brief
    from black_box.schedule import Schedule

    monkeypatch.setattr(calendar, "_listing", lambda start, end, model, page=30: None)
    text = brief.morning(store, Schedule(store), NOW)
    assert "I couldn't read your calendar this morning" in text and "Nothing on today that I know of." in text
    monkeypatch.setattr(calendar, "_listing", lambda start, end, model, page=30: ([], []))
    assert "couldn't read" not in brief.morning(store, Schedule(store), NOW)
