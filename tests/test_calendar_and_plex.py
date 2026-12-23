"""Calendar events (recurring ones too) reach the brief and the journal, and Plex history reaches the journal."""

import http.client
import io
import json
import os
import time
import urllib.error
from datetime import UTC, date, datetime, timedelta

import pytest

from black_box import brief, calendar
from black_box.config import Config, config_dir
from black_box.schedule import Schedule
from black_box.senses import plex
from black_box.store import Store

ORIGINAL_LISTING = calendar._listing

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:1
DTSTART:20261201T090000
DTEND:20261201T110000
RRULE:FREQ=WEEKLY;BYDAY=TU
SUMMARY:Beekeeping lecture
LOCATION:Room 2
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART;VALUE=DATE:20261215
DTEND;VALUE=DATE:20261216
SUMMARY:Elena's birthday
END:VEVENT
END:VCALENDAR
"""


def setup_calendar(tmp_path, monkeypatch):
    monkeypatch.setattr(calendar, "_fetch", lambda url, wait=30: ICS)
    cfg_dir = config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.toml").write_text('calendar_ics = ["https://example.invalid/secret.ics"]\n')


def test_recurring_and_all_day_events_are_listed(tmp_path, monkeypatch):
    setup_calendar(tmp_path, monkeypatch)
    cfg = Config(calendar_ics=["x"])
    day = calendar.events(cfg, date(2026, 12, 15), date(2026, 12, 15))
    assert [calendar.describe(e) for e in day] == ["all day Elena's birthday",
                                                    "09:00-11:00 Beekeeping lecture (Room 2)"]
    assert len(calendar.events(cfg, date(2026, 12, 1), date(2026, 12, 31))) == 6  # 5 Tuesdays and the birthday


@pytest.fixture
def clock(monkeypatch):
    """Sets the computer's own zone."""
    def in_zone(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()

    yield in_zone
    monkeypatch.undo()
    time.tzset()


def ics(*events):
    """An iCal file with these events, each a list of its lines."""
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", *(
        line for n, e in enumerate(events) for line in ("BEGIN:VEVENT", f"UID:e{n}", *e, "END:VEVENT")),
        "END:VCALENDAR", ""]).encode()


def on(day, *events, until=None):
    """What an iCal address with these events gives for a day."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(calendar, "_fetch", lambda url, wait=30: ics(*events))
        return [(e["title"], e["start"]) for e in calendar.events(Config(calendar_ics=["x"]), day, until or day)]


@pytest.mark.parametrize("zone, starts, ends, local", [
    ("America/New_York", "20261216T013000Z", "20261216T030000Z", "2026-12-15T20:30"),
    ("Europe/Rome", "20261214T233000Z", "20261215T003000Z", "2026-12-15T00:30"),
    ("Asia/Tokyo", "20261214T233000Z", "20261215T003000Z", "2026-12-15T08:30"),
    ("Pacific/Pago_Pago", "20261216T103000Z", "20261216T105000Z", "2026-12-15T23:30"),
    ("Pacific/Kiritimati", "20261214T101500Z", "20261214T110000Z", "2026-12-15T00:15")])
def test_an_ical_event_near_midnight_is_on_the_computers_day(clock, zone, starts, ends, local):
    clock(zone)
    choir = [f"DTSTART:{starts}", f"DTEND:{ends}", "SUMMARY:Choir"]
    assert on(date(2026, 12, 15), choir) == [("Choir", local)]
    assert on(date(2026, 12, 14), choir) == on(date(2026, 12, 16), choir) == []


def test_a_repeating_ical_event_in_another_zone_is_on_the_computers_day_across_summer_time(clock):
    clock("Pacific/Pago_Pago")  # 24 hours behind Auckland, 23 once that goes back an hour on 4 April 2027
    call = ["DTSTART;TZID=Pacific/Auckland:20270326T003000", "DTEND;TZID=Pacific/Auckland:20270326T010000",
            "RRULE:FREQ=WEEKLY;COUNT=4", "SUMMARY:Call"]
    assert on(date(2027, 3, 24), call, until=date(2027, 4, 30)) == [
        ("Call", f"2027-{day}") for day in ("03-25T00:30", "04-01T00:30", "04-08T01:30", "04-15T01:30")]
    assert on(date(2027, 3, 25), call) == [("Call", "2027-03-25T00:30")] and on(date(2027, 3, 26), call) == []


def test_ical_events_that_start_or_end_at_midnight_are_on_one_day(clock):
    clock("America/New_York")
    late = ["DTSTART:20261215T030000Z", "DTEND:20261215T050000Z", "SUMMARY:Late show"]  # 22:00 to midnight
    first = ["DTSTART:20261215T050000Z", "DTEND:20261215T060000Z", "SUMMARY:Night bus"]  # midnight to 01:00
    whole = ["DTSTART;VALUE=DATE:20261215", "DTEND;VALUE=DATE:20261216", "SUMMARY:Harvest day"]
    floating = ["DTSTART:20261215T233000", "DTEND:20261216T003000", "SUMMARY:Stargazing"]
    events = (late, first, whole, floating)
    assert on(date(2026, 12, 14), *events) == [("Late show", "2026-12-14T22:00")]
    assert on(date(2026, 12, 15), *events) == [("Harvest day", "2026-12-15"), ("Night bus", "2026-12-15T00:00"),
                                               ("Stargazing", "2026-12-15T23:30")]
    assert on(date(2026, 12, 16), *events) == [("Stargazing", "2026-12-15T23:30")]  # until 00:30


def test_ical_events_that_were_cancelled_are_left_out():
    def meeting(title, *more):
        return ["DTSTART:20261215T100000", "DTEND:20261215T110000", f"SUMMARY:{title}", *more]

    assert on(date(2026, 12, 15), meeting("Budget", "STATUS:CANCELLED"), meeting("Roof", "STATUS:cancelled"),
              meeting("Garden", "STATUS:CONFIRMED"), meeting("Paint", "STATUS:TENTATIVE"), meeting("Tiles")) == [
        (title, "2026-12-15T10:00") for title in ("Garden", "Paint", "Tiles")]


def test_one_cancelled_day_of_a_repeating_ical_event_is_left_out():
    weekly = ["DTSTART:20261208T180000", "DTEND:20261208T190000", "RRULE:FREQ=WEEKLY;COUNT=3", "SUMMARY:Pottery"]
    off = ["DTSTART:20261215T180000", "DTEND:20261215T190000", "RECURRENCE-ID:20261215T180000", "SUMMARY:Pottery",
           "STATUS:CANCELLED"]
    both = ics(weekly, off).replace(b"UID:e1", b"UID:e0")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(calendar, "_fetch", lambda url, wait=30: both)
        got = calendar.events(Config(calendar_ics=["x"]), date(2026, 12, 1), date(2026, 12, 31))
    assert [e["start"][:10] for e in got] == ["2026-12-08", "2026-12-22"]


ADDRESS = "https://calendar.example/private-abc123/basic.ics"
PAGE = b"<!DOCTYPE html><title>Sign in</title>"


@pytest.fixture
def site(monkeypatch):
    """The address, which gives `answer` (or an HTTP error, for a number), and the clock: `at`, in seconds."""
    class Site:
        answer, at, asked = ics(["DTSTART:20261215T100000", "SUMMARY:Choir"]), 1_800_000_000.0, 0

        def open(self, url, timeout):
            self.asked += 1
            if isinstance(self.answer, int):
                raise urllib.error.HTTPError(url, self.answer, "no", {}, None)
            if isinstance(self.answer, Exception):
                raise self.answer
            return io.BytesIO(self.answer)

        def later(self, **ago):
            self.at += timedelta(**ago).total_seconds()

        def titles(self, strict=True, urls=(ADDRESS,)):
            day = date(2026, 12, 15)
            got = calendar.events(Config(calendar_ics=list(urls)), day, day, strict=strict)
            return [e["title"] for e in got]

    fake = Site()
    monkeypatch.setattr(calendar.urllib.request, "urlopen", fake.open)
    monkeypatch.setattr(calendar.time, "time", lambda: fake.at)
    monkeypatch.setattr(calendar.Path, "write_bytes", lambda path, data, write=calendar.Path.write_bytes: (
        write(path, data), os.utime(path, (fake.at, fake.at)))[0])
    return fake


def test_an_ical_address_is_read_once_in_fifteen_minutes(site):
    assert site.titles() == site.titles() == ["Choir"] and site.asked == 1
    site.later(minutes=16)
    site.answer = ics(["DTSTART:20261215T100000", "SUMMARY:Band"])
    assert site.titles() == ["Band"] and site.asked == 2


@pytest.mark.parametrize("answer", [PAGE, b"", 404, 503, OSError("offline"), http.client.IncompleteRead(b"BEGIN"),
                                    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:1\r\n"])
def test_an_ical_address_that_gives_no_calendar_never_reads_as_an_empty_one(site, answer):
    good, site.answer = site.answer, answer
    with pytest.raises(calendar.Unread):
        site.titles()
    assert site.titles(strict=False) == []
    site.answer = good
    assert site.titles() == ["Choir"]
    site.answer = answer
    site.later(days=6)
    assert site.titles() == ["Choir"]  # the last copy, which is still there
    site.later(days=2)
    with pytest.raises(calendar.Unread):  # too old to go by
        site.titles()
    site.answer = good
    assert site.titles() == ["Choir"]


def test_a_web_page_kept_from_before_isnt_read_as_a_calendar(site):
    path = calendar._copy(ADDRESS)
    path.parent.mkdir(parents=True)
    path.write_bytes(PAGE)
    assert site.titles() == ["Choir"]


def test_a_calendar_that_cant_be_understood_is_unread(monkeypatch):
    monkeypatch.setattr(calendar, "_fetch", lambda url, wait=30: b"BEGIN:VCALENDAR\r\nnonsense\r\nEND:VCALENDAR")
    cfg, day = Config(calendar_ics=[ADDRESS]), date(2026, 12, 15)
    with pytest.raises(calendar.Unread) as wrong:
        calendar.events(cfg, day, day, strict=True)
    assert "abc123" not in str(wrong.value) and calendar.events(cfg, day, day) == []


def test_an_ical_address_counts_as_broken_after_an_hour_and_until_it_works(site):
    assert calendar.broken(ADDRESS) is None
    good = site.answer = site.answer.replace(b"VERSION:2.0", b"VERSION:2.0\r\nX-WR-CALNAME:Choir\\, band")
    site.titles()
    site.later(hours=1)
    site.answer = 404
    site.titles()
    assert calendar.broken(ADDRESS) is None  # it may be a hiccup
    site.later(minutes=59)
    assert calendar.broken(ADDRESS) is None and site.asked == 2
    site.later(minutes=1)
    assert calendar.broken(ADDRESS) == {"why": "gone", "name": "Choir, band", "copy": datetime.fromtimestamp(1_800_000_000)}
    assert calendar.broken(ADDRESS) and site.asked == 3  # known, and not asked again for an hour
    site.later(days=7)
    assert calendar.broken(ADDRESS)["copy"] is None  # too old to use
    site.answer = good
    site.later(hours=1)
    assert calendar.broken(ADDRESS) is None


def test_being_offline_isnt_a_broken_address(site):
    site.answer = OSError("offline")
    for _ in range(3):
        site.titles(strict=False)
        site.later(hours=5)
    assert calendar.broken(ADDRESS) is None
    site.answer = 503
    site.titles(strict=False)
    assert calendar.broken(ADDRESS) is None


def test_the_brief_puts_the_calendar_with_reminders(tmp_path, monkeypatch):
    setup_calendar(tmp_path, monkeypatch)
    store = Store(tmp_path / "box")
    store.init()
    sched = Schedule(store, ran_path=tmp_path / "t.json")
    sched.remind("2026-12-15T08:00", "Take the bins out", now=datetime(2026, 12, 14))
    text = brief.morning(store, sched, datetime(2026, 12, 15, 9))
    assert text == ("Good morning. Elena's birthday · Take the bins out 08:00 · Beekeeping lecture 09:00.\n\n"
                    "**Today**\n- 09:00-11:00 Beekeeping lecture (Room 2)")  # below only what the first line hasn't: where


def test_plex_history_becomes_journal_events(tmp_path, monkeypatch):
    cfg_dir = config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.toml").write_text('plex_url = "http://plex.local:32400"\nplex_token = "t"\n')
    at = int(datetime(2026, 12, 8, 21, 30).timestamp())
    body = {"MediaContainer": {"Metadata": [
        {"type": "episode", "grandparentTitle": "Severance", "parentIndex": 2, "index": 3, "title": "Who Is Alive?",
         "viewedAt": at},
        {"type": "movie", "title": "Arrival", "year": 2016, "viewedAt": at + 3600}]}}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return json.dumps(body).encode()

    seen = {}

    def fake_open(req, timeout):
        seen["token"] = req.headers.get("X-plex-token")
        return Response()

    monkeypatch.setattr(plex.urllib.request, "urlopen", fake_open)
    events = plex.collect(date(2026, 12, 8), tmp_path)
    assert [e.text for e in events] == ["Severance S2E3: Who Is Alive?", "Arrival (2016)"]
    assert seen["token"] == "t"


def record(*answers):
    """The record of a Claude run: each (tool, input, answer), as Claude Code writes it."""
    rows = [{"type": "system", "subtype": "init"}]
    for n, (name, given, answer) in enumerate(answers):
        rows.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": f"t{n}", "name": f"mcp__claude_ai_Google_Calendar__{name}", "input": given}]}})
        rows.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{n}", "is_error": answer is None, "content": json.dumps(answer)}]}})
    return "\n".join(map(json.dumps, [*rows, {"type": "result", "result": "done"}]))


DAY = {"startTime": "2026-12-15T00:00:00", "endTime": "2026-12-15T23:59:59"}
LECTURE = {"summary": "ECL3004 lecture", "location": "ALT", "start": {"dateTime": "2026-12-15T08:00:00"},
           "end": {"dateTime": "2026-12-15T10:00:00"}}
BOTH = ("list_calendars", {}, {"calendars": [{"id": "a", "summary": "Me"}, {"id": "b", "summary": "Timetable"}]})


def test_without_an_address_the_connector_is_asked_once_and_cached(tmp_path, monkeypatch):
    import subprocess

    calls = []

    class Done:
        stdout = record(BOTH, ("list_events", {"calendarId": "a", **DAY}, {}),
                        ("list_events", {"calendarId": "b", **DAY}, {"events": [LECTURE, {"summary": "no time"}]}))

    def fake_run(argv, **kw):
        calls.append(argv)
        return Done()

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(calendar, "_listing", ORIGINAL_LISTING)
    cfg = Config()
    first = calendar.events(cfg, date(2026, 12, 15), date(2026, 12, 15))
    again = calendar.events(cfg, date(2026, 12, 15), date(2026, 12, 15))
    assert [calendar.describe(e) for e in first] == ["08:00-10:00 ECL3004 lecture (ALT)"] and again == first
    assert first[0]["calendars"] == ["Timetable"]
    assert len(calls) == 1 and "haiku" in calls[0]
    assert calendar.events(Config(calendar_connector=False), date(2026, 12, 16), date(2026, 12, 16)) == []


def test_part_of_the_calendar_is_never_taken_for_all_of_it():
    def listed(*answers):
        return calendar._listed(record(*answers), date(2026, 12, 15), date(2026, 12, 15))

    a, b = {"calendarId": "a", **DAY}, {"calendarId": "b", **DAY}
    page = {"events": [LECTURE], "nextPageToken": "x"}
    assert listed(BOTH, ("list_events", a, {})) is None  # one calendar wasn't looked at
    assert listed(BOTH, ("list_events", a, {}), ("list_events", b, page)) is None  # nor its last page
    got = listed(BOTH, ("list_events", a, {}), ("list_events", b, page),
                 ("list_events", {**b, "pageToken": "x"}, {"events": [{**LECTURE, "summary": "Next"}]}))
    assert [(e["summary"], e["calendar"]) for e in got[0]] == [("ECL3004 lecture", "Timetable"), ("Next", "Timetable")]
    assert listed(BOTH, ("list_events", a, {}), ("list_events", {**b, "endTime": "2026-12-14T23:59:59"}, {})) is None
    assert listed(BOTH, ("list_events", a, {}), ("list_events", b, None)) == ([], ["Timetable"])  # refused, and said
    assert listed(BOTH, ("list_events", b, None)) is None and listed() is None
    too_long = record(BOTH, ("list_events", a, {}), ("list_events", b, {})).replace(
        '"tool_use_id": "t2", "is_error": false, "content": "{}"', '"tool_use_id": "t2", "content": "<persisted-output>"')
    assert "persisted" in too_long and calendar._listed(too_long, date(2026, 12, 15), date(2026, 12, 15)) is None
    assert calendar._listed("claude: not logged in", date(2026, 12, 15), date(2026, 12, 15)) is None


def test_connector_answers_in_odd_shapes_are_read(monkeypatch):

    answer = ('I checked your calendars [primary, Work]:\n```json\n{"events": ['
              '{"start": {"dateTime": "2026-12-15T07:00:00Z"}, "end": {"dateTime": "2026-12-15T09:00:00Z"}, '
              '"summary": "Lecture", "location": "ALT"},'
              '{"start": "2026-12-15T14:00", "end": "2026-12-15", "all_day": "false", "title": "Seminar"},'
              '{"start": "2026-12-15", "all_day": true, "title": "Exam week"},'
              '{"start": "2026-12-20T10:00", "title": "Out of range"},'
              '{"start": "soon", "title": "Broken"}]}\n```\nNote: done [2].')
    monkeypatch.setattr(calendar, "_listing", lambda start, end, model, page=30: (calendar._first_json(answer), []))
    got = calendar.events(Config(), date(2026, 12, 15), date(2026, 12, 15))
    utc = datetime(2026, 12, 15, 7, tzinfo=UTC).astimezone().strftime("%H:%M")
    assert [calendar.describe(e) for e in got] == [
        "all day Exam week",
        *sorted([f"{utc}-" + datetime(2026, 12, 15, 9, tzinfo=UTC).astimezone().strftime("%H:%M")
                 + " Lecture (ALT)", "14:00 Seminar"])]


def test_events_that_started_earlier_still_show(monkeypatch):
    answer = ('[{"start": "2026-12-10", "end": "2026-12-21", "all_day": true, "title": "Trip to Rome"},'
              '{"start": "2026-12-12T22:00", "end": "2026-12-13T02:00", "title": "Party"},'
              '{"start": "2026-12-12T20:00", "end": "2026-12-13T00:00", "title": "Dinner"},'
              '{"start": "2026-12-12", "end": "2026-12-13", "all_day": true, "title": "Yesterday only"}]')
    monkeypatch.setattr(calendar, "_listing", lambda start, end, model, page=30: (calendar._first_json(answer), []))
    got = calendar.events(Config(), date(2026, 12, 13), date(2026, 12, 13))
    assert sorted(e["title"] for e in got) == ["Party", "Trip to Rome"]
