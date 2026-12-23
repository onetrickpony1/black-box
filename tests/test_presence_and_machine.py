"""Presence (when you were at the computer) and the machine sense (what it did on its own) feed the journal, and
neither the calendar nor scheduled jobs pass for you."""

import json
from datetime import date, datetime, timedelta

from black_box import diarist, presence
from black_box.senses import Event, machine
from black_box.senses import presence as presence_sense

DAY = date(2026, 12, 18)


def test_presence_turns_the_log_into_spans_within_the_day(tmp_path):
    log = tmp_path / "presence.jsonl"
    for when, state in [("2026-12-17T23:30:00", "active"), ("2026-12-18T00:20:00", "away"),
                        ("2026-12-18T09:00:00", "active"), ("2026-12-18T09:00:30", "away"),  # under a minute
                        ("2026-12-18T09:05:00", "active"), ("2026-12-18T09:05:00", "active"),
                        ("2026-12-18T11:40:00", "stop"), ("2026-12-18T23:50:00", "active"),
                        ("2026-12-19T00:30:00", "away")]:
        presence.record(state, datetime.fromisoformat(when), log)
    log.write_text(log.read_text() + "not json\n")
    spans = [(e.time.strftime("%H:%M"), e.data["until"][11:16]) for e in presence_sense.collect(DAY, tmp_path, log)]
    assert spans == [("00:00", "00:20"), ("09:05", "11:40"), ("23:50", "00:00")]


def _spans(day, log, **now):
    return [(f"{e.time:%H:%M}", e.data["until"][11:16]) for e in presence_sense.collect(day, log.parent, log, **now)]


def test_a_crash_or_power_cut_doesnt_make_you_there_until_midnight_nor_on_the_days_it_was_off(tmp_path):
    log = tmp_path / "presence.jsonl"
    for when, state in [("2026-12-14T09:00:00", "active"), ("2026-12-14T12:00:00", "away"),
                        ("2026-12-14T14:00:00", "active"),  # the power goes, and comes back three days later
                        ("2026-12-17T09:00:00", "active"), ("2026-12-17T10:00:00", "stop")]:
        presence.record(state, datetime.fromisoformat(when), log)
    assert _spans(date(2026, 12, 14), log) == [("09:00", "12:00")]
    assert _spans(date(2026, 12, 15), log) == [] and _spans(date(2026, 12, 16), log) == []
    assert _spans(date(2026, 12, 17), log) == [("09:00", "10:00")]


def test_with_nothing_after_it_only_today_can_still_be_going_on(tmp_path, monkeypatch):
    log = tmp_path / "presence.jsonl"
    presence.record("active", datetime(2026, 12, 18, 20, 0), log)
    monkeypatch.setattr(presence_sense, "_started", lambda now: datetime(2026, 12, 18, 8, 0))
    assert _spans(DAY, log, now=datetime(2026, 12, 18, 23, 45)) == [("20:00", "23:45")]  # the journal's usual time
    monkeypatch.setattr(presence_sense, "_started", lambda now: None)  # a computer that can't tell
    assert _spans(DAY, log, now=datetime(2026, 12, 18, 23, 45)) == [("20:00", "23:45")]
    # off at 20:10 and on again at 22:00 with nobody logged in, so the watcher hasn't written a line
    monkeypatch.setattr(presence_sense, "_started", lambda now: datetime(2026, 12, 18, 22, 0))
    assert _spans(DAY, log, now=datetime(2026, 12, 18, 23, 45)) == []
    assert _spans(DAY, log, now=datetime(2026, 12, 20, 9, 0)) == [] and _spans(date(2026, 12, 19), log) == []  # nor on later days


def test_after_a_crash_you_were_there_until_the_last_time_the_watcher_said_so(tmp_path, monkeypatch):
    log = tmp_path / "presence.jsonl"
    for when, state in [("2026-12-18T14:00:00", "active"), ("2026-12-18T14:10:00", "here"),
                        ("2026-12-18T16:20:00", "here")]:
        presence.record(state, datetime.fromisoformat(when), log)
    monkeypatch.setattr(presence_sense, "_started", lambda now: datetime(2026, 12, 18, 8, 0))
    assert _spans(DAY, log, now=datetime(2026, 12, 18, 16, 27)) == [("14:00", "16:27")]  # going on
    assert _spans(DAY, log, now=datetime(2026, 12, 18, 23, 45)) == [("14:00", "16:20")]  # it was asleep since
    assert _spans(DAY, log, now=datetime(2026, 12, 20, 9, 0)) == [("14:00", "16:20")]
    presence.record("active", datetime(2026, 12, 20, 9, 0), log)
    assert _spans(DAY, log) == [("14:00", "16:20")] and _spans(date(2026, 12, 19), log) == []


def test_working_on_past_midnight_is_the_whole_evening_before_you_ever_go_away(tmp_path, monkeypatch):
    monkeypatch.setattr(presence_sense, "_started", lambda now: None)  # not since when this very computer has been on
    log = tmp_path / "presence.jsonl"
    for when, state in [("2026-12-18T22:00:00", "active"), ("2026-12-18T23:55:00", "here"), ("2026-12-19T00:05:00", "here")]:
        presence.record(state, datetime.fromisoformat(when), log)
    assert _spans(DAY, log, now=datetime(2026, 12, 19, 0, 10)) == [("22:00", "00:00")]
    assert _spans(date(2026, 12, 19), log, now=datetime(2026, 12, 19, 0, 10)) == [("00:00", "00:10")]


def test_the_wayland_wire_format():
    msg = presence.message(2, 0, 7, "wl_seat", 1, 4)
    assert msg[:8] == (2).to_bytes(4, "little") + ((8 + 4 + 12 + 4 + 4) << 16).to_bytes(4, "little")
    assert presence.read_string(msg[8:], 4) == ("wl_seat", 16)


def _journal(rows):
    return "\n".join(json.dumps(r) for r in rows)


def _at(hh, mm, ss=0):
    return str(int(datetime(2026, 12, 18, hh, mm, ss).timestamp() * 1e6))


def test_machine_reads_runs_and_what_they_said():
    text = _journal([
        {"__REALTIME_TIMESTAMP": _at(18, 18), "MESSAGE_ID": machine.STARTING, "SYSLOG_IDENTIFIER": "systemd",
         "MESSAGE": "Starting"},
        {"__REALTIME_TIMESTAMP": _at(18, 22, 28), "SYSLOG_IDENTIFIER": "radio-watch", "MESSAGE": "4 new episodes"},
        {"__REALTIME_TIMESTAMP": _at(18, 22, 28), "MESSAGE_ID": machine.FINISHED, "SYSLOG_IDENTIFIER": "systemd",
         "JOB_RESULT": "done", "MESSAGE": "Finished"},
        {"__REALTIME_TIMESTAMP": _at(19, 0), "MESSAGE_ID": machine.STARTING, "SYSLOG_IDENTIFIER": "systemd"},
        {"__REALTIME_TIMESTAMP": _at(19, 1), "MESSAGE_ID": machine.FAILED, "SYSLOG_IDENTIFIER": "systemd",
         "JOB_RESULT": "failed"},
    ])
    events = machine.collect(DAY, None, journal=lambda unit: text, units=["radio-watch.service"])
    assert [e.text for e in events] == ["radio-watch ran: 4 new episodes", "radio-watch ran and failed"]
    assert events[0].data["until"] == "2026-12-18T18:22:28" and events[1].data["failed"]


def test_a_job_that_runs_all_the_time_is_one_line_plus_its_failures():
    rows = []
    for m in range(60):
        rows += [{"__REALTIME_TIMESTAMP": _at(10, m), "MESSAGE_ID": machine.STARTING},
                 {"__REALTIME_TIMESTAMP": _at(10, m, 5), "MESSAGE_ID": machine.FAILED if m == 30 else machine.FINISHED}]
    events = machine.collect(DAY, None, journal=lambda unit: _journal(rows), units=["monitor.service"])
    assert events[0].text == "monitor ran 60 times, 10:00 to 10:59, 1 failed" and len(events) == 2


def _day():
    run = Event(datetime(2026, 12, 18, 18, 18), "machine", "ran", "radio-watch ran: 4 new episodes",
                {"unit": "radio-watch", "until": "2026-12-18T18:22:28", "failed": False})
    return {
        "calendar": [Event(datetime(2026, 12, 18, 8), "calendar", "event", "08:00-09:00 Lecture (ALT)")],
        "claude": [Event(datetime(2026, 12, 18, 9, 5), "claude", "session", "Claude in ~/BlackBox: thesis",
                         {"until": "2026-12-18T09:07:00", "prompts": 2,
                          "times": ["2026-12-18T09:05:00", "2026-12-18T09:07:00"]})],
        "files": [Event(datetime(2026, 12, 18, 18, 22, 28), "files", "changed", "~/Desktop/Radio New Episodes.txt")],
        "machine": [run],
    }


def test_the_calendar_and_scheduled_jobs_dont_count_as_you():
    found = _day()
    text = diarist.compact(found, ["09:05 picked my thesis topics"], [], DAY)
    assert "Anything you did, at the computer or by message from your phone: first 09:05, last 09:07." in text
    assert "Calendar (what was planned" in text and "08:00-09:00 Lecture" in text
    assert "18:22 radio-watch wrote ~/Desktop/Radio New Episodes.txt" in text
    assert "Files changed (by you" not in text  # the only file was the job's
    page = diarist.activity(_day(), ["09:05 picked my thesis topics"], [], DAY)
    assert "- Active: 09:05 to 09:07 (09:00 to 10:00)" in page
    assert "Files changed: 1 (1 by scheduled jobs)" in page and "radio-watch ran once (18:18)" in page
    assert "08:00" not in page.split("- Active: ")[1].split("\n")[0]


def test_a_day_with_only_the_calendar_and_jobs_gets_no_summary(tmp_path, monkeypatch):
    from black_box.store import Store

    store = Store(tmp_path / "box")
    store.init()
    found = _day()
    del found["claude"]
    monkeypatch.setattr(diarist.senses, "run_all", lambda day, home=None, root=None: found)
    monkeypatch.setattr(diarist, "ask_claude", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    text = diarist.write_day(store, DAY).read_text()
    assert "Nothing you did was recorded on this day." in text and "The computer on its own:" in text


def test_presence_status_says_what_the_watcher_last_wrote(tmp_path):
    log = tmp_path / "presence.jsonl"
    now = datetime(2026, 12, 14, 18, 30)
    assert presence.describe(presence.last_change(log), now) == "The presence watcher has written nothing yet"
    presence.record("active", datetime(2026, 12, 13, 9, 0), log)
    presence.record("away", datetime(2026, 12, 14, 17, 55), log)
    log.open("a").write("not json\n")  # a line cut short is passed over
    assert presence.last_change(log) == ("away", datetime(2026, 12, 14, 17, 55))
    presence.record("here", datetime(2026, 12, 14, 18, 20), log)  # no change
    assert presence.describe(presence.last_change(log), now) == (
        "Away from the computer since 17:55 today (the last keyboard or mouse use)")
    assert presence.describe(("stop", datetime(2026, 12, 13, 23, 10)), now) == (
        "The presence watcher stopped at 23:10 yesterday (logout or shutdown)")
    assert presence.describe(("active", datetime(2026, 12, 1, 8, 0)), now) == "At the computer since 08:00 on Tue 01 Dec"


def test_agents_working_while_you_are_away_are_not_you():
    """Presence says away from 16:04; a subagent committed and its session ran on to 23:18."""
    found = {
        "presence": [Event(datetime(2026, 12, 18, 9, 0), "presence", "active", "at the computer 09:00-16:04",
                           {"until": "2026-12-18T16:04:00", "minutes": 424})],
        "git": [Event(datetime(2026, 12, 18, 15, 0), "git", "commit", "site: Fix the form", {"repo": "site"}),
                Event(datetime(2026, 12, 18, 23, 18), "git", "commit", "site: Tidy the tests", {"repo": "site"})],
        "claude": [Event(datetime(2026, 12, 18, 15, 30), "claude", "session", "Claude in ~/site: fix it",
                         {"until": "2026-12-18T23:18:00", "prompts": 1, "times": ["2026-12-18T15:30:00"]}),
                   Event(datetime(2026, 12, 18, 21, 0), "claude", "session", "Claude in ~/site: carry on",
                         {"until": "2026-12-18T23:00:00", "prompts": 1, "times": ["2026-12-18T21:00:00"]})],
        "files": [Event(datetime(2026, 12, 18, 22, 0), "files", "changed", "~/site/index.html")],
    }
    mine = diarist.yours(found, [], DAY)
    assert mine[0] == datetime(2026, 12, 18, 9, 0) and mine[-1] == datetime(2026, 12, 18, 16, 4)
    text = diarist.compact(found, [], [], DAY)
    assert "last 16:04" in text and "23:18 Tidy the tests (while you were away)" in text
    assert "15:00 Fix the form\n" in text + "\n" and "Fix the form (while" not in text
    assert "carry on (1 prompt) (while you were away)" in text
    assert "fix it (1 prompt)\n" in text + "\n"


def test_without_presence_a_session_counts_from_your_prompts_not_its_last_entry():
    found = {"claude": [Event(datetime(2026, 12, 18, 15, 30), "claude", "session", "Claude in ~/site: fix it",
                              {"until": "2026-12-18T23:18:00", "prompts": 2,
                               "times": ["2026-12-18T15:30:00", "2026-12-18T16:00:00"]})],
             "files": [Event(datetime(2026, 12, 18, 22, 0), "files", "changed", "~/site/index.html")]}
    mine = diarist.yours(found, [], DAY)
    assert [f"{t:%H:%M}" for t in mine] == ["15:30", "16:00"]  # not 23:18, and not the file a program wrote


def test_the_model_is_told_only_at_the_computer_means_at_the_computer():
    assert '"Your own activity"' not in diarist.PROMPT
    assert 'Only "At the computer" says when the owner was at the computer' in diarist.PROMPT
    text = diarist.compact({}, ["21:30 out with friends"], [], DAY)
    assert text.startswith("Anything you did, at the computer or by message from your phone: first 21:30")


class _Clocks:
    def __init__(self, start):
        self.now, self.mono = start, 1000.0

    def wall(self):
        return self.now

    def monotonic(self):
        return self.mono

    def run(self, seconds):  # time passes with the computer awake
        self.now += timedelta(seconds=seconds)
        self.mono += seconds

    def sleep(self, seconds):  # the monotonic clock stops while the computer sleeps
        self.now += timedelta(seconds=seconds)


def test_a_sleep_soon_after_input_ends_the_span_when_the_computer_slept():
    clocks = _Clocks(datetime(2026, 12, 18, 10, 0))
    written = []
    tracker = presence.Tracker(lambda state, when: written.append((state, f"{when:%H:%M}")), 300,
                               wall=clocks.wall, mono=clocks.monotonic)
    clocks.run(120)
    tracker.tick()  # 10:02, awake
    clocks.run(40)  # last seen at 10:02:40, then the lid shut for two hours
    clocks.sleep(7200)
    tracker.change("away")  # the late notice on waking at 12:02
    assert written == [("away", "10:02")]
    clocks.run(60)
    tracker.change("active")
    assert written[-1] == ("active", "12:03")


def test_after_waking_with_no_idle_notice_you_count_from_the_wake():
    clocks = _Clocks(datetime(2026, 12, 18, 10, 0))
    written = []
    tracker = presence.Tracker(lambda state, when: written.append((state, f"{when:%H:%M}")), 300,
                               wall=clocks.wall, mono=clocks.monotonic)
    clocks.sleep(3600)
    tracker.tick()
    for _ in range(7):
        clocks.run(60)
        tracker.tick()
    assert written == [("away", "10:00"), ("active", "11:00")]


def test_while_you_stay_the_watcher_says_so_now_and_then_and_never_while_you_are_away():
    clocks = _Clocks(datetime(2026, 12, 18, 10, 0))
    written = []
    tracker = presence.Tracker(lambda state, when: written.append((state, f"{when:%H:%M}")), 300,
                               wall=clocks.wall, mono=clocks.monotonic)

    def minutes(n):
        for _ in range(n):
            clocks.run(60)
            tracker.tick()

    minutes(25)
    clocks.run(60)
    tracker.change("away")
    minutes(30)
    tracker.change("active")
    minutes(10)
    assert written == [("here", "10:10"), ("here", "10:20"), ("away", "10:21"), ("active", "10:56"), ("here", "11:06")]


def test_the_connection_ticks_while_nothing_happens():
    import socket

    a, b = socket.socketpair()
    conn = presence.Connection.__new__(presence.Connection)
    conn.sock, conn.buf = a, b""
    ticks = []

    def tick():
        ticks.append(1)
        if len(ticks) == 2:
            b.close()  # the compositor hangs up

    assert list(conn.events(tick, every=0.01)) == [] and len(ticks) == 2
    a.close()


def test_the_connection_closes_its_socket(short_folder):
    import socket

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(short_folder / "wayland-test"))
    server.listen(1)
    with presence.Connection(str(short_folder / "wayland-test")) as conn:
        assert conn.sock.fileno() >= 0
    assert conn.sock.fileno() == -1
    server.close()


class _FakeDesktop:
    """A compositor that announces some globals, then sends `after` (or raises it) once bound."""

    def __init__(self, globals_, after=()):
        self.globals, self.after, self.closed = globals_, after, False

    def send(self, data):
        pass

    def events(self, tick=None, every=60):
        for n, (interface, version) in enumerate(self.globals, 1):
            body = (n).to_bytes(4, "little") + presence._string(interface) + version.to_bytes(4, "little")
            yield presence.REGISTRY, 0, body
        yield presence.SYNC, 0, b"\0\0\0\0"
        for item in self.after:
            if isinstance(item, Exception):
                raise item
            yield item

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _states():
    log = presence.log_path()
    return [json.loads(line)["state"] for line in log.read_text().splitlines()] if log.exists() else []


def test_a_desktop_without_idle_notices_stops_the_watcher_for_good(monkeypatch):
    monkeypatch.setattr(presence.signal, "signal", lambda *a: None)
    desktop = _FakeDesktop([("wl_seat", 7)])
    assert presence.run(connect=lambda: desktop) == 0  # 0, so systemd's Restart=on-failure leaves it be
    assert _states() == [] and desktop.closed  # nothing written: it never started watching


def test_a_broken_message_or_a_lost_socket_writes_stop(monkeypatch):
    monkeypatch.setattr(presence.signal, "signal", lambda *a: None)
    globals_ = [("wl_seat", 7), ("ext_idle_notifier_v1", 2)]
    bad = (presence.REGISTRY, 0, b"\1")  # too short to read
    assert presence.run(connect=lambda: _FakeDesktop(globals_, [bad])) == 1
    assert _states() == ["active", "stop"]
    assert presence.run(connect=lambda: _FakeDesktop(globals_, [ConnectionResetError("gone")])) == 1
    assert _states() == ["active", "stop", "active", "stop"]


def test_the_presence_unit_restarts_only_on_failure(tmp_path, monkeypatch):
    from black_box import jobs

    monkeypatch.setattr(jobs.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0})())
    monkeypatch.setattr(jobs.sys, "platform", "linux")
    jobs.install_timer(tmp_path / "box")
    unit = (tmp_path / "home/.config/systemd/user/black-box-presence.service").read_text()
    assert "Restart=on-failure" in unit and "-m black_box presence" in unit


def test_the_presence_log_is_private_and_keeps_sixty_days(tmp_path, monkeypatch):
    import stat

    log = tmp_path / "presence.jsonl"
    presence.record("active", datetime(2026, 9, 1, 9, 0), log)
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    presence.record("away", datetime(2026, 10, 25, 9, 0), log)
    presence.record("active", datetime(2026, 12, 1, 9, 0), log)
    log.write_text(log.read_text() + "not json\n")
    log.chmod(0o644)
    assert presence.trim(log, now=datetime(2026, 12, 18, 12, 0)) == 1
    assert [line[:30] for line in log.read_text().splitlines()] == [
        '{"time": "2026-10-25T09:00:00"', '{"time": "2026-12-01T09:00:00"', "not json"]
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_the_watcher_trims_its_log_when_it_starts(monkeypatch):
    monkeypatch.setattr(presence.signal, "signal", lambda *a: None)
    presence.record("active", datetime(2020, 1, 1, 9, 0))
    presence.run(connect=lambda: _FakeDesktop([("wl_seat", 7)]))
    assert not presence.log_path().read_text().strip()


def test_black_box_own_units_are_left_out_of_what_the_computer_did():
    assert machine.wanted(["black-box-tick.service", "black-box-drive.service", "black-box-presence.service",
                           "radio-watch.service", None, "radio-watch.service"]) == ["radio-watch.service"]


def test_a_long_running_job_doesnt_claim_your_edits():
    found = {"machine": [Event(datetime(2026, 12, 18, 9, 0), "machine", "ran", "sync ran",
                               {"unit": "sync", "until": "2026-12-18T12:00:00", "failed": False}),
                         Event(datetime(2026, 12, 18, 13, 0), "machine", "ran", "backup ran",
                               {"unit": "backup", "until": "2026-12-18T13:01:30", "failed": False})],
             "files": [Event(datetime(2026, 12, 18, 10, 0), "files", "changed", "~/thesis.md"),
                       Event(datetime(2026, 12, 18, 12, 0), "files", "changed", "~/sync.log"),
                       Event(datetime(2026, 12, 18, 13, 1), "files", "changed", "~/backup.log")]}
    diarist.attribute_files(found)
    assert [f.data.get("by") for f in found["files"]] == [None, "sync", "backup"]


def test_counts_of_one_read_as_one():
    from black_box.store import plural

    assert plural(1, "commit") == "1 commit" and plural(2, "commit") == "2 commits" and plural(0, "page") == "0 pages"
    found = {"shell": [Event(datetime(2026, 12, 18, 9), "shell", "command", "ls")],
             "calendar": [Event(datetime(2026, 12, 18, 8), "calendar", "event", "Lecture")]}
    page = diarist.activity(found, [], [], DAY)
    assert "Shell: 1 command\n" in page + "\n" and "On the calendar: 1 event" in page
    assert "Shell (1 command):" in diarist.compact(found, [], [], DAY)


def test_hours_and_durations_read_as_words():
    times = [datetime(2026, 12, 18, h) for h in (0, 9, 10, 15, 23)]
    assert diarist._hour_ranges(times) == "midnight to 01:00, 09:00 to 11:00, 15:00 to 16:00, 23:00 to midnight"
    assert [diarist._duration(m) for m in (45, 60, 125)] == ["45 min", "1 h", "2 h 05 min"]
    found = {"presence": [Event(datetime(2026, 12, 18, 9, 0), "presence", "active", "at the computer",
                                {"until": "2026-12-18T09:45:00", "minutes": 45})]}
    assert "09:00-09:45 (45 min in all)" in diarist.activity(found, [], [], DAY)
