"""Edge cases around the evening check-in, the presence log, the journal's active hours and late jobs."""

import json
from datetime import date, datetime

import pytest

from black_box import brief, diarist, presence
from black_box.schedule import Schedule
from black_box.senses import Event
from black_box.senses import presence as presence_sense
from black_box.store import Store

DAY = date(2026, 12, 18)


@pytest.fixture
def sched(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return Schedule(store, ran_path=tmp_path / "tick.json")


def test_a_late_check_in_is_not_followed_straight_away_by_the_nudge(sched):
    store = sched.store
    jobs = {"checkin": lambda at: brief.checkin(at, now), "nudge": lambda at: brief.nudge(store, sched, now)}
    sent = []
    now = datetime(2026, 12, 13, 22, 30)  # asleep from 19:00: both times passed
    sched.tick(lambda t: sent.append(t) or True, jobs, now=now)
    assert sent == [brief.CHECKIN]


def test_a_check_in_sent_late_but_well_before_the_nudge_still_gets_one(sched):
    store = sched.store
    sent = []
    send = lambda t: sent.append(t) or True
    now = datetime(2026, 12, 13, 20, 30)
    jobs = {"checkin": lambda at: brief.checkin(at, now), "nudge": lambda at: brief.nudge(store, sched, now)}
    sched.tick(send, jobs, now=now)
    now = datetime(2026, 12, 13, 22, 0)
    jobs = {"checkin": lambda at: brief.checkin(at, now), "nudge": lambda at: brief.nudge(store, sched, now)}
    sched.tick(send, jobs, now=now)
    assert sent == [brief.CHECKIN, brief.NUDGE]


def _log(tmp_path, rows):
    log = tmp_path / "presence.jsonl"
    for when, state in rows:
        presence.record(state, datetime.fromisoformat(when), log)
    return log


def test_a_watcher_that_died_without_a_stop_does_not_stretch_into_the_next_day(tmp_path):
    log = _log(tmp_path, [("2026-12-17T10:00:00", "active"),  # then the power went: no "stop"
                          ("2026-12-18T09:00:00", "active"), ("2026-12-18T12:00:00", "away")])
    spans = [(e.time.strftime("%H:%M"), e.data["until"][11:16]) for e in presence_sense.collect(DAY, tmp_path, log)]
    assert spans == [("09:00", "12:00")]


def test_garbled_presence_lines_are_skipped_not_fatal(tmp_path):
    log = _log(tmp_path, [("2026-12-18T09:00:00", "active"), ("2026-12-18T12:00:00", "away")])
    with log.open("a") as f:
        f.write(json.dumps({"time": "2026-12-18T12:00:00", "state": None}) + "\n")
        f.write(json.dumps({"time": "2026-12-18T13:00:00+01:00", "state": "active"}) + "\n")
        f.write(json.dumps({"time": "2026-12-18T14:00:00", "state": "dancing"}) + "\n")
        f.write('{"time": "2026-12-18T15:00:0')  # cut off mid-write
    spans = [(e.time.strftime("%H:%M"), e.data["until"][11:16]) for e in presence_sense.collect(DAY, tmp_path, log)]
    assert spans == [("09:00", "12:00")]


def test_at_the_computer_until_midnight_does_not_add_hour_zero():
    found = {"presence": [Event(datetime(2026, 12, 18, 22, 0), "presence", "active", "at the computer 22:00-00:00",
                                {"until": "2026-12-19T00:00:00", "minutes": 120})]}
    text = diarist.compact(found, [], [], DAY)
    assert "Active hours: 22:00 to midnight." in text
    assert "(22:00 to midnight)" in diarist.activity(found, [], [], DAY)


def test_the_diary_still_runs_after_a_long_sleep(sched):
    ran = []
    # laptop shut at 22:30, opened at 13:00 the next day: the quiet journal still gets written for that day
    sched.tick(lambda t: True, {"diary": lambda at: ran.append(at) or None}, now=datetime(2026, 12, 14, 13, 0))
    assert ran == [datetime(2026, 12, 13, 23, 45)]
