"""What black-box knows of Claude's limit, what waits when it is close, what is said of that, and the count of its own runs."""

import json
import subprocess
from datetime import datetime, timedelta

import pytest
from test_calendar_and_plex import ORIGINAL_LISTING
from test_caretaker import Phone, look
from test_checks import NONE, NOW, World
from test_errand_runner import FakeDesktop, fake_claude, store  # noqa: F401 - store is a fixture
from test_unsorted_mail import real_ask

from black_box import caretaker, checks, claude_up, diarist, giving_way, jobs, mail, profile, suggestions, travel, usage
from black_box.errand_runner import runner
from black_box.schedule import Schedule


@pytest.fixture
def world(store, monkeypatch):  # noqa: F811
    return World(store, monkeypatch)


def epoch(when):
    return travel.aware(when, travel.pc_zone()).timestamp()


def event(week=0.4, five=0.1, status="allowed", resets=None, now=NOW, **info):
    """A run's word on the limits, as Claude Code 2.1 gives it."""
    ends = {"five_hour": epoch(now + timedelta(hours=4)), "seven_day": epoch(resets or now + timedelta(days=2))}
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": status, "rateLimitType": "five_hour", "resetsAt": ends["five_hour"], **info, "unifiedWindows": {
            "five_hour": {"status": status, "utilization": five, "resetsAt": ends["five_hour"]},
            "seven_day": {"status": "allowed", "utilization": week, "resetsAt": ends["seven_day"]}}}})


def say(world, at=None):
    at = at or world.now
    return giving_way.tick(world.store, Schedule(world.store), at, world.send)


# what is known

def test_a_run_says_how_much_is_used(monkeypatch):
    lines = [json.dumps({"type": "system", "subtype": "init"}), event(five=0.95), "not json",
             json.dumps({"type": "result", "is_error": False, "result": "Hi."})]
    asked = []

    def run(args, **k):
        asked.append(args)
        return subprocess.CompletedProcess(args, 0, "\n".join(lines), "")

    monkeypatch.setattr(diarist.subprocess, "run", run)
    with usage.job("mail"):
        assert real_ask("hello", "haiku") == "Hi."
    assert asked[0][asked[0].index("--output-format") + 1] == "stream-json" and "--verbose" in asked[0]
    assert usage.tight(NOW) == {"kind": "close", "why": "Claude's 5-hour limit is 95% used", "until": NOW + timedelta(hours=4)}
    assert usage.tight(NOW + timedelta(hours=4)) is None
    assert sum(n["mail"] for n in usage.read()["days"].values()) == 1
    lines[1] = event(five=0.2)
    real_ask("hello", "haiku")
    assert usage.tight(NOW) is None and claude_up.read() == {}


def test_only_what_is_known_counts_as_close():
    assert usage.tight(NOW) is None
    usage.note(event(week=0.89, five=0.89), NOW)
    assert usage.tight(NOW) is None
    usage.note(event(week=0.92, five=0.95), NOW)
    assert usage.tight(NOW)["why"] == "Claude's weekly limit is 92% used"  # the one that lasts
    usage.note('{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning"}}', NOW)  # all that is documented
    assert usage.tight(NOW) == {"kind": "close", "why": "Claude warns that its usage limit is close", "until": None}
    assert usage.tight(NOW + timedelta(hours=6)) is None
    usage.note(event(status="rejected"), NOW)
    assert usage.tight(NOW)["kind"] == "limit"


@pytest.mark.parametrize("odd", ["", "{}", "[]", '{"type": "rate_limit_event"}', '{"type": "rate_limit_event", "rate_limit_info": 3}',
                                 '{"type": "rate_limit_event", "rate_limit_info": {"utilization": "much"}}',
                                 '{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": [1]}}'])
def test_an_odd_record_says_nothing(odd):
    usage.note(odd, NOW)
    assert usage.tight(NOW) is None


@pytest.mark.parametrize("text", ["", "[]", '{"days": 3, "reading": []}', '{"days": {"x": {}, "2027-03-01": {"mail": "3"}}}',
                                  '{"reading": {"at": "x", "windows": [{"used": 1}]}}'])
def test_a_broken_file_is_nothing_known(text):
    path = giving_way.config_dir() / usage.STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    assert usage.tight(NOW) is None and usage.week_line(NOW) == ""
    usage.count("mail", NOW)
    assert "1 small run for mail" in usage.week_line(NOW)


@pytest.mark.parametrize("said, until", [
    ("You've hit your 5-hour limit · resets 2:40pm (Europe/Malta)", datetime(2027, 3, 1, 14, 40)),
    ("You've hit your 5-hour limit · resets 1am (Europe/Malta)", datetime(2027, 3, 2, 1, 0)),
    ("You've hit your weekly limit · resets Mar 4, 10am (Europe/London)", datetime(2027, 3, 4, 11, 0)),
    ("You've hit your weekly limit · resets Jan 2 at 12am (Europe/Malta)", datetime(2028, 1, 2, 0, 0)),
    ("You've hit your limit · resets 3pm (Nowhere/Land)", None), ("You've hit your session limit", None)])
def test_when_the_limit_starts_again(monkeypatch, said, until):
    monkeypatch.setattr(travel, "pc_zone", lambda: travel.ZoneInfo("Europe/Malta"))
    claude_up.failed(said, now=NOW)
    assert claude_up.until() == until
    tight = usage.tight(NOW)
    assert tight["kind"] == "limit" and tight["until"] == until
    assert usage.tight((until or NOW + usage.RETRY) + timedelta(minutes=1)) is None
    claude_up.worked()
    assert usage.tight(NOW) is None


# what gives way

def test_checks_wait_and_go_on_by_themselves_and_it_is_said_once(world):
    world.begin()
    world.live(NONE, 0.2)
    looks = len(world.looks)
    usage.note(event(week=0.92, resets=NOW + timedelta(days=2, hours=4)), world.now)
    world.now += timedelta(hours=8)
    while not say(world):
        world.tick(minutes=7)
    for _ in range(100):
        world.tick(minutes=10)
        say(world)
    assert world.sent == ["⏸️ Claude's weekly limit is 92% used, so I've paused the Example Bistro check until tomorrow 14:07. New mail, "
                          "reminders and your errands carry on."]
    assert len(world.looks) == looks and world.item()["failures"] == 0
    assert "until 14:07" in checks.listed(world.store, world.now)["paused"]
    world.now = NOW + timedelta(days=2, hours=4, minutes=1)
    world.tick()
    say(world)
    assert len(world.looks) == looks + 1 and len(world.sent) == 1
    assert "paused" not in checks.listed(world.store, world.now)


def test_a_short_pause_or_one_with_nothing_to_check_is_not_worth_a_word(world):
    usage.note(event(five=0.97), NOW)
    assert say(world) == [] and world.sent == []
    world.begin()
    assert say(world, NOW + timedelta(hours=2, minutes=30)) == []  # half past twelve: an hour and a half to go
    assert say(world, NOW) == ["said what is paused"]


def test_one_whose_time_runs_out_meanwhile_is_offered_a_last_look(world):
    world.begin(until="2027-03-02T20:00")
    usage.note(event(week=0.95), NOW)
    say(world)
    assert world.sent == ["⏸️ Claude's weekly limit is 95% used, so I've paused the Example Bistro check until Wed 10:07. New mail, "
                          "reminders and your errands carry on. That is too late for it. Want me to look once more now? (yes / no)"]
    got = suggestions.answer(world.store, "", True)
    assert got["errand"] == "Example Bistro" and len(world.started) == 1  # an errand of the owner's own doesn't wait


def test_a_check_that_ran_out_while_paused_doesnt_claim_it_looked(world):
    world.begin(until="2027-03-02T20:00", if_none="No table came free at the bistro.")
    world.tick()
    world.end(NONE)
    world.tick(minutes=1)
    usage.note(event(week=0.95), world.now)
    world.now = datetime(2027, 3, 2, 18, 1)
    world.tick()
    assert world.sent == ["🧭 Example Bistro: I couldn't look at the end, as Claude's limit left no room, and now it's too late. "
                          "It wasn't there when I last looked, Mon 1 Mar 10:08."]


def test_a_new_check_says_it_waits(world):
    usage.note(event(week=0.95), NOW)
    assert "Wed 10:07" in world.begin()["paused"]


def test_a_look_that_runs_into_the_limit_waits_until_it_is_over(world):
    world.begin()
    world.tick()
    said = "You've hit your 5-hour limit · resets 3pm"
    runner._answered({"is_error": True, "said": said})
    claude_up.failed(said, now=world.now)
    world.end(runner._unfinished(world.looks[0], {"said": said}))
    world.tick(minutes=5)
    say(world)
    assert world.sent == ["⏸️ Claude's usage limit is used up until 15:00, so I've paused the Example Bistro check. New mail is sorted "
                          "after that too, and nothing gets lost."]
    world.tick(hours=4)
    assert len(world.looks) == 1
    world.now = NOW.replace(hour=15, minute=1)
    world.tick()
    assert len(world.looks) == 2 and world.item()["failures"] == 0


def test_the_limit_and_waiting_mail_are_one_message(world, monkeypatch, healthy_computer):
    phone, box = Phone(), (world.store, Schedule(world.store))
    world.begin()
    monkeypatch.setattr(mail, "waiting_for_sorting", lambda root, now: [{}, {}, {}])
    for minutes in (0, 30):
        claude_up.failed("You've hit your 5-hour limit · resets 3pm", now=NOW + timedelta(minutes=minutes))
    look(box, NOW + timedelta(minutes=30), phone)
    assert phone.sent == ["⚠️ Claude's usage limit is used up until 15:00, so 3 emails are waiting to be sorted and the Example Bistro "
                          "check is paused. It is tried again by itself, and nothing gets lost."]
    assert say(world, NOW + timedelta(minutes=31)) == []
    # and the other way round: when the check was said first, the mail was in it
    state = caretaker.read_state()
    state["problems"] = {}
    caretaker.save_state(state)
    assert say(world, NOW + timedelta(minutes=32)) == ["said what is paused"]
    look(box, NOW + timedelta(minutes=40), phone)
    assert len(phone.sent) == 1


def test_being_close_doesnt_silence_that_it_is_used_up(world, monkeypatch, healthy_computer):
    phone = Phone()
    world.begin()
    usage.note(event(week=0.95), NOW)
    say(world)
    monkeypatch.setattr(mail, "waiting_for_sorting", lambda root, now: [{}])
    for minutes in (0, 30):
        claude_up.failed("You've hit your weekly limit · resets 3pm", now=NOW + timedelta(minutes=minutes))
    look((world.store, Schedule(world.store)), NOW + timedelta(minutes=30), phone)
    assert len(world.sent) == 1 and phone.sent[0].startswith("⚠️ Claude's usage limit is used up until 15:00, so 1 email is waiting")


def test_a_failed_send_is_tried_again(world):
    world.begin()
    usage.note(event(week=0.95), NOW)
    world.up = False
    assert say(world) == []
    world.up = True
    assert say(world) == ["said what is paused"]


def test_the_profile_waits_and_is_written_later(world, monkeypatch):
    wrote = []
    monkeypatch.setattr(profile, "write_profile", lambda store, cfg: wrote.append(1))
    sunday = datetime(2027, 3, 7, 17, 0)
    usage.note(event(week=0.95, now=sunday), sunday)
    done = jobs.tick(world.store.root, now=sunday, send=world.send)
    assert "profile" in done and wrote == []
    assert "On pause until Tue 17:00: the update of your profile" in caretaker.house_report(
        world.store, Schedule(world.store), sunday + timedelta(hours=1))
    assert say(world, sunday + timedelta(days=1)) == []
    assert say(world, sunday + timedelta(days=2, minutes=1)) == ["the profile, which had waited"]
    assert say(world, sunday + timedelta(days=2, minutes=2)) == [] and wrote == [1]


def test_old_mail_waits_and_new_mail_never_does(tmp_path, monkeypatch):
    import test_mail
    from test_unsorted_mail import JANE, OWNER, silent

    box = test_mail.World(tmp_path, monkeypatch)
    start = test_mail.NOW
    box.poll(now=start - timedelta(minutes=5))
    box.answer = silent
    box.boxes[OWNER].add(JANE)
    box.poll(now=start)
    box.answer = None
    asked = len(box.prompts)
    usage.note(event(week=0.95, now=start, resets=start + timedelta(days=5)), start)
    box.poll(now=start + timedelta(days=4))
    assert len(box.prompts) == asked
    box.boxes[OWNER].add(test_mail.message("Bob <bob@example.com>", "Photos"))
    box.poll(now=start + timedelta(days=4, minutes=5))
    assert len(box.prompts) == asked + 1
    box.poll(now=start + timedelta(days=5, minutes=5))
    assert len(box.prompts) == asked + 2


# the count

def test_the_weeks_runs_are_a_line_in_the_house_report(world):
    for name, n in (("mail", 150), ("calendar", 62), ("errand", 9), ("journal", 7), ("profile", 1), ("check", 2)):
        for _ in range(n):
            usage.count(name, NOW)
    usage.count("mail", NOW - timedelta(days=7))
    report = caretaker.house_report(world.store, Schedule(world.store), NOW)
    assert ("- My own use of Claude this week: 212 small runs for mail and the calendar, 9 errands, 2 looks for things you want to "
            "come free, 7 journal pages, 1 update of your profile") in report
    assert "Claude" not in caretaker.house_report(world.store, Schedule(world.store), NOW + timedelta(days=30))
    usage.count("journal", NOW + timedelta(days=30))
    assert usage.week_line(NOW + timedelta(days=31)) == "My own use of Claude since Wed 31 Mar: 1 journal page"


def test_errands_looks_and_calendar_runs_are_counted_where_they_start(store, monkeypatch):  # noqa: F811
    def once(look):
        folder = runner.prepare(store.root, "Look", channel="file", **({"check": "abc", "look": True} if look else {}))
        d = FakeDesktop()
        claude = fake_claude(lambda s: s.finish("failed", "No."))
        claude.desktop = d
        runner.run(folder, desktop=d, claude=claude)

    monkeypatch.setattr(runner, "lease_profile", lambda folder, shared=True: (folder / "profile", None))
    monkeypatch.setattr(runner.signins, "for_errand", lambda profile: None)
    once(False)
    once(True)
    [today] = usage.read()["days"].values()
    assert today == {"errand": 1, "check": 1}


def test_the_calendars_run_is_counted_and_heard(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda args, **k: subprocess.CompletedProcess(args, 0, event(week=0.95), ""))
    ORIGINAL_LISTING(NOW.date(), NOW.date(), "haiku")
    [today] = usage.read()["days"].values()
    assert today == {"calendar": 1} and usage.tight(NOW)["why"] == "Claude's weekly limit is 95% used"
