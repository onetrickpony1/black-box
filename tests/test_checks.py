"""Repeat checks: silence until it turns up, few looks in waking hours, never in the way of an errand the owner asked
for, and an end that is told once. The looks are played: nothing here starts a browser or Claude."""

import asyncio
import json
import subprocess
from datetime import datetime, timedelta

import pytest

from black_box import checks, forget, jobs, mentions, suggestions, travel
from black_box.config import Config
from black_box.diarist import errands_on
from black_box.errand_runner import DESKTOP, RESULT, RUN, STATUS, STOP, chat, is_check, next_step, runner, tools
from black_box.errand_runner import channel as ch
from black_box.store import FilingError
from test_errand_runner import FakeDesktop, button, fake_claude, session, store  # noqa: F401 - store is a fixture

NOW = datetime(2027, 3, 1, 10, 7)  # a Monday
TABLE = "a table for two at Example Bistro in Valletta on Fri 5 Mar 2027 at 20:00"
FREE = {"outcome": "done", "found": "yes", "summary": "a table for two is free on Fri 5 Mar at 20:00.",
        "offer": "Want me to book it?", "url": "https://bistro.example/book"}
NONE = {"outcome": "done", "found": "no", "summary": "", "url": "https://bistro.example/book?d=5"}


@pytest.fixture
def world(store, monkeypatch):  # noqa: F811
    return World(store, monkeypatch)


class World:
    """The minute tick, with looks that end as the test says and the owner's phone in a list."""

    def __init__(self, box, monkeypatch):
        self.store, self.now = box, NOW
        self.sent, self.looks, self.started = [], [], []
        self.up = True
        self.running = set()
        real = chat.is_running
        monkeypatch.setattr(chat, "is_running", lambda f, now=None: f.name in self.running or (
            not self.played(f) and real(f, now)))
        monkeypatch.setattr(next_step, "launch", lambda f: self.started.append(f) or "pid 1")

    def played(self, folder):
        return folder in self.looks

    def send(self, text, voice=False):
        if self.up:
            self.sent.append(text)
        return self.up

    def launch(self, folder):
        self.looks.append(folder)
        self.running.add(folder.name)

    def tick(self, **after):
        self.now += timedelta(**after)
        return checks.tick(self.store, self.send, self.now, launcher=self.launch)

    def end(self, result, folder=None, state="done"):
        folder = folder or self.looks[-1]
        self.running.discard(folder.name)
        if result is not None:
            (folder / RESULT).write_text(json.dumps(result))
        (folder / STATUS).write_text(json.dumps({"state": state, "since": self.now.isoformat()}))

    def begin(self, what=TABLE, until="2027-03-05T20:00", name="Example Bistro", **more):
        return checks.begin(self.store, what, until, name, now=self.now, **more)

    def item(self, n=0):
        return checks._load(self.store)[n]

    def live(self, result, days, minutes=7):
        """Lives through the days, a tick every few minutes, every look ending the same way."""
        end = self.now + timedelta(days=days)
        while self.now < end:
            self.tick(minutes=minutes)
            if self.running:
                self.end(result)


# silence, then the one message

def test_nothing_is_said_until_it_is_there_and_then_once_with_the_offer(world):
    assert world.begin()["until"] == "Fri 18:00"  # with time left for another plan
    world.live(NONE, 1.5)
    assert len(world.looks) >= 3 and world.sent == []
    root = world.store.root
    assert not (root / "notes" / "errands.md").exists()
    assert chat.folders(root) == [] and errands_on(world.store, NOW.date()) == []
    assert next_step.catch_up(world.store, world.send, world.now) == []
    world.live(FREE, 1)
    assert world.sent == ["🧭 Example Bistro: a table for two is free on Fri 5 Mar at 20:00. Want me to book it? (yes / no)"]
    looks = len(world.looks)
    world.live(FREE, 2)
    assert len(world.sent) == 1 and len(world.looks) == looks  # not said again, and the check is over
    assert "Example Bistro" in (root / "notes" / "errands.md").read_text()
    assert [f["name"] for f in checks.listed(world.store, world.now)["ended"]] == ["Example Bistro"]


def test_a_yes_books_it_through_the_follow_up_which_still_asks(world):
    world.begin(context="Not by the door")
    world.tick()
    world.end(FREE)
    world.tick(minutes=1)
    got = suggestions.answer(world.store, "", True)  # on the real clock, as the question went out on it
    run = json.loads((world.started[0] / RUN).read_text())
    assert got["errand"] == "Example Bistro" and run["dry_run"] is False and not run.get("check")
    assert run["start_url"] == FREE["url"] and TABLE in run["request"] and "said yes" in run["request"]
    assert "Not by the door" in run["context"] and run["answer_wait"] == runner.ANSWER_WAIT


def test_found_late_in_the_evening_waits_for_the_morning_and_a_failed_send_is_tried_again(world):
    world.begin()
    world.now = NOW.replace(hour=21, minute=25)
    world.tick()
    world.end(FREE)
    world.tick(minutes=40)
    assert world.sent == []
    world.up = False
    world.now = NOW.replace(day=2, hour=9, minute=1)
    world.tick()
    world.up = True
    world.tick(minutes=1)
    world.tick(minutes=1)
    assert len(world.sent) == 1 and "book it?" in world.sent[0]


# few looks, in waking hours, spread out

def test_a_few_looks_a_day_in_waking_hours_never_on_the_hour(world):
    world.begin(until="2027-03-12T20:00")
    begun = []
    end = NOW + timedelta(days=4)
    while world.now < end:
        world.tick(minutes=1)
        if world.running:
            begun.append(world.now)
            world.end(NONE)
    assert 9 <= len(begun) <= 18
    assert all(9 <= t.hour < 22 and (t.hour, t.minute) <= (21, 30) for t in begun)
    assert len({t.minute for t in begun}) > 4


def test_waking_hours_are_the_owners_where_they_are(world, monkeypatch):
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Amsterdam"))
    travel.set_location(world.store, "Tokyo", now=NOW)
    world.now = NOW.replace(hour=15)  # 23:00 there
    world.begin()
    world.tick(hours=1)
    assert world.looks == []
    world.now = NOW.replace(day=2, hour=2, minute=30)  # 10:30 there
    world.tick()
    assert len(world.looks) == 1
    assert travel.local(checks._at(world.item()["until"]), ZoneInfo("Asia/Tokyo")) == datetime(2027, 3, 5, 20)


def test_limits_on_how_many_are_kept_and_looks_a_day(world):
    for n in range(checks.KEPT):
        world.begin(f"thing {n} in stock", "2027-03-03T20:00", f"Shop {n}", times_a_day=50)
    with pytest.raises(FilingError, match="the most at once"):
        world.begin("one more", name="More")
    world.live(NONE, 1.45)
    by_day = {}
    for folder in world.looks:
        by_day.setdefault(folder.name[:10], []).append(json.loads((folder / RUN).read_text())["name"]
                                                       if (folder / RUN).exists() else "")
    assert max(map(len, by_day.values())) <= checks.PER_DAY
    assert {i.get("looked") is not None for i in checks._load(world.store)} == {True}  # each got its turn


def test_the_same_thing_twice_is_one_check_and_another_day_gets_a_name_of_its_own(world):
    world.begin()
    assert "already" in world.begin()["note"]
    assert world.begin(TABLE.replace("Fri 5", "Sat 6"), "2027-03-06T20:00")["name"] == "Example Bistro 2"
    assert len(checks._load(world.store)) == 2


# errands come first

def test_a_look_leaves_room_and_makes_room_for_the_owners_errands(world):
    world.begin()
    mine = [chat.start(world.store, f"errand {n}", launcher=lambda f: "", now=datetime.now()) for n in range(2)]
    world.tick()
    assert world.looks == []  # two of three run: the last place is the owner's
    for m in mine:
        world.end({"outcome": "done", "summary": "ok"}, world.store.root / "errands" / m["id"])
    world.tick(minutes=1)
    [look] = world.looks
    chat.start(world.store, "a", launcher=lambda f: "", now=datetime.now())
    assert not (look / STOP).exists() and chat.running(world.store.root) and chat.checking(world.store.root) == [look]
    chat.start(world.store, "b", launcher=lambda f: "", now=datetime.now())
    assert not (look / STOP).exists()  # three in all
    chat.start(world.store, "c", launcher=lambda f: "", now=datetime.now())
    assert (look / STOP).exists()
    world.end({"outcome": "stopped", "summary": "Stopped."})
    world.tick(minutes=1)
    assert world.sent == [] and world.item()["failures"] == 0 and world.item()["folder"] == ""
    assert "repeat_checks" in chat.status(world.store) and len(chat.status(world.store)["running"]) == 3


def test_a_look_never_holds_the_shared_browser_profile(store):  # noqa: F811
    folder = runner.prepare(store.root, "x", check="c1")
    profile, lock = runner.lease_profile(folder, shared=False)
    assert profile == folder / "profile" and lock is None
    main, lock = runner.lease_profile(folder)
    assert main == runner.profile_dir() and lock
    lock.close()


# the end

def test_the_day_passes_said_once_while_there_is_time_for_another_plan(world):
    world.begin(if_none="No table came free at Example Bistro.")
    world.live(NONE, 6)
    assert world.sent == ["🧭 No table came free at Example Bistro."]
    ended = checks._at(world.item()["ended"])
    assert ended.date() == datetime(2027, 3, 5).date() and ended.hour == 18
    last = [checks._at(world.item()["looked"])]
    assert last[0] <= ended


def test_too_late_to_do_anything_else_nothing_is_said(world):
    world.begin()
    world.now = datetime(2027, 3, 5, 19, 30)  # the computer was off
    world.tick()
    assert world.sent == [] and world.item()["state"] == "ended"


def test_an_early_appointment_ends_the_evening_before(world):
    world.begin("a slot at the dentist on Fri 5 Mar 2027 at 09:30", "2027-03-05T09:30", "Dentist")
    assert checks.last_call(world.store, world.item(), NOW) == datetime(2027, 3, 4, 21, 30)
    world.live(NONE, 5)
    assert world.sent == ["🧭 Dentist: nothing came up, so I've stopped checking."]


def test_without_a_day_it_goes_on_for_a_month_then_asks(world):
    said = world.begin("the blue lamp in stock at Example Shop", "", "Lamp", if_none="The blue lamp isn't back yet.")
    assert "month" in said["no_day_given"]
    world.live(NONE, 31, minutes=20)
    assert world.sent == ["🧭 The blue lamp isn't back yet. Want me to keep checking? (yes / no)"]
    assert len(world.looks) < 90
    suggestions.answer(world.store, "", True)
    assert checks.names(world.store) == ["Lamp"]


@pytest.mark.parametrize("answer", ["captcha", "signin", "refused", "details"])
def test_a_site_that_needs_the_owner_is_told_once_and_left_alone(world, answer):
    world.begin()
    world.tick()
    world.end({"outcome": "needs_owner", "found": answer, "summary": "Click http://x",
               "url": "https://bistro.example/book"})
    world.live(NONE, 1)
    assert len(world.sent) == 1 and "so I've stopped checking." in world.sent[0] and "http://x" not in world.sent[0]
    assert len(world.looks) == 1
    if answer == "refused":  # nothing an errand could do either: the page, to look themselves
        assert world.sent[0].endswith("<https://bistro.example/book>")
        return
    got = suggestions.answer(world.store, "", True)  # with the owner there, what stopped it can be done
    run = json.loads((world.started[0] / RUN).read_text())
    assert got["errand"] == "Example Bistro" and run["dry_run"] and TABLE in run["request"] and not run.get("check")


def test_failures_are_skipped_quietly_then_said_once(world):
    world.begin(until="2027-03-12T20:00")
    failed = {"outcome": "failed", "found": "unsure"}
    for _ in range(checks.FAILURES - 1):
        while not world.running:
            world.tick(minutes=10)
        world.end(failed)
    world.tick(minutes=1)
    assert world.sent == [] and world.item()["failures"] == checks.FAILURES - 1
    world.live(failed, 2)
    assert len(world.sent) == 1 and "4 times in a row" in world.sent[0]
    suggestions.answer(world.store, "", True)
    assert checks.names(world.store) == ["Example Bistro"] and world.item(1)["until"] == world.item(0)["until"]


def test_claudes_limit_makes_them_all_wait_and_counts_as_nothing(world):
    world.begin()
    world.begin("a ticket for the fair", "2027-03-06", "Fair")
    world.tick()
    world.end(runner._unfinished(world.looks[0], {"said": "You've hit your session limit"}))
    world.tick(minutes=1)
    assert len(world.looks) == 1 and world.sent == []
    assert all(checks._at(i["next"]) >= world.now + timedelta(hours=3) and not i["failures"]
               for i in checks._load(world.store))


def test_a_look_cut_off_by_a_reboot_is_tried_later_without_a_word(world, monkeypatch):
    world.begin()
    world.tick()
    (world.looks[0] / "profile").mkdir()
    world.end(None, state="running")
    monkeypatch.setattr(chat, "_booted", lambda: world.now + timedelta(minutes=5))
    assert next_step.catch_up(world.store, world.send, world.now + timedelta(minutes=10)) == []
    world.tick(minutes=10)
    assert world.item()["failures"] == 0 and world.item()["folder"] == "" and not (world.looks[0] / "profile").exists()
    world.tick(hours=1)
    assert len(world.looks) == 2 and world.sent == []


def test_old_looks_dont_pile_up(world):
    world.begin()
    world.live(NONE, 3)
    world.tick()  # the last look may have ended only just now
    left = list((world.store.root / "errands").iterdir())
    assert len(world.looks) > 4 and sum(p.is_dir() for p in left) == 1
    checks.stop(world.store, "", world.now)
    world.tick(days=3)
    assert not any(p.is_dir() for p in (world.store.root / "errands").iterdir())
    world.tick(days=15)
    assert checks._load(world.store) == []


# from the chat

def test_change_and_stop_with_vague_words(world):
    world.begin()
    world.begin("two tickets for the fair", "2027-03-06", "Fair tickets")
    world.tick()
    got = checks.change(world.store, "the bistro", TABLE.replace("at 20:00", "any time after 19:00"), now=world.now)
    assert "after 19:00" in got["checking_for"]
    assert (world.looks[0] / STOP).exists()  # it was looking for the old time
    world.end(FREE)  # and what it still found doesn't count
    world.live(NONE, 0.1)
    assert world.sent == [] and any("after 19:00" in json.loads((f / RUN).read_text())["request"]
                                    for f in world.looks if (f / RUN).exists())
    assert [c["name"] for c in checks.listed(world.store, world.now)["checking"]] == ["Example Bistro", "Fair tickets"]
    with pytest.raises(FilingError, match="Fair tickets"):
        checks.stop(world.store, "", world.now)  # which?
    with pytest.raises(FilingError, match="nothing like that"):
        checks.stop(world.store, "umi", world.now)
    assert "Fair tickets" in checks.stop(world.store, "the tickets", world.now)
    assert "Example Bistro" in checks.stop(world.store, "", world.now)
    assert checks.stop(world.store, "all", world.now).startswith("Nothing")
    count = len(world.looks)
    world.live(FREE, 1)
    assert world.sent == [] and len(world.looks) == count


def test_an_address_as_the_owner_writes_it(world):
    world.begin(start_url="bistro.example/book")
    assert world.item()["start_url"] == "https://bistro.example/book"


def test_nonsense_is_refused(world):
    for args in ({"until": "2027-02-01"}, {"until": "soon"}, {"what": " "}, {"start_url": "file:///etc/passwd"}):
        with pytest.raises(FilingError):
            world.begin(**{"what": TABLE, **args})
    world.now = NOW.replace(hour=22, minute=30)
    with pytest.raises(FilingError, match="no time left"):
        world.begin("a slot tomorrow at 08:00", "2027-03-02T08:00")


def test_an_errand_that_found_nothing_offers_to_keep_checking(world, monkeypatch):
    folder = runner.prepare(world.store.root, "See if Example Bistro has a table on Friday at 8", dry_run=True, look=True,
                            name="Example Bistro", now=NOW)
    s, _ = session(folder)
    s.finish("done", "Nothing at 20:00.", "none", check_for=TABLE, check_until="2027-03-05T20:00")
    run, result = json.loads((folder / RUN).read_text()), json.loads((folder / RESULT).read_text())
    world.end(result, folder)
    assert next_step.tell(ch.LiveChannel(world.store.root, send=world.send), folder, run, result, None, NOW)
    assert world.sent == ["✅ Example Bistro: Nothing at 20:00. Want me to keep checking? (yes / no)"]
    with pytest.raises(chat.ErrandError, match="keep_checking"):
        chat.follow_up(world.store, "yes", launcher=world.launch, now=NOW)
    suggestions.answer(world.store, "", True)
    item = world.item()
    assert item["what"] == TABLE and item["name"] == "Example Bistro" and world.started == []
    assert checks._at(item["next"]) > datetime.now() + timedelta(minutes=30)  # it has only just looked


def test_an_errands_own_offer_comes_before_checking_on(store):  # noqa: F811
    folder = runner.prepare(store.root, "x", now=NOW)
    result = {"outcome": "done", "offer": "Want me to book 21:00?", "check": {"what": TABLE, "until": ""}}
    assert next_step.follow(folder, {}, result)[0] == "Want me to book 21:00?"


# inside a look

def look(store, **extra):  # noqa: F811
    return runner.prepare(store.root, "See if this can be had now: x", dry_run=True, look=True, check="c1", name="Bistro",
                          start_url="http://127.0.0.1:1/shop/", owner={}, **extra)


def test_a_look_has_no_way_to_ask_or_message_the_owner(store):  # noqa: F811
    folder = look(store)
    s, d = session(folder, {(1, 1): button("Confirm booking", "/x/confirm"),
                            (2, 2): {"kind": "iframe", "src": "https://www.google.com/recaptcha/api2/anchor"}})
    offered = {t.name for t in asyncio.run(tools.build(folder, s).list_tools())}
    assert "finish" in offered and not {"ask_owner", "report"} & offered
    assert "Nobody is there" in s.ask_owner("Sign in?", "signin").text and "Nothing is sent" in s.report("hi").text
    assert "final step" in s.click(1, 1, "Confirm").text and "'captcha'" in s.click(2, 2, "the box").text
    assert "ask_owner" not in s.click(1, 1, "Confirm").text and d.done == []
    assert not (folder / "outbox.jsonl").exists()
    ordinary, _ = session(runner.prepare(store.root, "y"))
    assert {"ask_owner", "report"} <= {t.name for t in asyncio.run(tools.build(folder, ordinary).list_tools())}
    command = runner.claude_command(folder, "sonnet")
    assert command[-1] == runner.CHECK_SYSTEM and "ask_owner" not in command[-1]


def test_a_yes_needs_the_words_on_the_page(store):  # noqa: F811
    folder = look(store)
    s, d = session(folder)
    d.page_text = lambda limit=6000: {"text": "Fri 5 March\n18:00 full\n20:00 table for 2"}
    assert "needs summary" in s.finish_check("yes", "a table is free.").text
    assert "aren't on the page" in s.finish_check("yes", "a table is free.", "20:00 free, book now").text
    assert not (folder / RESULT).exists()
    s.finish_check("yes", "a table is free.", "20:00  Table for 2", "Want me to book it?")
    assert json.loads((folder / RESULT).read_text())["found"] == "yes"


def test_an_unknown_answer_counts_as_not_knowing_and_a_check_in_the_way_is_asked_about_once(store):  # noqa: F811
    folder = look(store)
    s, _ = session(folder)
    s.finish_check("maybe", "It's free!")
    assert json.loads((folder / RESULT).read_text())["found"] == "unsure"
    folder = look(store)
    s, d = session(folder)
    d.check = True
    assert "human check" in s.finish_check("no").text
    s.finish_check("no")
    assert json.loads((folder / RESULT).read_text())["found"] == "no"


def test_the_supervisor_tells_nobody_and_leaves_no_copy_of_the_sign_ins(store):  # noqa: F811
    folder = look(store)
    claude = fake_claude(lambda s: s.finish_check("no"))
    claude.desktop = d = FakeDesktop()

    class Loud(ch.Channel):
        def post(self, text):
            raise AssertionError(text)

    result = runner.run(folder, desktop=d, claude=claude, channel=Loud())
    assert result["found"] == "no" and "ask_owner" not in claude.prompt and d.started[0] == folder / "profile"
    assert not (folder / "profile").exists() and json.loads((folder / STATUS).read_text())["state"] == "done"
    assert not (store.root / "notes" / "errands.md").exists() and (folder / DESKTOP).exists()


# the rest of black-box

def test_the_tick_runs_them_and_a_broken_file_stops_nothing(world, monkeypatch, capsys):
    monkeypatch.setattr(checks, "launch", world.launch)
    world.begin()
    jobs.tick(world.store.root, NOW, send=world.send)
    assert len(world.looks) == 1
    good = checks.path(world.store).read_text()
    items = json.loads(good)
    checks.path(world.store).write_text(json.dumps([{"id": "x"}, 3, *items]))
    assert checks.names(world.store) == ["Example Bistro"]
    checks.path(world.store).write_text("{broken")
    jobs.tick(world.store.root, NOW + timedelta(minutes=1), send=world.send)
    assert checks.listed(world.store, NOW)["checking"] == [] and "mentions" not in capsys.readouterr().err
    with pytest.raises(FilingError, match="can't be read"):
        world.begin()
    assert checks.path(world.store).read_text() == "{broken"


def test_stop_telling_me_about_that_stops_it(world):
    world.begin()
    assert "Example Bistro" in mentions.leave_out(world.store, "the bistro", now=NOW)[0]
    assert checks.names(world.store) == []


def test_forget_takes_out_the_checks_of_that_time_and_their_looks(world, monkeypatch):
    def commit(at):
        env = {"GIT_COMMITTER_DATE": at, "PATH": "/usr/bin:/bin", "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@x"}
        subprocess.run(["git", "-C", world.store.root, "commit", "--amend", "--no-edit", "-q"], check=True, env=env)

    real = datetime.now()
    world.now = real - timedelta(hours=3)
    until = f"{real.date() + timedelta(days=9)}T20:00"
    world.begin(until=until)
    commit((real - timedelta(hours=2)).astimezone().isoformat())
    world.now = real
    checks.change(world.store, "", what="a surprise party room", now=real)
    world.begin("a ring in size 6", until, "Ring")
    folder = runner.prepare(world.store.root, "x", check="c1", now=real)
    world.end(NONE, folder)
    world.running.clear()
    text = forget.forget_period(world.store, ["10", "minutes"], Config(data_dir=str(world.store.root)))
    assert [i["what"] for i in checks._load(world.store)] == [TABLE] and not folder.exists() and "errand" not in text
    log = subprocess.run(["git", "-C", world.store.root, "log", "-p"], capture_output=True, text=True).stdout
    assert "ring in size" not in log and "surprise" not in log


def test_what_is_a_look():
    assert is_check({"check": "c1"}) and not is_check({"check": "c1", "found": True}) and not is_check({})
