"""A regular job that fails on a passing error is tried again over an hour, and told about once when it is given up."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import brief, jobs, people
from black_box.schedule import Schedule
from black_box.store import Store

NINE = datetime(2026, 12, 14, 9, 0)  # a Monday


@pytest.fixture
def sched(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return Schedule(store, ran_path=tmp_path / "tick.json")


class Job:
    """Fails the first `bad` times."""

    def __init__(self, bad):
        self.bad, self.at = bad, []

    def __call__(self, at):
        self.at.append(at)
        if len(self.at) <= self.bad:
            raise OSError("no route to host")
        return "Here it is."


def minutes(sched, job, start, count, name="brief", send=None, sent=None):
    sent = [] if sent is None else sent
    ran = []
    for n in range(count):
        before = len(job.at)
        sched.tick(send or (lambda t, **k: sent.append(t) or True), {name: job}, now=start + timedelta(minutes=n))
        if len(job.at) > before:
            ran.append(n)
    return ran, sent


def test_a_hiccup_costs_ten_minutes_and_isnt_mentioned(sched):
    assert minutes(sched, Job(1), NINE, 90) == ([0, 10], ["Here it is."])
    assert not any(k.endswith(".failing") for k in json.loads(sched.ran_path.read_text()))


def test_after_an_hour_of_tries_the_owner_hears_it_once_in_plain_words(sched):
    ran, sent = minutes(sched, Job(99), NINE, 300)
    assert ran == [0, 10, 30, 60]
    assert sent == ["⚠️ The morning brief of Mon 14 Dec didn't work, after several tries. The next one is on Tue at 09:00."]
    assert sched.last_ran("brief") == NINE


def test_a_job_isnt_tried_past_its_late_limit(sched):
    ran, sent = minutes(sched, Job(99), NINE + timedelta(hours=2, minutes=45), 60)  # the brief: 3 hours
    assert ran == [0, 10] and len(sent) == 1


def test_one_that_was_failing_when_the_computer_went_to_sleep_is_told_on_waking(sched):
    job = Job(99)
    minutes(sched, job, NINE, 5)
    ran, sent = minutes(sched, job, NINE + timedelta(hours=6), 5)
    assert ran == [] and len(sent) == 1
    minutes(sched, job, NINE + timedelta(days=1), 5)
    sched.set_job("brief", off=True)
    assert minutes(sched, job, NINE + timedelta(days=1, hours=6), 5) == ([], [])  # they turned it off meanwhile


def test_a_night_job_is_told_in_the_morning_and_kept_until_it_can_be_sent(sched):
    three = NINE.replace(hour=3)
    assert minutes(sched, Job(99), three, 180, name="backup")[1] == []
    assert minutes(sched, Job(99), NINE, 2, name="profile", send=lambda t: False)[1] == []
    _, sent = minutes(sched, Job(99), NINE + timedelta(minutes=2), 5, name="profile")
    assert len(sent) == 1 and sent[0].startswith("⚠️ The nightly backup of Mon 14 Dec")


def test_two_given_up_make_one_message(sched):
    job, sent = Job(99), []
    for n in range(70):
        sched.tick(lambda t: sent.append(t) or True, {"diary": job, "backup": job}, now=NINE + timedelta(hours=-6, minutes=n))
    sched.tick(lambda t: sent.append(t) or True, {}, now=NINE)
    assert len(sent) == 1 and sent[0].count("\n- The ") == 2


def test_a_birthday_reminder_waits_for_a_failing_brief_and_goes_by_itself_when_it_is_given_up(sched):
    people.set_birthday(sched.store, sched, "Luke", "12-14", now=datetime(2026, 12, 1, 10))
    _, sent = minutes(sched, Job(99), NINE, 62)
    assert [t for t in sent if "Luke's birthday" in t] and len(sent) == 2
    assert [r for r in sched.reminders()][0]["when"].startswith("2027-12-14")


def test_a_brief_that_went_out_isnt_sent_again_when_noting_it_fails(tmp_path, monkeypatch):
    from black_box import mail

    store = Store(tmp_path / "box")
    store.init()
    monkeypatch.setattr(mail, "digest", lambda *a: ("- Bob: Photos.", ["r1"]))

    def full(*a):
        raise OSError("disk full")

    monkeypatch.setattr(mail, "mark_reported", full)
    sent = []
    for n in range(3):
        jobs.tick(store.root, now=NINE + timedelta(minutes=n), send=lambda t, **k: sent.append(t) or True)
    assert len([t for t in sent if t.startswith("Good morning")]) == 1


def test_the_diary_tried_again_keeps_the_page_it_wrote(tmp_path, monkeypatch):
    from black_box import diarist, timeline

    store = Store(tmp_path / "box")
    store.init()
    at, wrote, fails = datetime(2026, 12, 14, 23, 45), [], [True]

    def write_day(store, day, model=""):
        wrote.append(day)
        page = store.root / "journal/2026/12" / f"{day}.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text('---\ndate: "x"\nsummary: true\n---\nWhat you did.\n')

    def write_timeline(store):
        if fails:
            fails.pop()
            raise RuntimeError("no")

    monkeypatch.setattr(diarist, "write_day", write_day)
    monkeypatch.setattr(timeline, "write_timeline", write_timeline)
    for n in range(12):
        jobs.tick(store.root, now=at + timedelta(minutes=n), send=lambda t, **k: True)
    assert wrote == [at.date()] and not fails
    assert brief.checkin(at, at + timedelta(hours=1)) is None  # and a check-in is never asked after midnight
