"""A plan mentioned in the chat: handed back for the calendar tool, checked for clashes, and known at once."""

import asyncio
import json
from datetime import datetime, timedelta

import pytest

from black_box import ahead, plans, travel, trips
from black_box.config import load_config
from black_box.mcp_server import build
from black_box.plans import plan
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 15, 12, 0)  # a Tuesday
WED = "2026-12-16"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: travel.ZoneInfo("Europe/Malta"))
    s = Store(tmp_path / "box")
    s.init()
    return s


def copy(*events, at=NOW - timedelta(hours=2)):
    """The calendar's copy, read two hours ago."""
    day = at.date()
    ahead._save_parts([{"start": day, "end": day + timedelta(days=400), "at": at, "events": list(events)}])


def event(title, start, end, **more):
    return {"title": title, "start": start, "end": end, "all_day": "T" not in start, "where": "", "description": "",
            "calendar": "Me", **more}


def on(store, day=WED, now=NOW):
    d = datetime.fromisoformat(day).date()
    return [(e["title"], e["start"][11:]) for e in ahead.at_once(load_config(), d, d, now, store.root)["events"]]


def test_a_plan_is_handed_to_the_calendar_tool_without_guests_and_is_known_at_once(store):
    copy(event("Dentist", f"{WED}T10:30", f"{WED}T11:00"))
    out = plan(store, "Nina", f"{WED}T10:00", now=NOW)
    assert out["say"] == "In your calendar: Nina, Wed 10:00. It overlaps Dentist at 10:30."
    assert out["create_event"] == {"summary": "Nina", "startTime": f"{WED}T10:00:00", "endTime": f"{WED}T11:00:00",
                                   "timeZone": "Europe/Malta", "notificationLevel": "NONE"}
    assert on(store) == [("Nina", "10:00"), ("Dentist", "10:30")]
    assert Schedule(store).reminders() == []
    assert store._git("status", "--porcelain").stdout == ""


def test_what_only_touches_or_lasts_all_day_is_no_clash(store):
    copy(event("Class", f"{WED}T09:00", f"{WED}T10:00"), event("Later", f"{WED}T11:00", f"{WED}T12:00"),
         event("Holiday", WED, "2026-12-17"))
    assert plan(store, "Nina", f"{WED}T10:00", now=NOW)["say"] == "In your calendar: Nina, Wed 10:00."


def test_the_next_copy_decides(store):
    copy()
    plan(store, "Nina", f"{WED}T10:00", now=NOW)
    later = NOW + timedelta(hours=12)
    copy(event("Nina", f"{WED}T10:00", f"{WED}T11:00"), at=later)
    assert on(store, now=later) == [("Nina", "10:00")]
    copy(at=later)  # it never got there, or was deleted since
    assert on(store, now=later) == []


def test_without_a_copy_the_plan_is_still_known(store):
    assert plan(store, "Nina", f"{WED}T10:00", now=NOW)["say"] == "In your calendar: Nina, Wed 10:00."
    assert on(store) == [("Nina", "10:00")]


def test_said_twice_or_put_there_by_gmail_isnt_added_again(store):
    copy(event("Dinner with Nina", f"{WED}T20:00", f"{WED}T22:00"))
    assert plan(store, "Nina", f"{WED}T20:00", now=NOW) == {"say": "It's in your calendar already: Nina, Wed 20:00."}
    plan(store, "Sam", f"{WED}T10:00", now=NOW)
    assert "create_event" not in plan(store, "Coffee with Sam", f"{WED}T10:00", now=NOW)


def test_moved_and_off(store):
    plan(store, "Nina", f"{WED}T10:00", end=f"{WED}T10:30", now=NOW)
    copy(event("Nina", f"{WED}T10:00", f"{WED}T10:30"), at=NOW + timedelta(hours=1))
    then = NOW + timedelta(hours=2)
    out = plan(store, change="nina", start="11:00", now=then)
    assert out["update_event"]["startTime"] == f"{WED}T11:00:00" and out["update_event"]["endTime"] == f"{WED}T11:30:00"
    assert '"Nina" at 2026-12-16T10:00' in out["do"] and out["say"] == "In your calendar: Nina, Wed 11:00."
    assert on(store, now=then) == [("Nina", "11:00")]
    out = plan(store, change=out["id"], off=True, now=then)
    assert out["delete_event"]["notificationLevel"] == "NONE" and out["say"] == "Taken out of your calendar: Nina, Wed 11:00."
    assert on(store, now=then) == []
    with pytest.raises(FilingError):
        plan(store, change="nina", start="12:00", now=then)


def test_without_the_calendar_it_is_a_reminder_that_moves_and_goes_too(store):
    copy()
    out = plan(store, "Nina", f"{WED}T10:00", now=NOW)
    out = plan(store, change=out["id"], calendar_tool=False, now=NOW)
    assert out["say"] == "I couldn't reach your calendar, so it's a reminder: Nina, Wed 10:00. I'll remind you at 09:00."
    assert on(store) == []
    sched = Schedule(store)
    assert [r["when"] for r in sched.reminders()] == [f"{WED}T09:00"]
    out = plan(store, change="nina", start="11:00", now=NOW)
    assert "update_event" not in out and [r["when"] for r in sched.reminders()] == [f"{WED}T10:00"]
    plan(store, change="nina", off=True, now=NOW)
    assert sched.reminders() == []
    assert "reminder" in plan(store, "Sam", f"{WED}T15:00", calendar_tool=False, now=NOW)["say"]


def test_a_change_the_calendar_refused_leaves_the_event_as_it_was(store):
    copy()
    pid = plan(store, "Nina", f"{WED}T10:00", now=NOW)["id"]
    plan(store, change=pid, start="11:00", now=NOW)
    out = plan(store, change=pid, calendar_tool=False, now=NOW)
    assert "It's now: Nina, Wed 11:00" in out["say"] and on(store) == [("Nina", "10:00")]
    plan(store, change=pid, off=True, now=NOW)
    assert Schedule(store).reminders() == []
    assert "still in it" in plan(store, change=pid, calendar_tool=False, now=NOW)["say"]
    assert on(store) == [("Nina", "10:00")]
    with pytest.raises(FilingError):
        plan(store, change=pid, calendar_tool=False, now=NOW)
    assert on(store) == [("Nina", "10:00")]


def test_which_one_is_asked_only_when_several_fit_and_others_events_are_left_alone(store):
    copy()
    plan(store, "Nina lunch", f"{WED}T12:00", now=NOW)
    plan(store, "Nina at the gym", f"{WED}T18:00", now=NOW)
    with pytest.raises(FilingError, match="more than one fits"):
        plan(store, change="nina", off=True, now=NOW)
    assert "Nina lunch" in plan(store, change="lunch", off=True, now=NOW)["say"]
    with pytest.raises(FilingError, match="Google Calendar themselves"):
        plan(store, change="dentist", off=True, now=NOW)


def test_all_day_and_what_has_passed(store):
    copy()
    out = plan(store, "Mum visiting", "2026-12-18", end="2026-12-20", now=NOW)
    assert out["create_event"]["allDay"] and out["create_event"]["endTime"] == "2026-12-21T00:00:00"
    assert out["say"] == "In your calendar: Mum visiting, Fri." and on(store, "2026-12-20") == [("Mum visiting", "")]
    assert on(store, "2026-12-21") == []
    with pytest.raises(FilingError, match="has passed"):
        plan(store, "Nina", "2026-12-15T09:00", now=NOW)
    assert plan(store, "Party", f"{WED}T22:00", end="01:00", now=NOW)["create_event"]["endTime"] == "2026-12-17T01:00:00"


def test_away_the_time_is_that_places_and_a_trip_in_the_way_is_said(store):
    copy()
    travel.set_location(store, "Tokyo", now=NOW)
    out = plan(store, "Umi", f"{WED}T10:00", now=NOW)
    assert out["create_event"]["timeZone"] == "Asia/Tokyo" and out["say"] == "In your calendar: Umi, Wed 10:00."
    assert on(store) == [("Umi", "02:00")]  # on the computer's clock, as all of the copy
    assert "You're in Tokyo" in plan(store, "Plumber", f"{WED}T15:00", where="home", now=NOW)["say"]


def test_a_trip_still_to_come(store):
    copy()
    trips._write({"trips": [{"kind": "stay", "title": "London", "place": "London", "tz": "Europe/London",
                             "start": "2026-12-20", "end": "2026-12-27"}], "told": {}})
    out = plan(store, "Nina", "2026-12-23T10:00", now=NOW)
    assert "You'll be in London" in out["say"] and out["create_event"]["timeZone"] == "Europe/London"
    assert "You'll" not in plan(store, "Nina again", "2026-12-24T10:00", where="London", now=NOW)["say"]


def test_a_broken_file_never_hides_the_calendar(store):
    copy(event("Dentist", f"{WED}T10:30", f"{WED}T11:00"))
    for bad in ("{", "[1]", '[{"id": "a"}]', "{}"):
        (store.root / plans.FILE).write_text(bad)
        assert on(store) == [("Dentist", "10:30")]
        with pytest.raises(FilingError):
            plan(store, "Nina", f"{WED}T10:00", now=NOW)
        assert (store.root / plans.FILE).read_text() == bad


def test_whats_on_tomorrow_has_it(store):
    now = datetime.now()
    tomorrow = (now + timedelta(days=1)).date().isoformat()
    copy(at=now)
    mcp = build(store.root)

    def call(name, **args):
        out = asyncio.run(mcp.call_tool(name, args))
        out = out[1] if isinstance(out, tuple) else json.loads(out[0].text)
        return out.get("result", out)

    call("plan", title="Nina", start=f"{tomorrow}T10:00")
    assert [e["title"] for e in call("calendar_events", start=tomorrow)["events"]] == ["Nina"]
    assert [e["title"] for e in call("day", date=tomorrow)["calendar"]] == ["Nina"]


def test_forgetting_takes_the_plan_and_says_the_calendar_still_has_it(store):
    def since(at, start):
        return datetime.fromisoformat(at) >= start

    copy()
    plan(store, "Nina", f"{WED}T10:00", now=NOW - timedelta(hours=1))
    was = (store.root / plans.FILE).read_text()
    plan(store, change="nina", off=True, now=NOW)
    assert not plans.put_in_since((store.root / plans.FILE).read_text(), NOW, since)
    plan(store, "Secret", f"{WED}T15:00", now=NOW)
    text = (store.root / plans.FILE).read_text()
    assert plans.put_in_since(text, NOW, since)
    assert json.loads(plans.forget(was, text)) == []  # the new one goes, and what was off stays off
