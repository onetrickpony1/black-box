"""The caretaker: problems with the computer are told once, again after a day, and when they clear; a wrong-number
outage is told when messages get through again; the Sunday house report sums the week up."""

import io
import json
import os
import urllib.error
from datetime import datetime, timedelta

import pytest

from black_box import caretaker, jobs
from black_box.schedule import JOBS, Schedule
from black_box.senses import machine
from black_box.store import Store

NOW = datetime(2026, 12, 21, 12, 0)


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return store, Schedule(store, ran_path=tmp_path / "tick.json")


class Phone:
    def __init__(self):
        self.sent, self.up = [], True

    def __call__(self, text):
        if self.up:
            self.sent.append(text)
        return self.up


def look(box, now, phone, force=True):
    store, sched = box
    return caretaker.look(store, sched, now, phone, force=force)


def run(unit, start, failed=False, said=""):
    rows = [{"__REALTIME_TIMESTAMP": str(int(start.timestamp() * 1e6)), "MESSAGE_ID": machine.STARTING,
             "MESSAGE": f"Starting {unit}", "SYSLOG_IDENTIFIER": "systemd"}]
    if said:
        rows.append({"__REALTIME_TIMESTAMP": str(int((start + timedelta(seconds=1)).timestamp() * 1e6)),
                     "MESSAGE": said, "SYSLOG_IDENTIFIER": "job"})
    rows.append({"__REALTIME_TIMESTAMP": str(int((start + timedelta(seconds=2)).timestamp() * 1e6)),
                 "MESSAGE_ID": machine.FINISHED, "JOB_RESULT": "failed" if failed else "done",
                 "MESSAGE": "Finished", "SYSLOG_IDENTIFIER": "systemd"})
    return "\n".join(json.dumps(r) for r in rows)


def test_low_disk_is_told_once_reminded_after_a_day_and_cleared(box, healthy_computer):
    phone = Phone()
    healthy_computer.free = 9 * 10**9
    assert look(box, NOW, phone) == ["told disk:/"]
    assert phone.sent == ["⚠️ The computer's disk is almost full: 9.0 GB free (1%). Once it is full, nothing new can be "
                          "saved. Old downloads, caches or recordings can go."]
    look(box, NOW + timedelta(hours=23), phone)
    assert len(phone.sent) == 1
    look(box, NOW + timedelta(hours=24), phone)
    assert phone.sent[-1].startswith("⚠️ Still not fixed: The computer's disk is almost full: 9.0 GB")
    look(box, NOW + timedelta(hours=72), phone)
    assert len(phone.sent) == 2  # one reminder, not one a day
    healthy_computer.free = 400 * 10**9
    look(box, NOW + timedelta(hours=73), phone)
    assert phone.sent[-1] == "✅ All fine again: space on the computer's disk."


def test_a_big_disk_is_low_only_under_15_gb_and_a_small_one_under_ten_percent(box, healthy_computer):
    phone = Phone()
    healthy_computer.free, healthy_computer.total = 90 * 10**9, 1000 * 10**9  # 9%, but 90 GB is plenty
    look(box, NOW, phone)
    assert not phone.sent
    healthy_computer.free, healthy_computer.total = 9 * 10**9, 100 * 10**9  # a small disk: 9% is low
    look(box, NOW + timedelta(minutes=10), phone)
    assert "9.0 GB free (9%)" in phone.sent[0]


def test_the_caretaker_looks_every_five_minutes(box, healthy_computer):
    phone = Phone()
    look(box, NOW, phone, force=False)
    healthy_computer.free = 1
    assert look(box, NOW + timedelta(minutes=4), phone, force=False) == []
    assert look(box, NOW + timedelta(minutes=5), phone, force=False) == ["told disk:/"]


def test_a_failed_timer_run_is_told_at_once_and_cleared_by_a_good_run(box, healthy_computer):
    phone = Phone()
    healthy_computer.units = ["photo-sync.service"]
    healthy_computer.journals = {"photo-sync.service": run("photo-sync", NOW - timedelta(minutes=3), True,
                                                           "rsync: connection refused")}
    look(box, NOW, phone)
    assert phone.sent == ["⚠️ The scheduled job photo-sync failed at Mon 21 Dec 11:57: rsync: connection refused. It runs "
                          "again at its next time, and I'll say so when it works."]
    healthy_computer.journals = {}  # no runs since: still broken, not told again
    look(box, NOW + timedelta(minutes=5), phone)
    assert len(phone.sent) == 1
    healthy_computer.journals = {"photo-sync.service": run("photo-sync", NOW + timedelta(minutes=8))}
    look(box, NOW + timedelta(minutes=10), phone)
    assert phone.sent[-1] == "✅ All fine again: photo-sync."


def test_the_tick_reading_its_own_running_run_still_sees_the_last_failure(box, healthy_computer):
    phone = Phone()
    healthy_computer.units = ["black-box-tick.service"]
    still_running = json.dumps({"__REALTIME_TIMESTAMP": str(int(NOW.timestamp() * 1e6)),
                                "MESSAGE_ID": machine.STARTING, "SYSLOG_IDENTIFIER": "systemd"})
    healthy_computer.journals = {"black-box-tick.service": "\n".join([
        run("black-box-tick", NOW - timedelta(minutes=2), True), run("black-box-tick", NOW - timedelta(minutes=1), True),
        still_running])}
    look(box, NOW, phone)
    assert phone.sent[0].startswith("⚠️ My own work every minute has failed twice in a row, since Mon 21 Dec 11:58.")


def test_a_crashed_presence_watcher_is_told_but_one_simply_not_running_is_not(box, healthy_computer):
    phone = Phone()
    healthy_computer.states[caretaker.PRESENCE] = "inactive"  # no desktop session: fine
    look(box, NOW, phone)
    assert phone.sent == []
    healthy_computer.states[caretaker.PRESENCE] = "failed"
    look(box, NOW + timedelta(minutes=5), phone)
    assert "when you're at the computer" in phone.sent[0] and "journalctl" not in phone.sent[0]


@pytest.fixture
def calendars(monkeypatch):
    """Gives look(now, answer): the caretaker looks, and each iCal address answers with that text or HTTP error."""
    from black_box import calendar

    gives = {}

    def answer(url, timeout):
        if isinstance(gives["now"], int):
            raise urllib.error.HTTPError(url, gives["now"], "no", {}, None)
        return io.BytesIO(gives["now"])

    monkeypatch.setattr(calendar.urllib.request, "urlopen", answer)

    def at(box, now, phone, what):
        gives["now"] = what
        monkeypatch.setattr(calendar.time, "time", lambda: now.timestamp())
        return look(box, now, phone)

    return at


def addresses(*urls):
    file = caretaker._path().parent / "config.toml"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"calendar_ics = {json.dumps(urls)}\n")
    return urls


def test_an_ical_address_that_stopped_working_is_told_once_and_cleared(box, calendars):
    from black_box import calendar

    phone = Phone()
    [url] = addresses("https://calendar.example/private-abc123/basic.ics")
    calendars(box, NOW, phone, 404)
    calendar._fetch(url)  # the brief asked, and got nothing
    for minutes in range(5, 23 * 60, 5):
        calendars(box, NOW + timedelta(minutes=minutes), phone, 404)
    assert phone.sent == [
        "⚠️ I can't read your calendar: its iCal address doesn't exist any more. What is in it is missing from everything I "
        "tell you. Copy the address again from the calendar's own settings and put it in calendar_ics in my settings file "
        "(config.toml) at the computer."]
    for hours in range(24, 96, 6):  # NOW is noon, so some of these are at night
        calendars(box, NOW + timedelta(hours=hours), phone, 404)
    assert len(phone.sent) == 2 and phone.sent[1].startswith("⚠️ Still not fixed: I can't read your calendar")
    good = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
    calendars(box, NOW + timedelta(hours=98), phone, good)
    assert phone.sent[2:] == ["✅ All fine again: reading your calendar."]
    assert "abc123" not in caretaker._path().read_text() + "".join(phone.sent)


def test_a_broken_ical_address_says_which_calendar_and_waits_for_the_day(box, calendars):
    from black_box import calendar

    phone = Phone()
    _, second = addresses("https://calendar.example/one.ics", "https://calendar.example/two.ics")
    calendars(box, NOW, phone, b"BEGIN:VCALENDAR\r\nX-WR-CALNAME:Choir\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
    calendar._fetch(second)
    os.utime(calendar._copy(second), (NOW.timestamp(), NOW.timestamp()))
    calendars(box, NOW + timedelta(hours=11), phone, b"<title>Sign in</title>")
    calendar._fetch(second)  # at 23:00
    calendars(box, NOW + timedelta(hours=13), phone, b"<title>Sign in</title>")
    assert phone.sent == []
    calendars(box, NOW + timedelta(hours=21), phone, b"<title>Sign in</title>")
    assert phone.sent == [
        '⚠️ I can\'t read your calendar "Choir": its iCal address gives something that isn\'t a calendar, such as a sign-in '
        "page. I use the copy from Mon 21 Dec 12:00 for a week at most, so what has changed since then is missing. Copy the "
        "address again from the calendar's own settings and put it in calendar_ics in my settings file (config.toml) at the "
        "computer."]


def test_mail_not_read_for_hours_is_told(box, monkeypatch):
    from black_box import mail

    monkeypatch.setattr(mail, "load_accounts", lambda: [mail.Account("me@example.com", "pw", "me")])
    state = {"accounts": {"me@example.com": {"checked": "2026-12-21T08:00:00", "ok": False,
                                             "error": "imap.gmail.com couldn't be reached (gaierror)"}}, "reported": {}}
    monkeypatch.setattr(mail, "read_state", lambda: state)
    phone = Phone()
    look(box, NOW, phone)
    assert phone.sent == ["⚠️ I haven't been able to read the mail to me since Mon 21 Dec 08:00: the computer can't reach "
                          "Gmail. Look there yourself for now. I keep trying, and nothing gets lost."]
    state["accounts"]["me@example.com"] = {"checked": "2026-12-21T12:04:00", "ok": True}
    look(box, NOW + timedelta(minutes=5), phone)
    assert phone.sent[-1] == "✅ All fine again: mail to me."


def config(tmp_path, backup_dir):
    path = tmp_path / "config" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'backup_dir = "{backup_dir}"\n')


def backed_up(tmp_path, **what):
    (tmp_path / "config" / "backup.json").write_text(json.dumps(what))


def test_no_backup_for_two_days_is_told_without_looking_in_the_folder(box, tmp_path):
    config(tmp_path, tmp_path / "a share that is asleep")
    phone = Phone()
    look(box, NOW, phone)
    assert phone.sent == []  # it hasn't had its first night yet
    backed_up(tmp_path, at="2026-12-20T03:00:00", failed="The backup folder isn't there.", failed_at="2026-12-21T03:00:00")
    look(box, datetime(2026, 12, 21, 9), phone)
    assert phone.sent == []  # one missed night
    backed_up(tmp_path, at="2026-12-18T03:00:00", failed="The backup folder isn't there.", failed_at="2026-12-21T03:00:00")
    look(box, datetime(2026, 12, 21, 12), phone)
    assert phone.sent == ["⚠️ No backup since Fri 18 Dec 03:00. The folder they go to can't be reached: the disk or "
                          "computer it is on may be off. Everything is still on this computer, and I try again every night."]


def test_a_first_backup_that_fails_is_told_and_no_backup_dir_is_quiet(box, tmp_path):
    phone = Phone()
    (tmp_path / "config").mkdir(exist_ok=True)
    backed_up(tmp_path, failed="The backup folder isn't there.")
    look(box, NOW, phone)
    assert phone.sent == []  # backups are off
    config(tmp_path, tmp_path / "gone")
    look(box, NOW + timedelta(hours=1), phone)
    assert phone.sent[0].startswith("⚠️ No backup yet. The folder they go to can't be reached")


def test_wrong_number_down_is_noted_and_told_when_messages_get_through(box, healthy_computer):
    phone = Phone()
    healthy_computer.states[caretaker.WRONG_NUMBER] = "inactive"
    healthy_computer.free = 1
    assert look(box, NOW, phone) == []  # nothing can arrive: nothing tried
    healthy_computer.states[caretaker.WRONG_NUMBER] = "active"
    phone.up = False
    look(box, NOW + timedelta(minutes=30), phone)
    phone.up = True
    look(box, NOW + timedelta(hours=1), phone)
    assert phone.sent[0] == ("ℹ️ This chat was down from Mon 21 Dec 12:00 to 12:30, so what I had to say then came late "
                             "or not at all. If you wrote something and got no answer, send it again.")
    assert phone.sent[1].startswith("⚠️ The computer's disk is almost full: 0.0 GB free")


def test_a_failed_send_from_the_tick_counts_as_an_outage(box, healthy_computer):
    store, _ = box
    phone = Phone()
    phone.up = False
    courier = caretaker.Courier(phone, store.root, lambda: NOW)
    assert courier("⏰ one") is False
    later = caretaker.Courier(phone, store.root, lambda: NOW + timedelta(hours=2))
    phone.up = True
    assert later("⏰ two") is True
    assert phone.sent[0] == "⏰ two" and phone.sent[1].startswith("ℹ️ This chat was down around Mon 21 Dec 12:00, so")
    later("⏰ three")
    assert phone.sent[2:] == ["⏰ three"]


def test_a_short_blip_is_not_worth_a_message(box):
    store, _ = box
    phone = Phone()
    phone.up = False
    caretaker.Courier(phone, store.root, lambda: NOW)("x")
    phone.up = True
    caretaker.Courier(phone, store.root, lambda: NOW + timedelta(minutes=2))("y")
    assert phone.sent == ["y"]


def test_the_house_report(box, healthy_computer, tmp_path):
    store, sched = box
    healthy_computer.units = ["photo-sync.service", "notes-backup.service", "black-box-tick.service"]
    week = NOW - timedelta(days=2)
    healthy_computer.journals = {
        "photo-sync.service": run("photo-sync", week) + "\n" + run("photo-sync", week + timedelta(hours=1), True),
        "notes-backup.service": run("notes-backup", week),
    }
    healthy_computer.pending = 12
    text = caretaker.house_report(store, sched, NOW)
    assert text.splitlines() == [
        "🏠 House report: all is well.",
        "- The computer has been on for 3 days",
        "- Disk: 500 GB free (50%)",
        "- Scheduled jobs: 1 fine; photo-sync failed 1 of 2 times",
        "- Backups are off",
        "- 12 updates waiting",
    ]
    healthy_computer.free = 9 * 10**9
    look(box, NOW, Phone())
    assert caretaker.house_report(store, sched, NOW).splitlines()[:2] == [
        "🏠 House report: 1 thing to put right.", "- Not right: space on the computer's disk"]


def test_the_house_report_is_a_sunday_job_on_the_owners_clock(box):
    _, sched = box
    assert JOBS["house"] == {"at": "18:00", "days": "sun"}
    assert dict(sched.jobs_due(datetime(2026, 12, 20, 18, 0))).get("house") == datetime(2026, 12, 20, 18, 0)


def test_the_tick_runs_the_caretaker(box, healthy_computer):
    store, _ = box
    healthy_computer.free = 1
    sent = []
    done = jobs.tick(store.root, now=datetime(2026, 12, 21, 7, 0), send=lambda t: sent.append(t) or True)
    assert "told disk:/" in done and any(t.startswith("⚠️ The computer's disk") for t in sent)


def test_mail_unread_through_a_nights_sleep_is_given_time_to_catch_up_after_waking(box, monkeypatch, healthy_computer):
    from black_box import mail

    monkeypatch.setattr(mail, "load_accounts", lambda: [mail.Account("me@example.com", "pw", "me")])
    state = {"accounts": {"me@example.com": {"checked": "2026-12-21T00:30:00", "ok": True}}, "reported": {}}
    monkeypatch.setattr(mail, "read_state", lambda: state)
    phone = Phone()
    look(box, NOW.replace(hour=0, minute=30), phone, force=False)  # then the computer slept until noon
    look(box, NOW, phone, force=False)  # the Wi-Fi isn't back yet, so the first poll after waking failed
    assert phone.sent == []
    state["accounts"]["me@example.com"] = {"checked": "2026-12-21T12:05:00", "ok": True}
    look(box, NOW + timedelta(minutes=5), phone, force=False)
    assert phone.sent == []
    state["accounts"]["me@example.com"] = {"checked": "2026-12-21T12:05:00", "ok": False, "error": "no network"}
    for minutes in range(10, 191, 5):  # unread for three hours while awake: told
        look(box, NOW + timedelta(minutes=minutes), phone, force=False)
    assert phone.sent and "able to read the mail to me" in phone.sent[0]


def test_the_house_report_names_every_mail_account_that_failed(box, healthy_computer, monkeypatch):
    from black_box import mail

    store, sched = box
    error = "TimeoutError: the server didn't answer in time " * 3
    monkeypatch.setattr(mail, "load_accounts", lambda: [mail.Account("me@example.com", "pw", "me")])
    monkeypatch.setattr(mail, "status", lambda now: [(False, f"Mail {a}@example.com: {error} (last read 2 h ago)")
                                                     for a in ("home", "work", "uni")])
    text = caretaker.house_report(store, sched, NOW)
    assert all(f"{a}@example.com" in text for a in ("home", "work", "uni")) and text.count("last read") == 3


def test_a_job_that_runs_all_the_time_is_told_only_when_it_fails_twice_in_a_row(box, healthy_computer):
    phone = Phone()
    unit = "feed-check.service"
    healthy_computer.units = [unit]

    def at(minutes, *failed):
        healthy_computer.journals = {unit: "\n".join(run("feed-check", NOW + timedelta(minutes=minutes - 2 + i), bad, "no answer")
                                                     for i, bad in enumerate(failed))}
        look(box, NOW + timedelta(minutes=minutes), phone)

    at(0, False)
    at(5, True)
    at(10, False)
    assert phone.sent == []  # one missed run put itself right: neither a warning nor an "all fine again"
    at(15, True)
    at(15, True)  # the same run, read again
    assert phone.sent == []
    at(20, True, True)
    assert phone.sent == ["⚠️ The scheduled job feed-check has failed 3 times in a row, since Mon 21 Dec 12:13: no answer. "
                          "It runs again at its next time, and I'll say so when it works."]
    at(25, False)
    assert phone.sent[1:] == ["✅ All fine again: feed-check."]


def test_several_things_at_once_are_one_message(box, healthy_computer):
    phone = Phone()
    healthy_computer.free = 9 * 10**9
    healthy_computer.states[caretaker.PRESENCE] = "failed"
    assert look(box, NOW, phone) == ["told disk:/", "told presence"]
    assert len(phone.sent) == 1 and phone.sent[0].startswith("⚠️ 2 things are wrong at home:\n- The computer's disk")
    look(box, NOW + timedelta(days=1), phone)
    assert len(phone.sent) == 2 and phone.sent[1].startswith("⚠️ Still not fixed:\n- ")


def test_a_disk_hovering_at_the_limit_is_not_told_again_and_again(box, healthy_computer):
    phone = Phone()
    for i, free in enumerate((14.9, 15.1, 14.9, 15.1, 17.9)):
        healthy_computer.free = free * 10**9
        look(box, NOW + timedelta(minutes=5 * i), phone)
    assert len(phone.sent) == 1
    healthy_computer.free = 19 * 10**9
    look(box, NOW + timedelta(hours=1), phone)
    assert phone.sent[1:] == ["✅ All fine again: space on the computer's disk."]


def test_a_mistake_in_the_settings_is_told_and_the_rest_is_still_looked_at(box, healthy_computer, tmp_path):
    phone = Phone()
    path = tmp_path / "config" / "config.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text('diary_model = "sonnet"\nbackup_dir = oops\n')
    healthy_computer.free = 9 * 10**9
    look(box, NOW, phone)
    assert "My settings file (config.toml) has a mistake in it, on line 2" in phone.sent[0] and "disk" in phone.sent[0]
    caretaker.house_report(*box, NOW)
    path.write_text("backup_dir = 5\n")
    look(box, NOW + timedelta(days=1), phone)
    assert "backup_dir should be text in quotes" in phone.sent[1]


def test_an_error_only_a_programmer_reads_stays_out_of_the_message(box, monkeypatch):
    from black_box import mail

    monkeypatch.setattr(mail, "load_accounts", lambda: [mail.Account("me@example.com", "pw", "me")])
    monkeypatch.setattr(mail, "read_state", lambda: {"reported": {}, "accounts": {"me@example.com": {
        "checked": "2026-12-21T08:00:00", "ok": False, "error": "error: command SELECT illegal in state LOGOUT"}}})
    phone = Phone()
    look(box, NOW, phone)
    assert len(phone.sent) == 1 and "since Mon 21 Dec 08:00. Look there" in phone.sent[0]
