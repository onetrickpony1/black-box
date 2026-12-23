"""A gap in the ticks is told once, by day, with what was caught up. Not the nightly one, a clock that was put right or an update."""

import json
from datetime import datetime, timedelta

import pytest
from test_mail import OWNER, World, interview_is_important

from black_box import caretaker, jobs, mail, silence, travel
from black_box.schedule import Schedule

START = datetime(2026, 12, 15, 2, 10)  # a Tuesday
HOUR = timedelta(hours=1)


class Computer:
    """Its clocks. boot is counted up at each start; time asleep counts for `up` and not for `ran`."""

    def __init__(self, tmp_path, monkeypatch):
        self.world = World(tmp_path, monkeypatch)
        self.world.poll(now=START - HOUR)
        self.store = self.world.store
        self.schedule = Schedule(self.store)
        self.sent, self.up_ = [], True
        self.now, self.boot, self.up, self.ran = START, 1, 5000.0, 5000.0
        monkeypatch.setattr(silence, "clocks", lambda: (str(self.boot), self.up, self.ran))
        self.tick()

    def send(self, text, voice=False):
        if self.up_:
            self.sent.append(text)
        return self.up_

    def tick(self):
        silence.look(self.store, self.schedule, self.now)
        self.world.poll(now=self.now)
        return silence.tell(self.store, self.now, self.send)

    def on(self, **time):
        """Runs on, with a tick now and then."""
        end = self.now + timedelta(**time)
        while self.now < end:
            step = min(timedelta(minutes=5), end - self.now)
            self.now += step
            self.up += step.total_seconds()
            self.ran += step.total_seconds()
            self.tick()

    def off(self, to):
        self.now, self.boot, self.up, self.ran = to, self.boot + 1, 40.0, 40.0
        self.tick()

    def sleep(self, to):
        self.up += (to - self.now).total_seconds()
        self.now = to
        self.tick()


@pytest.fixture
def pc(tmp_path, monkeypatch):
    return Computer(tmp_path, monkeypatch)


def test_a_power_cut_is_told_once_by_day(pc):
    pc.off(START.replace(hour=7, minute=40))
    assert pc.sent == []  # not at 07:40
    pc.on(hours=1, minutes=20)
    assert pc.sent == ["ℹ️ The computer was off from 02:10 to 07:40, so I was too. Nothing came in or was due meanwhile."]
    pc.on(hours=5)
    assert len(pc.sent) == 1


def test_it_says_what_was_caught_up_and_what_never_went_out(pc):
    pc.on(hours=15)  # 17:10
    pc.schedule.remind("2026-12-15T19:00", "Call the bank", now=pc.now)
    pc.world.answer = interview_is_important
    for n, subject in enumerate(("Interview on Monday", "Photos", "Lunch?")):
        record(pc, datetime(2026, 12, 15, 18 + n, 0), subject)
    pc.off(datetime(2026, 12, 16, 9, 30))
    pc.on(minutes=5)
    assert pc.sent == ["ℹ️ The computer was off from yesterday 17:10 to 09:30, so I was too. Caught up since: 3 emails, 1 important "
                       "and 1 reminder. The evening check-in didn't go out."]


def record(pc, when, subject, **more):
    mail.file_records(pc.store, [{"id": f"{abs(hash((when, subject))):x}"[:12], "time": when.isoformat(), "account": OWNER,
                                  "from": "bob@example.com", "subject": subject, "bulk": False, "summary": "x",
                                  "important": "Interview" in subject, **more}])


def test_a_brief_that_went_out_before_it_was_moved_into_the_gap_isnt_missed(pc):
    pc.on(hours=7)  # 09:10
    pc.schedule.mark_ran("brief", datetime(2026, 12, 15, 9, 0))
    pc.schedule.set_job("brief", at="12:00")
    pc.off(datetime(2026, 12, 15, 16, 0))
    pc.on(minutes=5)
    assert len(pc.sent) == 1 and "brief" not in pc.sent[0]


def test_newsletters_are_no_news_and_unsorted_mail_is_waited_for(pc, monkeypatch):
    monkeypatch.setattr(mail, "sort_waiting", lambda *a: [])  # Claude is away
    pc.on(hours=9)  # 11:10
    record(pc, START.replace(hour=12), "Sale", bulk=True)
    pc.off(START.replace(hour=15))
    pc.on(minutes=5)
    assert pc.sent == ["ℹ️ The computer was off from 11:10 to 15:10, so I was too. Caught up since: only newsletters and other "
                       "automatic mail."]
    pc.sent.clear()
    record(pc, START.replace(hour=16), "Hello", important=None, summary="", unsorted=True)
    pc.off(START.replace(hour=18))
    pc.on(minutes=25)
    assert pc.sent == []
    pc.on(minutes=5)
    assert pc.sent[0].endswith("Caught up since: 1 email, still to be sorted.")


def test_mail_that_cant_be_read_is_said(pc):
    pc.on(hours=9)
    pc.world.boxes[OWNER].password = "changed"
    pc.off(START.replace(hour=15))
    pc.on(minutes=30)
    assert pc.sent[0].endswith("so I was too. I haven't been able to read the mail to owner since.")


def test_two_cuts_in_one_night_are_one_message(pc):
    pc.off(START.replace(hour=4, minute=30))
    pc.on(minutes=20)
    pc.sleep(START.replace(hour=8))
    pc.on(hours=1)
    assert pc.sent == ["ℹ️ The computer was off or asleep twice, from 02:10 to 04:30 and from 04:50 to 08:10, so I was too. "
                       "Nothing came in or was due meanwhile."]


def test_a_computer_that_ran_while_black_box_didnt(pc):
    pc.on(hours=8)
    pc.now += 3 * HOUR
    pc.up, pc.ran = pc.up + 3 * 3600, pc.ran + 3 * 3600
    pc.tick()
    pc.on(minutes=5)
    assert pc.sent[0].startswith("ℹ️ I wasn't running from 10:10 to 13:10. ")


def test_a_short_gap_a_restart_and_an_update_are_nothing(pc):
    pc.on(hours=8)
    pc.off(pc.now + timedelta(minutes=119))
    pc.on(minutes=40)
    (caretaker._path().parent / silence.STATE).unlink()  # as before this was there
    caretaker.save_state({"looked": (pc.now - timedelta(days=3)).isoformat()})
    pc.off(pc.now + timedelta(minutes=3))
    pc.on(hours=1)
    assert pc.sent == []


@pytest.mark.parametrize("broken", ["", "[]", '{"last": 5, "gaps": "x"}', '{"last": {"at": 1, "boot": "1"}, "pending": [3]}'])
def test_a_broken_file_starts_again(pc, broken):
    (caretaker._path().parent / silence.STATE).write_text(broken)
    pc.on(hours=8)
    assert pc.sent == []


def test_a_clock_put_right_and_another_time_zone_are_no_gap(pc, monkeypatch):
    pc.on(hours=8)
    pc.now += timedelta(hours=9)  # the same start, and its own clock has hardly moved
    pc.tick()
    pc.on(hours=1)
    pc.now -= timedelta(days=2)
    pc.tick()
    pc.on(hours=1)
    monkeypatch.setattr(travel, "pc_zone", lambda: travel.ZoneInfo("Asia/Tokyo"))
    pc.now = datetime.now() + timedelta(days=1)
    pc.tick()
    assert pc.sent == []
    pc.boot += 1  # a restart right as the zone changes: real time counts, not the hour on the clock
    pc.up = pc.ran = 30.0
    monkeypatch.setattr(travel, "pc_zone", lambda: travel.ZoneInfo("Europe/Malta"))
    pc.now = pc.now - timedelta(hours=8) + timedelta(minutes=4)
    pc.tick()
    assert json.loads((caretaker._path().parent / silence.STATE).read_text())["gaps"] == []


def test_a_computer_turned_off_each_night_is_learned(pc):
    pc.on(hours=21)  # 23:10
    for night in range(5):
        pc.off(datetime(2026, 12, 16 + night, 8, 0) + timedelta(minutes=10 * night))
        pc.on(hours=15)
        pc.now = datetime(2026, 12, 16 + night, 23, 10) + timedelta(minutes=5 * night)
        pc.up += 60
        pc.tick()
    assert len(pc.sent) == 2  # the first two; from then on it is how this computer is used
    pc.off(datetime(2026, 12, 21, 14, 0))  # but not when it lasts far into the day
    pc.on(minutes=5)
    assert len(pc.sent) == 3 and "to 14:00" in pc.sent[2]


def test_a_chat_that_was_down_at_the_same_time_is_one_message(pc):
    pc.up_ = False
    courier = caretaker.Courier(pc.send, pc.store.root, lambda: pc.now)
    pc.on(hours=7)
    caretaker.down(pc.now)
    pc.off(START.replace(hour=12))
    pc.on(hours=2)
    caretaker.down(pc.now)
    pc.on(minutes=5)
    pc.up_ = True
    assert courier("⏰ Call the bank")
    assert silence.tell(pc.store, pc.now, courier)
    assert pc.sent == ["⏰ Call the bank", "ℹ️ The computer was off from 09:10 to 12:10, so I was too. Nothing came in or was due "
                       "meanwhile. This chat was down until 14:10: if you wrote something and got no answer, send it again."]
    assert "outage" not in caretaker.read_state()


def test_an_outage_at_another_time_is_still_told_by_itself(pc):
    pc.off(START.replace(hour=5))
    pc.on(hours=5)
    pc.sent.clear()
    caretaker.down(pc.now)
    pc.on(hours=2)
    caretaker.down(pc.now)
    caretaker.Courier(pc.send, pc.store.root, lambda: pc.now)("hello")
    assert len(pc.sent) == 2 and pc.sent[1].startswith("ℹ️ This chat was down from")


def test_it_waits_for_the_chat_and_is_dropped_when_it_is_old(pc):
    pc.up_ = False
    pc.off(START.replace(hour=9))
    pc.on(hours=1)
    pc.up_ = True
    pc.on(minutes=5)
    assert len(pc.sent) == 1
    pc.up_ = False
    pc.off(pc.now + 4 * HOUR)
    pc.now += timedelta(days=4)
    pc.up_ = True
    assert not silence.tell(pc.store, pc.now, pc.send)


def test_away_it_is_said_on_the_owners_clock(pc):
    travel.set_location(pc.store, "Tokyo", now=pc.now)
    pc.off(datetime(2026, 12, 15, 7, 40))
    pc.on(minutes=5)
    assert len(pc.sent) == 1 and "(Tokyo time)" in pc.sent[0]


def test_the_minute_tick_says_it(tmp_path, monkeypatch):
    from black_box.store import Store

    store = Store(tmp_path / "box")
    store.init()
    clock = ["a", 100.0, 100.0]
    monkeypatch.setattr(silence, "clocks", lambda: tuple(clock))
    sent = []
    jobs.tick(store.root, now=START, send=lambda t: sent.append(t) or True)
    sent.clear()
    clock[0] = "b"
    done = jobs.tick(store.root, now=START + 12 * HOUR, send=lambda t: sent.append(t) or True)
    assert "told that nothing ran for a while" in done
    assert [t for t in sent if t.startswith("ℹ️")] == [
        "ℹ️ The computer was off from 02:10 to 14:10, so I was too. The morning brief didn't go out."]
