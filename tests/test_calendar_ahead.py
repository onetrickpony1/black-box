"""The chat answers questions about the calendar at once, from a kept copy. What that hasn't got is read in the
background, and the owner gets one full answer after it."""

import asyncio
import json
import time
from datetime import date, datetime, timedelta

import pytest

from black_box import ahead, calendar, diarist
from black_box.config import Config, load_config
from black_box.mcp_server import build
from black_box.store import Store

NOW = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)


def day(n):
    return (NOW.date() + timedelta(days=n)).isoformat()


def event(n, title, name="Me", hour="09"):
    return {"start": f"{day(n)}T{hour}:00", "end": f"{day(n)}T{hour}:30", "all_day": False, "title": title, "where": "",
            "description": "", "calendar": name}


class Cal:
    def __init__(self, root):
        self.root, self.rows, self.reads, self.fail, self.started, self.now = root, [
            event(10, "Statistics resit [1234]", "Timetable"), event(30, "Dentist"), event(3, "Law lecture", "Sam"),
            event(200, "Biology exam", "Timetable"), event(-10, "Haircut"), event(500, "Reunion")], [], None, 0, NOW
        self.sent, self.up = [], True

    def listing(self, start, end, model, page=30):
        self.reads.append((start, end))
        if self.fail == "all" or self.fail and self.fail(start, end):
            return None
        return self.rows, []

    def send(self, text):
        self.sent.append(text) if self.up else None
        return self.up

    def work(self, now=None):
        return ahead.work(self.root, self.send, now or self.now)

    def __call__(self, start=0, end=None, words="", question="", fresh=False, now=None):
        first = NOW.date() + timedelta(days=start)
        last = first if end is None else NOW.date() + timedelta(days=end)
        return ahead.answer(self.root, first, last, words, question, fresh, now or self.now)


@pytest.fixture
def cal(tmp_path, monkeypatch):
    store = Store(tmp_path / "box")
    store.init()
    c = Cal(store.root)
    monkeypatch.setattr(calendar, "_listing", c.listing)
    monkeypatch.setattr(ahead, "launch", lambda root: setattr(c, "started", c.started + 1))
    return c


@pytest.fixture
def kept(cal):
    cal.work()
    cal.reads.clear()
    return cal


def titles(answer):
    return [e["title"] for e in answer["events"]]


def test_a_year_is_kept_and_answers_without_reading_anything(kept):
    assert titles(kept(end=400, words="exam")) == ["Statistics resit [1234]", "Biology exam"]
    assert titles(kept(-13, 3)) == ["Haircut", "Law lecture"]  # last week too
    for a in (kept(end=99, words="opera"), kept(10), kept(end=400)):
        assert "note" not in a and "still_reading" not in a and a["as_of"]
    assert kept.reads == [] and kept.started == 0


def test_a_question_that_ends_past_the_copy_gets_what_is_known_and_one_full_answer_later(kept, monkeypatch):
    asked = []
    monkeypatch.setattr(diarist, "ask_claude", lambda prompt, model, timeout=0: asked.append(prompt) or "The reunion is on.")
    first = kept(end=600, words="reunion", question="when's the reunion?")
    assert first["events"] == [] and "still checking" in first["note"] and first["still_reading"]
    assert kept.reads == [] and kept.started == 1 and kept.sent == []
    kept.work()
    assert kept.sent == ["📅 The reunion is on."]
    assert "when's the reunion?" in asked[0] and "Reunion" in asked[0]
    assert all(a > NOW.date() + ahead.REACH - timedelta(days=ahead.BLOCK) for a, _ in kept.reads)  # only what wasn't there
    kept.work()
    assert len(kept.sent) == 1
    again = kept(end=600, words="reunion", question="when's the reunion?")  # now it is known
    assert titles(again) == ["Reunion"] and "note" not in again


def test_the_same_question_twice_or_in_other_words_is_one_read_and_one_answer(kept):
    kept(end=600, words="reunion", question="reunion?")
    kept(end=600, words="reunion", question="reunion?")
    kept(end=620, words="party", question="reunion?")
    kept.work()
    assert len(kept.sent) == 1 and len(kept.reads) == len(set(kept.reads))
    assert "reunion, party" in kept.sent[0] and "Reunion" in kept.sent[0]  # without Claude the plain facts go


def test_nothing_more_is_said_too_and_a_failed_read_says_so(kept):
    kept(end=600, words="opera", question="any opera?")
    kept.work()
    assert "nothing" in kept.sent[0] and "opera" in kept.sent[0]
    kept.fail = "all"
    kept(700, 710, question="free then?")
    kept.work()
    assert "couldn't read" in kept.sent[1] and "free then?" in kept.sent[1]


def test_fresh_reads_those_days_again_in_the_background(kept):
    kept.rows.append(event(5, "New thing"))
    first = kept(5, question="I just added something", fresh=True, now=NOW + timedelta(hours=1))
    assert titles(first) == [] and first["still_reading"] == "all of it again"
    kept.work(NOW + timedelta(hours=1, seconds=1))
    assert "New thing" in kept.sent[0] and len(kept.reads) == 1
    assert "note" not in kept(5, fresh=True, now=NOW + timedelta(hours=1, minutes=1))  # it was read a moment ago


def test_a_part_that_fails_keeps_its_older_copy(kept):
    kept.rows = [event(10, "Other"), event(200, "Moved exam")]
    far = NOW.date() + timedelta(days=200)
    kept.fail = lambda a, b: a <= far <= b
    kept.now = NOW + timedelta(hours=21)
    assert "partly" in kept.work()
    assert titles(kept(end=400)) == ["Other", "Biology exam"]
    late = kept(200, now=NOW + timedelta(hours=40))  # too old to trust: said, and checked again
    assert titles(late) == ["Biology exam"] and late["note"]
    assert titles(kept(200, now=NOW + timedelta(days=8))) == []


def test_the_first_form_of_the_copy_still_answers_until_the_new_one_is_read(cal):
    ahead._write(ahead.FILE, {"at": NOW.isoformat(timespec="minutes"), "start": day(0), "end": day(45),
                              "events": [event(10, "Resit")]})
    a = cal(end=90, words="resit")
    assert titles(a) == ["Resit"] and a["still_reading"] == [f"{day(46)} to {day(90)}"]
    cal.work()
    assert titles(cal(end=90, words="resit")) == ["Statistics resit [1234]"]


def test_no_copy_or_a_broken_one_never_waits_or_claims_nothing_is_on(cal):
    for text in ("", "{", "[]", '{"parts": [1]}', '{"at": "x"}'):
        ahead._path(ahead.FILE).parent.mkdir(parents=True, exist_ok=True)
        ahead._path(ahead.FILE).write_text(text)
        ahead._path(ahead.QUESTIONS).write_text(text)
        assert cal(5)["note"] and cal.reads == []


def test_the_tick_renews_the_copy_picks_up_what_was_cut_off_and_sends_what_could_not_go(cal):
    store = Store(cal.root)
    ahead.tick(store, NOW, cal.send)
    ahead.tick(store, NOW + timedelta(minutes=1), cal.send)
    assert cal.started == 1  # not every minute
    cal.work()
    ahead.tick(store, NOW + timedelta(hours=11), cal.send)
    assert cal.started == 1
    cal.now = NOW + timedelta(hours=13)
    ahead.tick(store, cal.now, cal.send)
    assert cal.started == 2
    cal.reads.clear()
    cal.work()
    assert 1 <= len(cal.reads) <= 2  # only the coming weeks: the rest once a day
    cal(700, question="and then?")
    ahead.tick(store, cal.now, cal.send)
    assert cal.started == 4  # the question's own start, and the tick's as nothing had read it
    cal.up = False
    cal.work()
    assert cal.sent == []
    cal.up = True
    assert ahead.tick(store, NOW + timedelta(hours=14), cal.send)[:1] != ["an answer about the calendar"]  # 02:00, an hour on
    ahead.tick(store, NOW + timedelta(hours=22), cal.send)
    assert len(cal.sent) == 1


def test_one_that_keeps_being_cut_off_ends_in_a_word_about_it(kept, monkeypatch):
    kept(700, question="and then?")
    real = ahead._reply
    monkeypatch.setattr(ahead, "_reply", lambda *a: (_ for _ in ()).throw(RuntimeError("cut off")))
    for _ in range(ahead.TRIES):
        with pytest.raises(RuntimeError):
            kept.work()
    monkeypatch.setattr(ahead, "_reply", real)
    kept.work()
    assert "couldn't read" in kept.sent[0]


def test_only_one_reads_at_a_time(kept):
    with ahead._locked("reading.lock") as free:
        assert free and kept.work() == "Already being read"


def test_what_was_forgotten_is_never_answered(kept):
    kept(700, question="secret?")
    ahead.forget(NOW - timedelta(minutes=5), lambda at, start: datetime.fromisoformat(at) >= start)
    kept.work()
    assert kept.sent == [] and "secret" not in ahead._path(ahead.QUESTIONS).read_text()


def test_what_is_someone_elses_or_skipped_since_isnt_in_it(kept):
    calendar.leave_calendar_out("Sam", load_config())
    assert titles(kept(end=40)) == ["Statistics resit [1234]", "Dentist"]
    calendar.skip("Statistics resit [1234]", NOW.date() + timedelta(days=10))
    assert titles(kept(end=40)) == ["Dentist"]


def test_the_chats_tools_answer_from_it(kept):
    mcp = build(kept.root)

    def call(name, **args):
        out = asyncio.run(mcp.call_tool(name, args))
        out = out[1] if isinstance(out, tuple) else json.loads(out[0].text)
        return out.get("result", out)

    assert titles(call("calendar_events", words="exam", question="when's my exam?")) == ["Statistics resit [1234]",
                                                                                         "Biology exam"]
    assert [e["title"] for e in call("day", date=day(10))["calendar"]] == ["Statistics resit [1234]"]
    assert "calendar_events" in call("day", date=day(900))["calendar_error"]
    assert kept.reads == []


def test_an_ical_address_is_asked_directly_for_seconds_at_most(kept, monkeypatch):
    waits = []
    monkeypatch.setattr(calendar, "_fetch", lambda url, wait=30: waits.append(wait) or b"")
    with pytest.raises(calendar.Unread):
        ahead.at_once(Config(calendar_ics=["https://x.example/a.ics"]), date(2026, 12, 15), date(2026, 12, 15))
    assert waits == [5]


def test_parts_are_read_side_by_side(cal, monkeypatch):
    monkeypatch.setattr(calendar, "_listing", lambda *a: time.sleep(0.2) or ([], []))
    began = time.monotonic()
    cal.work()
    assert time.monotonic() - began < 0.2 * len(ahead._blocks(NOW.date()))
