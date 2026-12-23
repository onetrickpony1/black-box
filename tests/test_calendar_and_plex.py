"""Calendar events (recurring ones too) reach the brief and the journal, and Plex history reaches the journal."""

import json
from datetime import UTC, date, datetime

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
