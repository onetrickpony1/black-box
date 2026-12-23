"""Reminders arrive once (or again, when they repeat), jobs run once a day even after a missed tick, and the
brief and digest say what is coming up."""

from datetime import datetime, timedelta

import pytest

from black_box import brief
from black_box.schedule import Schedule, next_repeat, parse_days
from black_box.store import FilingError, Store


@pytest.fixture
def sched(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return Schedule(store, ran_path=tmp_path / "tick.json")


NOW = datetime(2026, 12, 12, 23, 0)


def test_a_reminder_is_sent_once_at_its_time(sched):
    sent = []
    send = lambda t: sent.append(t) or True
    item = sched.remind("2026-12-13T09:30", "Call the garage", now=NOW)
    assert sched.tick(send, {}, now=NOW) == []
    assert sched.tick(send, {}, now=datetime(2026, 12, 13, 9, 30)) == [f"reminder {item['id']}"]
    assert sent == ["⏰ Call the garage"]
    assert sched.tick(send, {}, now=datetime(2026, 12, 13, 9, 31)) == []
    assert sched.reminders() == []


def test_a_late_reminder_says_when_it_was_due_and_a_failed_send_is_tried_again(sched):
    sched.remind("2026-12-13T09:30", "Pay the bill", now=NOW)
    assert sched.tick(lambda t: False, {}, now=datetime(2026, 12, 13, 9, 30)) == []
    sent = []
    sched.tick(lambda t: sent.append(t) or True, {}, now=datetime(2026, 12, 13, 14, 0))
    assert sent == ["⏰ Pay the bill (due Sun 13 Dec 09:30)"]


def test_repeating_reminders_move_on_and_birthdays_come_back_yearly(sched):
    item = sched.remind("2026-03-03", "Elena's birthday", repeat="yearly", now=NOW)
    assert item["when"] == "2027-03-03T09:00"  # a past date moves to the next one
    sent = []
    sched.tick(lambda t: sent.append(t) or True, {}, now=datetime(2027, 3, 3, 9, 0))
    assert sched.reminders()[0]["when"] == "2028-03-03T09:00"
    assert next_repeat(datetime(2026, 1, 31, 9), "monthly") == datetime(2026, 2, 28, 9)
    assert next_repeat(datetime(2026, 12, 11, 9), "weekdays") == datetime(2026, 12, 14, 9)


def test_bad_reminders_are_refused_and_cancel_works(sched):
    with pytest.raises(FilingError, match="has passed"):
        sched.remind("2026-12-01T10:00", "old", now=NOW)
    with pytest.raises(FilingError, match="YYYY-MM-DDTHH:MM"):
        sched.remind("tomorrow", "x", now=NOW)
    with pytest.raises(FilingError):
        sched.remind("2026-12-20", "x", repeat="hourly", now=NOW)
    item = sched.remind("2026-12-20", "x", now=NOW)
    sched.cancel(item["id"])
    assert sched.reminders() == []
    with pytest.raises(FilingError):
        sched.cancel(item["id"])


def test_a_reminder_changes_time_and_words_and_keeps_its_repeat(sched):
    item = sched.remind("2026-12-14T08:00", "Pills", repeat="daily", now=NOW)
    moved = sched.change(item["id"], when="2026-12-14T09:00", now=NOW)
    assert (moved["id"], moved["when"], moved["repeat"]) == (item["id"], "2026-12-14T09:00", "daily")
    sched.change(item["id"], text="Pills with food", now=NOW)
    assert [(r["when"], r["text"]) for r in sched.reminders()] == [("2026-12-14T09:00", "Pills with food")]
    once = sched.remind("2026-12-20", "x", now=NOW)
    with pytest.raises(FilingError, match="has passed"):
        sched.change(once["id"], when="2026-12-01T10:00", now=NOW)
    with pytest.raises(FilingError, match="new time or the new text"):
        sched.change(once["id"], now=NOW)
    sched.cancel(once["id"])
    with pytest.raises(FilingError, match="no open reminder"):
        sched.change(once["id"], text="y", now=NOW)


def test_a_weekday_reminder_never_starts_in_a_weekend(sched):
    friday = datetime(2026, 12, 25, 19, 0)
    item = sched.remind("2026-12-26T08:00", "Stand-up", repeat="weekdays", now=friday)
    assert item["when"] == "2026-12-28T08:00"
    sent = []
    send = lambda t: sent.append(t) or True
    sched.tick(send, {}, now=datetime(2026, 12, 26, 8, 0))
    sched.tick(send, {}, now=datetime(2026, 12, 27, 8, 0))
    assert sent == []
    sched.tick(send, {}, now=datetime(2026, 12, 28, 8, 0))
    assert sent == ["⏰ Stand-up"] and sched.reminders()[0]["when"] == "2026-12-29T08:00"
    # moved to a Sunday: the Monday after it. A day in the week stays as asked, and so does a weekend for any other repeat
    assert sched.change(item["id"], when="2027-01-03T09:00", now=friday)["when"] == "2027-01-04T09:00"
    assert sched.change(item["id"], when="2027-01-05T09:00", now=friday)["when"] == "2027-01-05T09:00"
    assert sched.remind("2026-12-26T08:00", "Pills", repeat="daily", now=friday)["when"] == "2026-12-26T08:00"
    assert sched.remind("2026-12-26T08:00", "Market", repeat="weekly", now=friday)["when"] == "2026-12-26T08:00"
    assert sched.remind("2026-12-26T08:00", "Parcel", now=friday)["when"] == "2026-12-26T08:00"


def test_a_weekday_reminder_brought_back_in_a_weekend_waits_for_monday(sched):
    item = sched.remind("2026-12-24T08:00", "Stand-up", repeat="weekdays", now=datetime(2026, 12, 23, 19, 0))
    sched.cancel(item["id"], now=datetime(2026, 12, 23, 20, 0))
    assert sched.reopen(item["id"], now=datetime(2026, 12, 26, 7, 0))["when"] == "2026-12-28T08:00"


def test_jobs_run_once_a_day_and_a_missed_one_runs_late_but_not_too_late(sched):
    ran = []
    jobs = {"brief": lambda at: ran.append(at) or "brief text", "digest": lambda at: None,
            "diary": lambda at: None}
    send = lambda t: True
    assert "brief" not in sched.tick(send, jobs, now=datetime(2026, 12, 14, 8, 59))
    assert "brief" in sched.tick(send, jobs, now=datetime(2026, 12, 14, 9, 0))
    assert "brief" not in sched.tick(send, jobs, now=datetime(2026, 12, 14, 9, 1))
    assert "brief" in sched.tick(send, jobs, now=datetime(2026, 12, 15, 11, 0))  # asleep at 9: runs late
    assert "brief" not in sched.tick(send, jobs, now=datetime(2026, 12, 16, 23, 0))  # 14 hours late: skipped
    assert ran == [datetime(2026, 12, 14, 9, 0), datetime(2026, 12, 15, 9, 0)]


def test_a_job_moved_to_a_later_time_after_it_ran_waits_for_the_next_day(sched):
    ran = []
    jobs = {"brief": lambda at: ran.append(at) or "brief text"}
    at = lambda day, *clock: sched.tick(lambda t: True, jobs, now=datetime(2026, 12, day, *clock))
    at(14, 9, 0)
    sched.set_job("brief", at="10:00")
    assert sched.status(datetime(2026, 12, 14, 9, 30))["brief"]["next"] == "2026-12-15T10:00"  # what the chat says
    at(14, 10, 0)
    assert ran == [datetime(2026, 12, 14, 9, 0)]
    # moved before it ran that day: it runs at the new time, later or earlier
    sched.set_job("brief", at="11:00")
    assert sched.status(datetime(2026, 12, 15, 8, 0))["brief"]["next"] == "2026-12-15T11:00"
    at(15, 10, 0)
    at(15, 11, 0)
    sched.set_job("brief", at="08:00")
    at(15, 11, 5)
    at(16, 8, 0)
    assert ran[1:] == [datetime(2026, 12, 15, 11, 0), datetime(2026, 12, 16, 8, 0)]


def test_a_job_moved_after_midnight_doesnt_run_again_for_the_day_before(sched):
    ran = []
    at = lambda *when: sched.tick(lambda t: True, {"diary": lambda at: ran.append(at)}, now=datetime(2026, 12, *when))
    at(14, 23, 45)
    sched.set_job("diary", at="23:55")
    at(15, 0, 5)
    assert ran == [datetime(2026, 12, 14, 23, 45)]
    at(15, 23, 55)
    assert ran[1:] == [datetime(2026, 12, 15, 23, 55)]


def test_a_job_that_was_given_up_still_runs_at_a_new_time_that_day(sched):
    sent = []
    send = lambda t: sent.append(t) or True

    def broken(at):
        raise RuntimeError("disk full")

    for minute in (0, 10, 30, 60):
        sched.tick(send, {"brief": broken}, now=datetime(2026, 12, 14, 9, 0) + timedelta(minutes=minute))
    assert any("didn't work" in t for t in sent)
    sched.set_job("brief", at="12:00")
    assert sched.status(datetime(2026, 12, 14, 11, 0))["brief"]["next"] == "2026-12-14T12:00"
    for minute in (0, 1):
        sched.tick(send, {"brief": lambda at: "brief text"}, now=datetime(2026, 12, 14, 12, minute))
    assert sent.count("brief text") == 1


def test_job_times_change_and_turn_off(sched):
    assert sched.set_job("brief", at="8:00", days="mon, wed,fri") == {"at": "08:00", "days": "mon,wed,fri"}
    assert sched.jobs()["digest"] == {"at": "18:00", "days": "sun"}
    sched.set_job("digest", off=True)
    assert sched.jobs()["digest"]["off"] is True
    assert "digest" not in [n for n, _ in sched.jobs_due(datetime(2026, 12, 13, 19, 0))]
    with pytest.raises(FilingError):
        parse_days("someday")
    with pytest.raises(FilingError):
        sched.set_job("brief", at="25:00")


def test_the_brief_lists_today_and_what_is_coming_up(sched, tmp_path):
    store = sched.store
    pdf = tmp_path / "bill.pdf"
    pdf.write_bytes(b"%PDF")
    store.file_doc(str(pdf), "bills", "Electricity bill", due="2026-12-20")
    sched.remind("2026-12-13T15:00", "Dentist", now=NOW)
    text = brief.morning(store, sched, datetime(2026, 12, 13, 9, 0))
    assert text == "Good morning. Dentist 15:00.\n\n**Coming up**\n- Sun 20 Dec: Electricity bill due"
    empty = Store(tmp_path / "empty")
    empty.init()
    quiet = brief.morning(empty, Schedule(empty, ran_path=tmp_path / "t2.json"), datetime(2027, 6, 1, 9))
    assert quiet == "Good morning. Nothing on today."


def test_the_digest_sums_the_week(sched, tmp_path):
    store = sched.store
    img = tmp_path / "r.jpg"
    img.write_bytes(b"x")
    store.file_receipt(str(img), "Lidl", "2026-12-10", 20, category="groceries")
    store.file_receipt(str(img), "Shell", "2026-12-11", 40.5, category="fuel")
    store.file_receipt(str(img), "Old", "2026-11-01", 99, category="fuel")
    text = brief.digest(store, datetime(2026, 12, 13, 18, 0))
    assert text == "Your week: EUR 60.50 spent.\n\n- Mostly: fuel 40.50, groceries 20.00 (2 receipts)"


def test_every_day_is_in_exactly_one_digest_sunday_evening_too(sched):
    store = sched.store
    store.file_receipt("", "Lunch bar", "2026-12-13", 9, category="eating-out")
    first = brief.digest(store, datetime(2026, 12, 13, 18, 0))
    store.file_receipt("", "Example Bistro", "2026-12-13", 48.5, category="eating-out")  # that evening
    store.file_receipt("", "Example Grocer", "2026-12-19", 20, category="groceries")
    second = brief.digest(store, datetime(2026, 12, 20, 18, 0))
    assert first is None and second.startswith("Your week: EUR 77.50 spent.")
    third = brief.digest(store, datetime(2026, 12, 27, 18, 0))
    assert third is None


def test_a_digest_that_runs_after_midnight_counts_the_week_it_was_due_for(sched):
    from black_box import jobs

    store = sched.store
    store.file_receipt("", "Example Grocer", "2026-12-06", 12, category="groceries")  # the first of its seven days
    store.file_receipt("", "Example Garage", "2026-12-07", 30, category="transport")
    store.file_receipt("", "Example Bistro", "2026-12-13", 48.5, category="eating-out")  # for the next one
    sent = []
    jobs.tick(store.root, now=datetime(2026, 12, 14, 0, 30), send=lambda t, **k: sent.append(t) or True)
    [text] = [t for t in sent if t.startswith("Your week")]
    assert text.startswith("Your week: EUR 42.00 spent.")


def test_a_failing_job_doesnt_stop_the_others(sched):
    sent, ran = [], []

    def broken(at):
        raise RuntimeError("disk full")

    jobs = {"brief": lambda at: None, "digest": lambda at: None, "diary": broken,
            "profile": lambda at: None, "backup": lambda at: ran.append("backup")}
    sched.set_job("backup", at="23:00")
    send = lambda t: sent.append(t) or True
    sched.tick(send, jobs, now=datetime(2026, 12, 13, 23, 50))
    sched.tick(send, jobs, now=datetime(2026, 12, 13, 23, 51))
    assert ran == ["backup"]
    assert sent == []  # tried again first: test_tried_again.py


def test_monthly_on_the_31st_comes_back_on_the_31st(sched):
    sent = []
    send = lambda t: sent.append(t) or True
    sched.remind("2027-01-31T09:00", "Pay rent", repeat="monthly", now=NOW)
    when = []
    for month, day in ((1, 31), (2, 28), (3, 31), (4, 30), (5, 31)):
        sched.tick(send, {}, now=datetime(2027, month, day, 9, 0))
        when.append(sched.reminders()[0]["when"][:10])
    assert when == ["2027-02-28", "2027-03-31", "2027-04-30", "2027-05-31", "2027-06-30"]


def test_a_broken_reminders_file_is_never_overwritten(sched):
    sched.remind("2026-12-20", "one", now=NOW)
    path = sched.root / "reminders.json"
    path.write_text(path.read_text().rstrip().rstrip("]") + ",]")
    broken = path.read_text()
    with pytest.raises(FilingError, match="won't overwrite"):
        sched.remind("2026-12-21", "two", now=NOW)
    assert path.read_text() == broken


def test_a_broken_reminders_file_doesnt_stop_the_jobs(sched):
    (sched.root / "reminders.json").write_text("[{,]")
    sent, ran = [], []
    jobs = {"brief": lambda at: ran.append("brief") or None}
    send = lambda t: sent.append(t) or True
    sched.tick(send, jobs, now=datetime(2026, 12, 14, 9, 0))
    sched.tick(send, jobs, now=datetime(2026, 12, 14, 9, 1))
    assert ran == ["brief"]
    assert len([t for t in sent if "wrong with your reminders" in t]) == 1
    assert "Nothing on today" in brief.morning(sched.store, sched, datetime(2026, 12, 14, 9))  # still works


def test_a_reminder_cancelled_while_sending_stays_cancelled(sched):
    item = sched.remind("2026-12-13T09:30", "Call", now=NOW)

    def send(text):
        sched.cancel(item["id"])  # the owner cancels it from the chat while it is being sent
        return True

    sched.tick(send, {}, now=datetime(2026, 12, 13, 9, 30))
    stored = sched.reminders(include_done=True)[0]
    assert stored.get("cancelled") is True


def test_malformed_reminder_entries_dont_crash_the_tick_or_the_brief(sched):
    (sched.root / "reminders.json").write_text('[{"id": "a", "text": "x"}, "x", {"id": "b", "when": "soon"}]')
    ran, sent = [], []
    sched.tick(lambda t: sent.append(t) or True, {"brief": lambda at: ran.append(1)},
               now=datetime(2026, 12, 14, 9, 0))
    assert ran == [1] and any("wrong with your reminders" in t for t in sent)
    assert sched.reminders() == []
    assert "Nothing on today" in brief.morning(sched.store, sched, datetime(2026, 12, 14, 9))


def test_reminders_with_an_offset_or_an_unknown_repeat_are_skipped(sched):
    (sched.root / "reminders.json").write_text(
        '[{"id": "a", "text": "x", "when": "2026-12-13T09:00+01:00"},'
        ' {"id": "b", "text": "y", "when": "2026-12-13T09:00", "repeat": "fortnightly"}]')
    ran = []
    sched.tick(lambda t: True, {"brief": lambda at: ran.append(1)}, now=datetime(2026, 12, 14, 9, 0))
    assert ran == [1] and sched.reminders() == []


def test_a_reminder_with_a_negative_day_is_skipped(sched):
    (sched.root / "reminders.json").write_text(
        '[{"id": "a", "text": "x", "when": "2026-12-13T09:00", "repeat": "monthly", "day": -5},'
        ' {"id": "b", "text": "y", "when": "2026-12-20T09:00", "repeat": null}]')
    assert [r["id"] for r in sched.reminders()] == ["b"]


def test_the_evening_check_in_asks_again_only_without_a_reply(sched):
    store = sched.store
    jobs = {"checkin": lambda at: brief.checkin(at, at), "nudge": lambda at: brief.nudge(store, sched, at)}
    sent = []
    send = lambda t: sent.append(t) or True
    sched.tick(send, jobs, now=datetime(2026, 12, 13, 20, 0))
    assert sent == [brief.CHECKIN]
    sched.tick(send, jobs, now=datetime(2026, 12, 13, 22, 0))
    assert sent == [brief.CHECKIN, brief.NUDGE]  # no reply: asked again

    store.keep(text="Went to the beach, then thesis work.", when=datetime(2026, 12, 14, 20, 40))
    sent.clear()
    sched.tick(send, jobs, now=datetime(2026, 12, 14, 20, 0))
    sched.tick(send, jobs, now=datetime(2026, 12, 14, 22, 0))
    assert sent == [brief.CHECKIN]  # replied: left alone


def test_no_nudge_when_the_check_in_did_not_go_out(sched):
    sched.set_job("checkin", off=True)
    assert brief.nudge(sched.store, sched, datetime(2026, 12, 13, 22, 0)) is None
    store = sched.store
    store.keep(text="early note", when=datetime(2026, 12, 15, 19, 0))  # before the check-in: not a reply
    sched.mark_ran("checkin", datetime(2026, 12, 15, 20, 0))
    assert brief.nudge(store, sched, datetime(2026, 12, 15, 22, 0)) == brief.NUDGE
    assert brief.nudge(store, sched, datetime(2026, 12, 16, 7, 0)) is None  # caught up next morning: quiet
    assert brief.checkin(datetime(2026, 12, 15, 20, 0), datetime(2026, 12, 16, 7, 0)) is None


def test_not_tonight_skips_the_check_in_and_its_nudge_for_that_day_only(sched):
    now = datetime(2026, 12, 14, 18, 0)
    assert sched.skip("checkin", now.date(), now=now) == ["2026-12-14"]
    assert sched.jobs()["nudge"]["skip"] == ["2026-12-14"]
    names = lambda at: [n for n, _ in sched.jobs_due(at)]
    assert "checkin" not in names(datetime(2026, 12, 14, 20, 0))
    assert "nudge" not in names(datetime(2026, 12, 14, 22, 0))
    assert "checkin" not in names(datetime(2026, 12, 15, 1, 0))  # not caught up after midnight either
    assert "checkin" in names(datetime(2026, 12, 15, 20, 0))  # the next evening asks as usual
    sched.skip("checkin", now.date(), undo=True, now=now)
    assert "checkin" in names(datetime(2026, 12, 14, 20, 0))
    assert "skip" not in sched.jobs()["checkin"]  # nothing left behind once undone
    with pytest.raises(FilingError, match="has passed"):
        sched.skip("checkin", datetime(2026, 12, 13).date(), now=now)
    with pytest.raises(FilingError):
        sched.skip("lunch", now.date(), now=now)


def test_skips_survive_a_change_of_time_and_old_ones_are_dropped(sched):
    sched.skip("brief", datetime(2026, 12, 14).date(), now=datetime(2026, 12, 13, 12, 0))
    sched.set_job("brief", at="08:00")
    assert sched.jobs()["brief"]["skip"] == ["2026-12-14"]
    assert sched.skip("brief", datetime(2026, 12, 20).date(), now=datetime(2026, 12, 16, 12, 0)) == ["2026-12-20"]


def test_the_schedule_says_when_each_job_last_ran_and_runs_next(sched):
    sched.mark_ran("brief", datetime(2026, 12, 14, 9, 0))
    sched.mark_ran("diary", datetime(2026, 12, 13, 23, 45))
    sched.skip("checkin", datetime(2026, 12, 14).date(), now=datetime(2026, 12, 14, 12, 0))
    sched.set_job("profile", off=True)
    sched.set_job("backup", at="11:00")
    status = sched.status(datetime(2026, 12, 14, 12, 0))  # a Monday
    assert status["brief"]["last_ran"] == "2026-12-14T09:00" and status["brief"]["next"] == "2026-12-15T09:00"
    assert status["checkin"]["next"] == "2026-12-15T20:00" and status["checkin"]["skip"] == ["2026-12-14"]
    assert status["digest"]["next"] == "2026-12-20T18:00" and status["digest"]["last_ran"] is None
    assert status["profile"]["next"] is None
    assert status["backup"]["due_now"] is True and status["backup"]["next"] == "2026-12-14T11:00"  # runs next tick
    assert status["diary"]["next"] == "2026-12-14T23:45" and "due_now" not in status["diary"]
    assert "skip" not in sched.status(datetime(2026, 12, 15, 12, 0))["checkin"]  # a skipped day that has passed


def test_a_failed_commit_while_sending_reminders_doesnt_stop_the_jobs(sched, monkeypatch):
    sched.remind("2026-12-14T08:00", "Bins out", now=datetime(2026, 12, 13, 9, 0))

    def broken_commit(message):
        raise OSError("index.lock exists")

    monkeypatch.setattr(sched.store, "commit", broken_commit)
    sent, ran = [], []
    send = lambda t: sent.append(t) or True
    sched.tick(send, {"brief": lambda at: ran.append("brief") or None}, now=datetime(2026, 12, 14, 9, 0))
    assert ran == ["brief"] and any("wrong with your reminders" in t for t in sent)


@pytest.mark.parametrize("schedule, ticks", [
    ("[1, 2]", '{"brief": 5}'),
    ('{"brief": "09:00", "digest": {"at": 18, "days": ["sun"], "skip": 3}}', '{"brief": []}'),
    ('{"brief": {"days": 7, "skip": [1, "2026-12-20"]}}', '{"brief": {"x": 1}, "backup": null}'),
])
def test_odd_values_in_schedule_or_tick_json_dont_stop_the_jobs(sched, schedule, ticks):
    (sched.root / "schedule.json").write_text(schedule)
    sched.ran_path.write_text(ticks)
    ran = []
    sched.tick(lambda t: True, {"brief": lambda at: ran.append("brief") or None}, now=datetime(2026, 12, 14, 9, 5))
    assert ran == ["brief"]
    assert sched.last_ran("brief") == datetime(2026, 12, 14, 9, 0) and sched.last_sent("brief") is None
    assert sched.status(datetime(2026, 12, 14, 9, 6))["brief"]["last_ran"] == "2026-12-14T09:00"


def test_one_job_that_cant_be_recorded_doesnt_stop_the_others(sched, monkeypatch):
    ran = []
    real = sched.mark_ran

    def mark(job, at, sent=None):
        if job == "brief":
            raise OSError("disk full")
        real(job, at, sent)

    monkeypatch.setattr(sched, "mark_ran", mark)
    sched.set_job("backup", at="09:00")
    sched.tick(lambda t: True, {"brief": lambda at: ran.append("brief") or None,
                                "backup": lambda at: ran.append("backup") or None}, now=datetime(2026, 12, 14, 9, 5))
    assert ran == ["brief", "backup"] and sched.last_ran("backup") == datetime(2026, 12, 14, 9, 0)


def test_a_schedule_file_of_the_wrong_shape_is_never_overwritten(sched):
    (sched.root / "schedule.json").write_text("[1, 2]")
    with pytest.raises(FilingError):
        sched.set_job("brief", at="08:00")
    assert (sched.root / "schedule.json").read_text() == "[1, 2]"


def test_a_reply_before_a_late_check_in_went_out_is_not_a_reply(sched):
    store = sched.store
    store.keep(text="note from the afternoon", when=datetime(2026, 12, 15, 20, 30))
    sched.mark_ran("checkin", datetime(2026, 12, 15, 20, 0), sent=datetime(2026, 12, 15, 21, 10))  # woke at 21:10
    assert brief.nudge(store, sched, datetime(2026, 12, 15, 22, 15)) == brief.NUDGE
    store.keep(text="a real reply", when=datetime(2026, 12, 15, 21, 30))
    assert brief.nudge(store, sched, datetime(2026, 12, 15, 22, 16)) is None


def test_a_brief_with_nothing_today_but_something_coming_says_so(sched, tmp_path):
    pdf = tmp_path / "bill.pdf"
    pdf.write_bytes(b"%PDF")
    sched.store.file_doc(str(pdf), "bills", "Electricity bill", due="2026-12-20")
    text = brief.morning(sched.store, sched, datetime(2026, 12, 13, 9, 0))
    assert text.endswith("Nothing on today.\n\n**Coming up**\n- Sun 20 Dec: Electricity bill due")


def test_a_morning_brief_more_than_three_hours_late_waits_for_tomorrow(sched):
    ran = []
    jobs = {"brief": lambda at: ran.append(at) or None}
    sched.tick(lambda t: True, jobs, now=datetime(2026, 12, 14, 20, 59))
    assert ran == []
    sched.tick(lambda t: True, jobs, now=datetime(2026, 12, 15, 11, 59))
    assert ran == [datetime(2026, 12, 15, 9, 0)]


def test_a_job_added_in_an_update_starts_from_its_next_time(sched):
    # the computer has run the tick for weeks, but the house report is new: its Sunday 18:00 has passed
    sched.ran_path.write_text('{"brief": "2026-12-20T09:00", "diary": "2026-12-19T23:45"}')
    ran = []
    jobs = {"house": lambda at: ran.append(at) or None}
    sched.tick(lambda t: True, jobs, now=datetime(2026, 12, 20, 23, 2))
    assert ran == []  # not at once, for a time before it existed
    assert sched.status(datetime(2026, 12, 20, 23, 3))["house"]["next"] == "2026-12-27T18:00"
    sched.tick(lambda t: True, jobs, now=datetime(2026, 12, 27, 18, 0))
    assert ran == [datetime(2026, 12, 27, 18, 0)]


def test_a_new_install_runs_a_job_due_that_minute_but_nothing_from_before(sched):
    sched.ran_path.unlink()
    ran = []
    jobs = {name: (lambda name: lambda at: ran.append(name) or None)(name) for name in ("brief", "diary", "backup")}
    sched.tick(lambda t: True, jobs, now=datetime(2026, 12, 14, 9, 0))
    assert ran == ["brief"]  # not yesterday's diary or last night's backup


# asked again until it is done

def ticks(sched, *times):
    sent = []
    for at in times:
        sched.tick(lambda t: sent.append((at, t)) or True, {}, at)
    return sent


def test_something_to_do_is_asked_again_each_day_until_it_is_done(sched):
    item = sched.remind("2026-12-13T11:00", "Set up 2FA", now=NOW, until_done=True)
    first = datetime(2026, 12, 13, 11, 0)
    days = [first + timedelta(days=n) for n in range(3)]
    sent = ticks(sched, first, first + timedelta(minutes=1), first + timedelta(hours=9), *days[1:])
    assert [at for at, _ in sent] == days
    assert sent[0][1] == "⏰ Set up 2FA"
    assert sent[1][1] == "⏰ Still to do (since Sun 13 Dec): Set up 2FA\nDone, later, or stop asking?"
    sched.finish(item["id"], days[2])
    assert ticks(sched, days[2] + timedelta(days=1)) == [] and sched.reminders() == []
    with pytest.raises(FilingError):
        sched.finish(item["id"])


def test_after_a_week_it_is_asked_weekly_and_one_missed_isnt_made_up_for(sched):
    sched.remind("2026-12-13T11:00", "Set up 2FA", now=NOW, until_done=True)
    first = datetime(2026, 12, 13, 11, 0)
    assert len(ticks(sched, *(first + timedelta(days=n) for n in range(22)))) == 8 + 2
    [item] = sched.reminders()
    away = datetime.fromisoformat(item["when"]) + timedelta(days=30)  # the computer was off
    assert len(ticks(sched, away, away + timedelta(minutes=1))) == 1


def test_one_set_for_the_night_is_asked_again_in_the_morning_and_later_moves_it(sched):
    item = sched.remind("2026-12-13T23:30", "Lock the shed", now=NOW, until_done=True)
    assert len(ticks(sched, datetime(2026, 12, 13, 23, 30))) == 1
    assert sched.reminders()[0]["when"] == "2026-12-14T10:00"
    sched.change(item["id"], "2026-12-14T18:00", now=datetime(2026, 12, 14, 10, 1))
    assert ticks(sched, datetime(2026, 12, 14, 12, 0)) == []
    assert "Still to do" in ticks(sched, datetime(2026, 12, 14, 18, 0))[0][1]
    sched.cancel(item["id"])
    assert ticks(sched, datetime(2026, 12, 15, 18, 0)) == []


def test_an_appointment_and_a_repeating_one_are_as_before(sched):
    sched.remind("2026-12-13T11:00", "Dentist at 12", now=NOW)
    pills = sched.remind("2026-12-13T11:00", "Pills", repeat="daily", now=NOW, until_done=True)
    assert "until_done" not in pills
    ticks(sched, datetime(2026, 12, 13, 11, 0))
    assert [r["text"] for r in sched.reminders()] == ["Pills"]
    with pytest.raises(FilingError, match="repeats"):
        sched.finish(pills["id"])


def test_one_that_couldnt_be_sent_isnt_counted_as_asked(sched):
    sched.remind("2026-12-13T11:00", "Set up 2FA", now=NOW, until_done=True)
    sched.tick(lambda t: False, {}, datetime(2026, 12, 13, 11, 0))
    assert ticks(sched, datetime(2026, 12, 13, 11, 1))[0][1] == "⏰ Set up 2FA"
