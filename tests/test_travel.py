"""Travel mode: the owner's clock moves with them. The jobs that talk to them, and the reminders they set, follow
where they are; the computer's own jobs stay on its clock. Trips come from the facts on mail records."""

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from black_box import brief, cli, jobs, there_and_back, travel
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

MALTA = ZoneInfo("Europe/Malta")


@pytest.fixture(autouse=True)
def computer_in_malta(monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: MALTA)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    return s


@pytest.fixture
def sched(store, tmp_path):
    return Schedule(store, ran_path=tmp_path / "tick.json")


def only(sched, now, names=("brief",)):
    return [n for n, _ in sched.jobs_due(now) if n in names]


# places

@pytest.mark.parametrize("text, place, zone", [
    ("Tokyo", "Tokyo", "Asia/Tokyo"),
    ("I'm in Rome", "Rome", "Europe/Rome"),
    ("new york", "New York", "America/New_York"),
    ("Barcelona, Spain", "Barcelona", "Europe/Madrid"),
    ("japan", "Japan", "Asia/Tokyo"),
    ("america/chicago", "Chicago", "America/Chicago"),
    ("home", "home", ""),
    ("back home", "home", ""),
])
def test_places_resolve_to_time_zones(text, place, zone):
    assert travel.resolve(text) == (place, zone)


def test_an_unknown_place_says_what_to_give_instead():
    with pytest.raises(FilingError, match="Europe/Rome"):
        travel.resolve("Atlantis")


def test_set_location_keeps_a_history_and_is_committed(store):
    now = datetime(2026, 12, 20, 12, 0)
    out = travel.set_location(store, "Tokyo", now=now)
    assert out["place"] == "Tokyo" and out["timezone"] == "Asia/Tokyo" and out["local_time"] == "Sun 20 Dec 20:00"
    travel.set_location(store, "Kyoto", now=datetime(2026, 12, 23, 12, 0))
    here = travel.describe(store.root, datetime(2026, 12, 23, 13, 0))
    assert here["place"] == "Kyoto" and [h["place"] for h in here["history"]] == ["Tokyo"]
    assert "Location: Kyoto" in store._git("log", "--format=%s").stdout
    assert travel.where_on(store.root, date(2026, 12, 21)) == ["Tokyo"]
    assert travel.where_on(store.root, date(2026, 12, 19)) == []


def test_a_place_on_the_home_clock_changes_no_times(store, sched):
    travel.set_location(store, "Rome", now=datetime(2026, 12, 20, 12, 0))
    assert travel.read(store.root)["place"] == "Rome" and not travel.away(store.root)
    assert only(sched, datetime(2026, 12, 21, 9, 0)) == ["brief"]


def test_until_brings_the_owner_home_and_says_so(store):
    travel.set_location(store, "Tokyo", until="2027-01-04", now=datetime(2026, 12, 20, 12, 0))
    assert travel.away(store.root, datetime(2027, 1, 3, 15, 59))  # 23:59 in Tokyo
    assert not travel.away(store.root, datetime(2027, 1, 3, 16, 0))  # midnight in Tokyo
    sent = []
    assert travel.tick(store, datetime(2027, 1, 3, 16, 0), lambda t: sent.append(t) or True) == ["home again"]
    assert travel.read(store.root)["place"] == "home" and sent == []  # the clock moves without a word
    assert there_and_back.tick(store, datetime(2027, 1, 4, 18, 0), lambda t: sent.append(t) or True) == ["welcome home"]
    assert sent == ["🏠 Home again? Nothing waiting. Tell me if you're still away."]
    assert travel.tick(store, datetime(2027, 1, 3, 16, 1), lambda t: sent.append(t) or True) == []


def test_until_must_be_in_the_future(store):
    with pytest.raises(FilingError, match="has passed"):
        travel.set_location(store, "Tokyo", until="2026-12-19", now=datetime(2026, 12, 20, 12, 0))


# jobs follow the owner

def test_the_brief_comes_at_nine_where_the_owner_is_and_the_diary_stays_on_the_computers_clock(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    names = ("brief", "diary")
    sched.mark_ran("diary", datetime(2026, 12, 20, 23, 45))
    assert only(sched, datetime(2026, 12, 21, 0, 59), names) == []
    assert only(sched, datetime(2026, 12, 21, 1, 0), names) == ["brief"]  # 09:00 in Tokyo
    sched.mark_ran("brief", datetime(2026, 12, 21, 1, 0))
    assert only(sched, datetime(2026, 12, 21, 9, 0), names) == []  # 09:00 in Malta: nothing
    assert only(sched, datetime(2026, 12, 21, 23, 45), names) == ["diary"]


def test_flying_west_the_same_day_is_not_briefed_twice(store, sched):
    sched.mark_ran("brief", datetime(2026, 12, 21, 9, 0))  # Monday's brief, in Malta
    travel.set_location(store, "New York", now=datetime(2026, 12, 21, 13, 0))
    assert only(sched, datetime(2026, 12, 21, 15, 0)) == []  # 09:00 Monday in New York: already had Monday's
    assert only(sched, datetime(2026, 12, 22, 15, 0)) == ["brief"]  # Tuesday 09:00 in New York


def test_flying_home_east_the_same_day_is_not_briefed_twice(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    sched.mark_ran("brief", datetime(2026, 12, 21, 1, 0))  # Monday 09:00 in Tokyo
    travel.set_location(store, "home", now=datetime(2026, 12, 21, 7, 0))
    assert only(sched, datetime(2026, 12, 21, 9, 0)) == []
    assert only(sched, datetime(2026, 12, 22, 9, 0)) == ["brief"]


def test_a_late_brief_away_is_judged_in_real_hours(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    assert only(sched, datetime(2026, 12, 21, 3, 59)) == ["brief"]  # 2:59 late
    assert only(sched, datetime(2026, 12, 21, 4, 1)) == []  # over 3 hours: waits for tomorrow


def test_summer_time_where_the_owner_is_moves_the_job_on_the_computers_clock(store, sched):
    travel.set_location(store, "New York", now=datetime(2027, 3, 1, 12, 0))
    # the US goes to summer time on 14 March, Malta on 28 March
    assert only(sched, datetime(2027, 3, 13, 15, 0)) == ["brief"]  # 09:00 EST is 15:00 in Malta
    sched.mark_ran("brief", datetime(2027, 3, 13, 15, 0))
    assert only(sched, datetime(2027, 3, 15, 13, 59)) == []
    assert only(sched, datetime(2027, 3, 15, 14, 0)) == ["brief"]  # 09:00 EDT is 14:00 in Malta


def test_summer_time_on_the_computer_moves_it_too(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2027, 3, 1, 12, 0))
    assert only(sched, datetime(2027, 3, 28, 1, 0)) == ["brief"]  # still winter in Malta at 1:00 on the 28th
    sched.mark_ran("brief", datetime(2027, 3, 28, 1, 0))
    assert only(sched, datetime(2027, 3, 29, 1, 30)) == []
    assert only(sched, datetime(2027, 3, 29, 2, 0)) == ["brief"]


def test_a_time_the_clocks_skip_runs_an_hour_on(store, sched):
    travel.set_location(store, "New York", now=datetime(2027, 3, 1, 12, 0))
    sched.set_job("brief", at="02:30")
    assert only(sched, datetime(2027, 3, 14, 8, 29)) == []
    assert only(sched, datetime(2027, 3, 14, 8, 30)) == ["brief"]  # 02:30 doesn't exist: 03:30 EDT, 08:30 here


def test_a_time_that_happens_twice_runs_once(store, sched):
    travel.set_location(store, "New York", now=datetime(2026, 10, 20, 12, 0))
    sched.set_job("brief", at="01:30")
    # 1 November 2026: 01:30 EDT (06:30 Malta, CET by then), then 01:30 EST an hour later
    due = dict(sched.jobs_due(datetime(2026, 11, 1, 6, 30)))
    assert "brief" in due
    sched.mark_ran("brief", due["brief"])
    assert only(sched, datetime(2026, 11, 1, 7, 30)) == []


def test_skipping_uses_the_owners_day(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    # 20:00 in Malta on the 21st is already the 22nd in Tokyo
    sched.skip("checkin", date(2026, 12, 22), now=datetime(2026, 12, 21, 20, 0))
    with pytest.raises(FilingError, match="has passed"):
        sched.skip("checkin", date(2026, 12, 21), now=datetime(2026, 12, 21, 20, 0))


def test_status_shows_times_on_each_jobs_own_clock(store, sched, capsys, monkeypatch):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    sched.mark_ran("diary", datetime(2026, 12, 19, 23, 45))
    status = sched.status(datetime(2026, 12, 20, 12, 0))
    assert status["brief"]["tz"] == "Asia/Tokyo" and status["brief"]["clock"] == "owner"
    assert status["brief"]["next"] == "2026-12-21T09:00"  # Tokyo time
    assert status["diary"]["tz"] == "Europe/Malta" and status["diary"]["next"] == "2026-12-20T23:45"
    assert status["house"]["next"] == "2026-12-20T18:00" and status["house"]["due_now"]  # 18:00 Sunday in Tokyo
    monkeypatch.setattr(Schedule, "status", lambda self, now=None: status)
    assert cli.main(["--data", str(store.root), "schedule"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("You are on Tokyo time (Asia/Tokyo)") and "Europe/Malta" in out


def test_at_home_the_schedule_says_nothing_about_zones(store, sched, capsys):
    assert cli.main(["--data", str(store.root), "schedule"]) == 0
    assert "time (" not in capsys.readouterr().out


# reminders

def test_a_reminder_set_away_is_that_places_time_and_stays_that_moment(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    item = sched.remind("2026-12-22T10:00", "Call the bank", now=datetime(2026, 12, 21, 12, 0))
    assert item["tz"] == "Asia/Tokyo" and item["when"] == "2026-12-22T10:00"
    travel.set_location(store, "home", now=datetime(2026, 12, 21, 13, 0))  # a one-off doesn't move
    sent = []
    sched.tick(lambda t: sent.append(t) or True, {}, now=datetime(2026, 12, 22, 1, 59))
    assert sent == []
    sched.tick(lambda t: sent.append(t) or True, {}, now=datetime(2026, 12, 22, 2, 0))
    assert sent == ["⏰ Call the bank"]


def test_a_time_that_has_passed_where_the_owner_is_is_refused(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    with pytest.raises(FilingError, match="has passed"):
        sched.remind("2026-12-20T19:00", "x", now=datetime(2026, 12, 20, 12, 0))  # 20:00 in Tokyo


def test_old_reminders_without_a_zone_stay_on_the_computers_clock(store, sched):
    (store.root / "reminders.json").write_text(json.dumps(
        [{"id": "old", "when": "2026-12-22T10:00", "text": "Old one", "repeat": "", "day": 22, "done": False}]))
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    assert [r["id"] for r in sched.due(datetime(2026, 12, 22, 9, 59))] == []
    assert [r["id"] for r in sched.due(datetime(2026, 12, 22, 10, 0))] == ["old"]
    assert sched.local_when(sched.reminders()[0], datetime(2026, 12, 21)) == datetime(2026, 12, 22, 18, 0)


def test_repeating_reminders_keep_their_clock_time_where_the_owner_goes(store, sched):
    sched.remind("2026-12-21T08:00", "Pills", repeat="daily", now=datetime(2026, 12, 20, 12, 0))
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 13, 0))
    item = sched.reminders()[0]
    assert item["tz"] == "Asia/Tokyo" and item["when"] == "2026-12-21T08:00"
    sent = []
    sched.tick(lambda t: sent.append(t) or True, {}, now=datetime(2026, 12, 21, 0, 0))  # 08:00 in Tokyo
    assert sent == ["⏰ Pills"]
    assert sched.reminders()[0]["when"] == "2026-12-22T08:00"


def test_a_repeating_reminder_whose_time_passed_there_goes_out_once_then_follows(store, sched):
    sched.remind("2026-12-21T08:00", "Pills", repeat="daily", now=datetime(2026, 12, 20, 12, 0))
    # landing in Tokyo at 07:30 Malta time: 08:00 in Tokyo was hours ago, 08:00 in Malta is still to come
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 21, 7, 30))
    assert sched.reminders()[0]["tz"] == "Europe/Malta"
    sent = []
    sched.tick(lambda t: sent.append(t) or True, {}, now=datetime(2026, 12, 21, 8, 0))
    assert sent == ["⏰ Pills"]
    item = sched.reminders()[0]
    assert (item["when"], item["tz"]) == ("2026-12-22T08:00", "Asia/Tokyo")


def test_the_brief_lists_todays_reminders_at_the_owners_time(store, sched):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    sched.remind("2026-12-21T15:00", "Sushi class", now=datetime(2026, 12, 20, 12, 0))
    text = brief.morning(store, sched, datetime(2026, 12, 21, 1, 0))
    assert text == "Good morning (Tokyo time). Sushi class 15:00."


def test_reminders_json_with_a_bad_zone_is_refused(sched):
    (sched.root / "reminders.json").write_text(json.dumps(
        [{"id": "a", "when": "2026-12-22T10:00", "text": "x", "tz": "Mars/Olympus"}]))
    with pytest.raises(FilingError):
        sched.reminders(strict=True)


# trips from the mail

def mail_with(store, day, facts, time="10:00:00"):
    path = store.root / "mail" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        fh.write(json.dumps({"id": f"m{len(facts)}{time}", "time": f"{day.isoformat()}T{time}", "facts": facts})
                 + "\n")


OUT = {"kind": "flight", "flight": "FR 1234", "from": "Malta", "to": "Rome", "departs": "2026-12-24T07:15",
       "arrives": "2026-12-24T08:40", "from_tz": "Europe/Malta", "to_tz": "Europe/Rome", "booking_ref": "ABC123"}
TOKYO = {"kind": "flight", "flight": "TK1", "from": "Rome", "to": "Tokyo", "departs": "2026-12-26T12:00",
         "arrives": "2026-12-27T08:00", "from_tz": "Europe/Rome", "to_tz": "Asia/Tokyo", "booking_ref": "XYZ9"}
STAY = {"kind": "stay", "place": "Hotel Sakura", "city": "Tokyo", "tz": "Asia/Tokyo", "from": "2026-12-27",
        "to": "2027-01-03", "booking_ref": "HS42"}


def test_bookings_read_the_facts_and_the_newest_mail_wins(store):
    mail_with(store, date(2026, 12, 1), [OUT])
    mail_with(store, date(2026, 12, 2), [{**OUT, "booking_ref": "NEW1"}, STAY])
    mail_with(store, date(2026, 12, 3), ["junk", {"kind": "flight"}, {"kind": "stay", "from": "soon"}])
    flights, stays = travel.bookings(store.root, datetime(2026, 12, 20))
    assert [(f["flight"], f["booking_ref"]) for f in flights] == [("FR1234", "NEW1")]
    assert [s["place"] for s in stays] == ["Hotel Sakura"]


def moved(booking, day, **more):
    """The same booking on another day of December."""
    return {**booking, **{k: f"2026-12-{day}{booking[k][10:]}" for k in ("departs", "arrives") if k in booking}, **more}


def days(store, now=datetime(2026, 12, 20)):
    return [f["departs"][8:10] for f in travel.bookings(store.root, now)[0]]


def test_a_flight_moved_to_another_day_is_only_on_the_new_one(store):
    london = {**OUT, "to": "London", "to_tz": "Europe/London"}
    mail_with(store, date(2026, 12, 1), [london])
    mail_with(store, date(2026, 12, 10), [moved(london, 28, booking_ref="abc 123", to="London (LHR)")])
    sent = []
    for day in (23, 24, 25):
        for hour in (7, 8, 12, 18):
            assert travel.tick(store, datetime(2026, 12, day, hour, 30), lambda t: sent.append(t) or True) == []
    assert sent == [] and not travel.away(store.root, datetime(2026, 12, 25))
    assert travel.tick(store, datetime(2026, 12, 27, 7, 30), lambda t: sent.append(t) or True) == ["check-in FR1234"]
    assert travel.tick(store, datetime(2026, 12, 28, 12, 0), lambda t: sent.append(t) or True) == ["landed FR1234"]


@pytest.mark.parametrize("later", [
    {"booking_ref": "OTHER1"}, {"booking_ref": ""}, {"flight": "FR 99"}, {"from": "Rome", "to": "Paris",
                                                                         "from_tz": "Europe/Rome", "to_tz": "Europe/Paris"},
    {"from": "MLA", "to": "BRI"}])
def test_another_flight_on_another_day_leaves_the_first(store, later):
    mail_with(store, date(2026, 12, 1), [{**OUT, "from": "MLA", "to": "FCO"}])
    mail_with(store, date(2026, 12, 10), [moved(OUT, 28, **later)])
    assert days(store) == ["24", "28"]


def test_the_same_flight_twice_on_one_booking_stays_twice(store):
    mail_with(store, date(2026, 12, 1), [OUT, moved(OUT, 28)])
    mail_with(store, date(2026, 12, 2), [OUT])  # about the first of the two only
    assert days(store) == ["24", "28"]
    mail_with(store, date(2026, 12, 3), [OUT, moved(OUT, 29)])
    assert days(store) == ["24", "29"]
    mail_with(store, date(2026, 12, 4), [moved(OUT, 30)])  # which of the two moved isn't said
    assert days(store) == ["24", "29", "30"]


def test_a_flight_that_was_flown_isnt_moved_by_a_later_one(store):
    mail_with(store, date(2026, 12, 1), [moved(OUT, 10)])
    mail_with(store, date(2026, 12, 15), [moved(OUT, 28)])
    assert days(store) == ["10", "28"]
    mail_with(store, date(2026, 12, 28), [moved(OUT, 29)], time="11:00:00")  # missed this morning
    assert days(store, datetime(2026, 12, 28, 12)) == ["10", "29"]


def test_a_stay_moved_to_other_days_is_only_on_the_new_ones(store):
    mail_with(store, date(2026, 12, 1), [STAY])
    mail_with(store, date(2026, 12, 5), [{**STAY, "from": "2026-12-29", "to": "2027-01-05"}])
    mail_with(store, date(2026, 12, 6), [{**STAY, "place": "Hostel Sakura", "from": "2027-01-05", "to": "2027-01-06"}])
    _, stays = travel.bookings(store.root, datetime(2026, 12, 20))
    assert [(s["place"], s["from"]) for s in stays] == [("Hotel Sakura", "2026-12-29"), ("Hostel Sakura", "2027-01-05")]


def test_check_in_is_sent_a_day_before_departure_once(store):
    mail_with(store, date(2026, 12, 1), [OUT])
    sent = []
    send = lambda t: sent.append(t) or True
    assert travel.tick(store, datetime(2026, 12, 23, 7, 14), send) == []
    assert travel.tick(store, datetime(2026, 12, 23, 7, 15), send) == ["check-in FR1234"]
    assert sent == ["✈️ Check in for FR1234 Malta to Rome, departs Thu 07:15. Booking ABC123."]
    assert travel.tick(store, datetime(2026, 12, 23, 7, 16), send) == []


def test_check_in_opens_when_the_airline_says(store):
    mail_with(store, date(2026, 12, 1), [{**OUT, "checkin_opens": "2026-12-22T07:15"}])
    assert travel.tick(store, datetime(2026, 12, 22, 7, 15), lambda t: True) == ["check-in FR1234"]


def test_a_check_in_that_could_not_be_sent_is_tried_again(store):
    mail_with(store, date(2026, 12, 1), [OUT])
    assert travel.tick(store, datetime(2026, 12, 23, 8, 0), lambda t: False) == []
    assert travel.tick(store, datetime(2026, 12, 23, 8, 1), lambda t: True) == ["check-in FR1234"]


def test_landing_in_another_zone_moves_the_owner_there(store, sched):
    mail_with(store, date(2026, 12, 1), [TOKYO])
    sent = []
    send = lambda t: sent.append(t) or True
    travel.tick(store, datetime(2026, 12, 26, 23, 59), send)  # 07:59 in Tokyo
    assert not travel.away(store.root, datetime(2026, 12, 26, 23, 59))
    assert travel.tick(store, datetime(2026, 12, 27, 0, 0), send) == ["landed TK1"]
    assert sent[-1] == "🛬 Landed in Tokyo? Your brief and reminders will follow Tokyo time."
    here = travel.describe(store.root, datetime(2026, 12, 27, 0, 0))
    assert (here["place"], here["timezone"], here["set_by"]) == ("Tokyo", "Asia/Tokyo", "flight TK1")
    # the owner corrects it: the flight doesn't move them again
    travel.set_location(store, "Osaka", now=datetime(2026, 12, 27, 1, 0))
    assert travel.tick(store, datetime(2026, 12, 27, 1, 5), send) == []
    assert travel.read(store.root)["place"] == "Osaka"


def test_landing_in_the_same_zone_changes_nothing(store):
    mail_with(store, date(2026, 12, 1), [OUT])
    sent = []
    travel.tick(store, datetime(2026, 12, 24, 8, 45), lambda t: sent.append(t) or True)
    assert not (store.root / "location.json").exists() and sent == []


def test_a_landing_found_long_after_moves_nothing(store):
    mail_with(store, date(2026, 12, 1), [TOKYO])
    assert travel.tick(store, datetime(2026, 12, 28, 12, 0), lambda t: True) == []
    assert not travel.away(store.root, datetime(2026, 12, 28, 12, 0))


def test_flying_home_says_welcome_home(store):
    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 27, 0, 0))
    back = {**TOKYO, "flight": "TK2", "from": "Tokyo", "to": "Malta", "departs": "2027-01-03T10:00",
            "arrives": "2027-01-03T18:00", "from_tz": "Asia/Tokyo", "to_tz": "Europe/Malta"}
    mail_with(store, date(2026, 12, 1), [back])
    sent = []
    assert travel.tick(store, datetime(2027, 1, 3, 18, 0), lambda t: sent.append(t) or True) == ["landed TK2"]
    there_and_back.tick(store, datetime(2027, 1, 3, 18, 0), lambda t: sent.append(t) or True)
    assert sent[-1] == "🏠 Welcome home. Nothing waiting."
    assert not travel.away(store.root, datetime(2027, 1, 3, 18, 0))


def test_a_flight_without_a_zone_finds_it_from_the_city(store):
    mail_with(store, date(2026, 12, 1), [{**TOKYO, "from_tz": "", "to_tz": "", "to": "Tokyo (HND)"}])
    flights, _ = travel.bookings(store.root, datetime(2026, 12, 20))
    assert flights[0]["to_tz"] == "Asia/Tokyo" and flights[0]["from_tz"] == "Europe/Rome"


def test_the_brief_on_a_travel_day_lists_flights_and_stays(store, sched):
    mail_with(store, date(2026, 12, 1), [TOKYO, STAY])
    lines = travel.brief_lines(store.root, date(2026, 12, 27), datetime(2026, 12, 26, 23, 0))  # in the air
    assert lines == ["✈️ TK1 Rome to Tokyo, lands 08:00 (local time). Booking XYZ9",
                     "🏨 Check in at Hotel Sakura, Tokyo. Booking HS42"]
    assert travel.brief_lines(store.root, date(2026, 12, 30), datetime(2026, 12, 30)) == []
    text = brief.morning(store, sched, datetime(2026, 12, 26, 9, 0))
    assert "**Travel**\n- ✈️ TK1 Rome to Tokyo, departs 12:00, lands Sun 08:00 (local times)" in text


def test_the_tick_moves_the_owner_before_the_brief_is_worked_out(store, monkeypatch):
    mail_with(store, date(2026, 12, 1), [TOKYO])
    sent = []
    jobs.tick(store.root, now=datetime(2026, 12, 27, 1, 0), send=lambda t: sent.append(t) or True)
    assert sent[0].startswith("🛬 Landed in Tokyo?")
    assert any(t.startswith("Good morning (Tokyo time). ") for t in sent)


def test_the_journal_says_where_the_owner_was(store, monkeypatch):
    from black_box import diarist

    travel.set_location(store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    page = diarist.write_day(store, date(2026, 12, 21), use_claude=False)
    assert "In Tokyo." in page.read_text()


def test_repeating_reminders_come_home_when_the_trip_ends_by_its_date(store, sched):
    sched.remind("2027-01-04T08:00", "Pills", repeat="daily", now=datetime(2026, 12, 20, 12, 0))
    travel.set_location(store, "Tokyo", until="2027-01-04", now=datetime(2026, 12, 20, 13, 0))
    assert sched.reminders()[0]["tz"] == "Asia/Tokyo"
    travel.tick(store, datetime(2027, 1, 3, 16, 0), lambda t: True)  # midnight in Tokyo: home again
    assert sched.reminders()[0]["tz"] == "Europe/Malta"  # 08:00 at home, not at midnight (08:00 in Tokyo)


def test_the_sunday_digest_is_about_the_owners_week_when_the_computer_is_already_on_monday(store):
    img = store.root.parent / "r.jpg"
    img.write_bytes(b"x")
    for day in ("2026-12-13", "2026-12-14", "2026-12-20"):  # the first is last week's
        store.file_receipt(str(img), "Shop", day, 10, category="food")
    travel.set_location(store, "Los Angeles", now=datetime(2026, 12, 15, 12, 0))
    text = brief.digest(store, datetime(2026, 12, 21, 3, 0))  # Sunday 18:00 in Los Angeles
    assert text.startswith("Your week: EUR 20.00 spent on food.")


def test_a_landing_message_that_could_not_be_sent_is_tried_again(store):
    mail_with(store, date(2026, 12, 1), [TOKYO])
    assert travel.tick(store, datetime(2026, 12, 27, 0, 0), lambda t: False) == ["landed TK1"]  # wrong-number down
    assert travel.away(store.root, datetime(2026, 12, 27, 0, 0))
    sent = []
    travel.tick(store, datetime(2026, 12, 27, 0, 1), lambda t: sent.append(t) or True)
    assert sent == ["🛬 Landed in Tokyo? Your brief and reminders will follow Tokyo time."]
    travel.tick(store, datetime(2026, 12, 27, 0, 2), lambda t: sent.append(t) or True)
    assert len(sent) == 1


def test_a_back_home_message_that_could_not_be_sent_is_tried_again(store):
    travel.set_location(store, "Tokyo", until="2027-01-04", now=datetime(2026, 12, 20, 12, 0))
    travel.tick(store, datetime(2027, 1, 3, 16, 0), lambda t: False)
    assert there_and_back.tick(store, datetime(2027, 1, 4, 18, 0), lambda t: False) == []
    sent = []
    there_and_back.tick(store, datetime(2027, 1, 4, 18, 1), lambda t: sent.append(t) or True)
    assert len(sent) == 1 and sent[0].startswith("🏠 Home again?")
