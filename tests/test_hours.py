"""The hours of a job: asked for in the check-in, added up, and put on a sheet. Made-up names and numbers."""

import json
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta

import pytest

from black_box import ahead, brief, hours, jobs, sheet, travel
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

MON = datetime(2027, 3, 1, 21, 0)  # a Monday, the first day


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: travel.ZoneInfo("Europe/Malta"))
    s = Store(tmp_path / "box")
    s.init()
    return s


def start(store, now=MON - timedelta(days=30), **more):
    return hours.set_up(store, **{"name": "Clinic", "start": "2027-03-01", "end": "2027-07-30", "total": 500, "weekly": 20,
                                  "country": "Malta", **more}, now=now)


def day(n, hour=21):
    """n days after that Monday."""
    return (MON + timedelta(days=n)).replace(hour=hour)


def ask(store, n, go=True):
    """What the check-in of a day asks, sent or not."""
    sent = []
    text = hours.evening(store, day(n, 20), day(n, 20), sent)
    for note in sent if go else []:
        note()
    return text


def holidays(*rows):
    ahead._save_parts([{"start": date(2027, 2, 1), "end": date(2027, 8, 1), "at": MON, "events": [
        {"title": t, "start": d, "end": str(date.fromisoformat(d) + timedelta(days=1)), "all_day": True, "where": "",
         "description": what, "calendar": cal} for t, d, what, cal in rows]}])


def data(store):
    return json.loads((store.root / hours.FILE).read_text())["jobs"][0]


def test_setting_up_says_when_the_weeks_dont_come_to_the_total(store):
    out = start(store)
    assert out["say"].startswith("Clinic: 500 hours from 1 Mar to 30 Jul 2027, 20 a week.")
    assert "That comes to 440, 60 short, so it has to go up at some point." in out["say"]
    out = hours.set_up(store, weekly=30, weekly_from="2027-05-03", now=day(3))
    assert "short" not in out["say"] and len(data(store)["log"]) == 0
    with pytest.raises(FilingError):
        hours.set_up(store, share="most", now=day(3))


def test_a_week_of_answers(store):
    holidays(("Freedom Day", "2027-03-10", "Public holiday", "Holidays in Malta"),
             ("King's Day", "2027-03-11", "Public holiday", "Holidays in the Netherlands"),
             ("Some day", "2027-03-12", "Observance", "Holidays in Malta"))
    start(store)
    assert ask(store, 0) == "Hours today, and on what?"
    assert hours.log(store, 6, "interviews and notes", now=day(0))["say"] == "6 h for today, 6 of 500."
    assert ask(store, 0) == ""  # it was answered already
    hours.log(store, 0, "sick", now=day(1))
    assert hours.log(store, day="tuesday", hours=5, now=day(2))["say"] == "5 h for Tue 2 Mar, 11 of 500."
    hours.log(store, 6, "notes", now=day(2))
    hours.log(store, same=True, now=day(3))
    assert data(store)["log"]["2027-03-04"]["what"] == "notes"
    assert hours.log(store, 0, now=day(4))["say"] == "Week 1: 23 h, 23 of 500. You're 3 ahead."
    for n, h in ((7, 4), (8, 4)):
        hours.log(store, h, "x", now=day(n))
    assert ask(store, 9) == ""  # the holiday
    assert ask(store, 10).startswith("Hours today")  # one of another country's is a working day
    hours.log(store, 4, "x", now=day(10))
    assert hours.log(store, 4, "x", now=day(11))["say"] == \
        "Week 2: 16 h, 39 of 500. Wednesday's public holiday didn't count, so you're 1 behind."


def test_a_day_without_an_answer_is_asked_about_once_more_at_the_weeks_end(store):
    start(store)
    for n in (0, 2, 3):
        hours.log(store, 4, "x", now=day(n))
    assert ask(store, 3) == ""
    assert ask(store, 4, go=False) == "Hours today, and on what? And on Tuesday?"
    assert ask(store, 4) == "Hours today, and on what? And on Tuesday?"  # it hadn't gone out
    text = ask(store, 5)  # Saturday: Friday's, once, with the week
    assert text.endswith("How many hours on Friday, and on what?") and "Tuesday and Friday aren't in it yet." in text
    assert text.startswith("Week 1: 12 h, 12 of 500.")
    assert ask(store, 6) == "" and ask(store, 7) == "Hours today, and on what?"
    assert "2027-03-02" not in data(store)["log"]
    assert hours.standing(store, now=day(5))["still_unknown"] == ["2027-03-02", "2027-03-05"]


def test_nothing_is_asked_outside_the_period_or_when_left_out(store):
    start(store)
    assert ask(store, -3) == "" and ask(store, 200) == ""
    from black_box import mentions
    mentions.leave_out(store, "hours", now=day(0))
    assert ask(store, 0) == "" and not hours.asks(store, day(0).date())


def test_corrections_and_what_is_never_guessed(store):
    start(store, assignment="Patient survey", share="20-80")
    hours.log(store, 6, "interviews", assignment=4, now=day(0))
    hours.log(store, day="monday", hours=5, what="interviews", assignment=4, now=day(1))
    assert data(store)["log"]["2027-03-01"]["hours"] == 5
    hours.log(store, 2, "calls", more=True, day="2027-03-01", now=day(1))
    entry = data(store)["log"]["2027-03-01"]
    assert (entry["hours"], entry["what"], entry["assignment"]) == (7, "interviews; calls", 4)
    assert "was 6" in store._git("log", "--format=%s").stdout
    for bad in ({}, {"hours": 25}, {"hours": 3, "day": "2027-03-20"}, {"hours": 3, "day": "2027-02-01"}):
        with pytest.raises(FilingError):
            hours.log(store, **bad, now=day(1))
    hours.log(store, 0, "day off", day="2027-03-20", now=day(1))
    hours.log(store, 3, "late", now=day(2, 1))  # one in the night: still the day before
    assert data(store)["log"]["2027-03-02"]["hours"] == 3


def test_a_holiday_can_be_told_and_the_country_is_asked_for(store):
    holidays(("A", "2027-03-31", "Public holiday", "Holidays in Malta"),
             ("B", "2027-04-27", "Public holiday", "Holidays in the Netherlands"))
    assert "Malta and Netherlands" in start(store, country="")["ask"]
    assert data(store)["holidays"] == {}
    hours.set_up(store, country="the Netherlands", holidays=["2027-03-02"], now=day(0))
    assert data(store)["holidays"] == {"2027-04-27": "B", "2027-03-02": ""}
    assert ask(store, 1) == ""
    hours.set_up(store, not_holidays=["2027-04-27"], now=day(0))
    assert "2027-04-27" not in data(store)["holidays"]


def test_the_tick_asks_in_the_one_check_in_and_the_answer_stops_the_nudge(store, monkeypatch):
    start(store)
    monkeypatch.setattr(brief, "_wrote_since", lambda since: False)
    texts = []
    jobs.tick(store.root, now=day(0, 20), send=lambda t: texts.append(t) or True)
    asked = [t for t in texts if "Hours today" in t]
    assert len(asked) == 1 and asked[0].startswith(brief.CHECKIN)
    sched = Schedule(store)
    assert "and your hours?" in brief.nudge(store, sched, day(0, 22))
    hours.log(store, 6, "x", now=day(0, 21))
    assert hours.answered_since(store, day(0, 20)) and brief.nudge(store, sched, day(0, 22)) is None


def test_a_broken_file_never_stops_the_check_in_and_is_never_overwritten(store):
    for bad in ("{", "[]", '{"jobs": [{"name": "x"}]}', '{"jobs": 3}'):
        (store.root / hours.FILE).write_text(bad)
        texts = []
        jobs.tick(store.root, now=day(0, 20), send=lambda t: texts.append(t) or True)
        assert any(t == brief.CHECKIN for t in texts) or texts == []
        assert hours.things(store) == {} and not hours.asks(store, MON.date())
        with pytest.raises(FilingError):
            hours.log(store, 4, now=day(0))
        assert (store.root / hours.FILE).read_text() == bad


def test_the_sheet(store, tmp_path):
    start(store, assignment="Patient survey", share="20-80", supervisor="Dr Borġ (Ħamrun)", holidays=["2027-03-10"])
    for n in range(0, 60):
        if day(n).weekday() < 5 and n != 9:
            hours.log(store, 4, "interviews with the ward, notes and a long talk about how the survey should go on " * 2,
                      assignment=2, now=day(n))
    hours.log(store, 0, "sick", day="2027-03-05", now=day(60))
    out = hours.standing(store, sheet=True, now=day(60))
    assert out["path"].endswith(".pdf") and "still_open" not in out
    assert store._git("status", "--porcelain").stdout == ""
    raw = open(out["path"], "rb").read()
    assert raw.startswith(b"%PDF") and b"Page 2 of" in raw and b"(sick)" not in raw and b"Dr Borg \\(Hamrun\\)" in raw
    for n, at in enumerate(re.findall(rb"^(\d{10}) 00000 n", raw, re.M), 1):
        assert raw[int(at):].startswith(b"%d 0 obj" % n)
    if shutil.which("pdftotext"):
        text = subprocess.run(["pdftotext", "-layout", out["path"], "-"], capture_output=True, text=True).stdout
        assert "Public holidays, not counted: Wed 10 Mar 2027." in text and "Signature" in text
        assert "of 500 hours" in text and "(50%)" in text
    part = hours.standing(store, sheet=True, since="2027-03-01", until="2027-03-05", now=day(60))
    assert part["say"] == "4 days, 16 hours." and part["path"] != out["path"]


def test_wrapping_keeps_every_letter():
    lines = sheet.wrap("a" * 300 + " end", 100)
    assert "".join(lines).replace(" ", "") == "a" * 300 + "end" and all(sheet.width(x) <= 100 for x in lines)


def test_the_share_is_only_mentioned_when_it_cant_be_right(store):
    start(store, share="20-80", total=50, weekly=20)
    hours.log(store, 6, "x", assignment=6, now=day(0))
    assert "100% is on the assignment; it has to be 20 to 80%." in hours._week_text(data(store), MON.date())
    hours.log(store, 6, "y", now=day(1))
    assert "assignment" not in hours._week_text(data(store), MON.date())
