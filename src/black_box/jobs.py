"""What `black-box tick` runs, and the systemd user timer that runs it."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from . import brief
from .schedule import Schedule, wrong_number_sender
from .store import Store, read_front_matter

UNIT = "black-box-tick"
DRIVE_UNIT = "black-box-drive"
PRESENCE_UNIT = "black-box-presence"
MISSED_DAYS = 7  # journal pages caught up for days the computer was off, at most


def tick(root: Path, now: datetime | None = None, send=None, connect=None) -> list[str]:
    """One tick at a time: one run by hand while the timer's is still going (a slow mail check, a journal page)
    would send the same reminders and brief again, so it does nothing."""
    from .config import config_dir

    lock = config_dir() / "tick.lock"
    lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(lock, "a+") as fh:
        if os.name != "nt":
            import fcntl

            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print("another tick is running", file=sys.stderr)
                return []
        return _tick(root, now, send, connect)


def _tick(root: Path, now: datetime | None, send, connect) -> list[str]:
    store = Store(root)
    schedule = Schedule(store)
    from . import caretaker, papers, travel

    send_file = papers.file_sender() if send is None else None  # with a send of its own (a test), no real file goes out
    # a send that fails means wrong-number is down: the caretaker notes it and says so once one gets through
    send = caretaker.Courier(send or wrong_number_sender(), root, lambda: now or datetime.now())
    from . import mail

    # Mail in a digest counts as reported only once the message carrying it has gone out
    reports: dict[str, list[str]] = {}
    # and mail the brief lists as waiting for an answer counts as followed up once the brief has gone out
    listed: dict[str, list[str]] = {}
    said: dict[str, list] = {}  # and what the brief said counts as said once it has gone out

    def sending(text: str, voice: bool = False) -> bool:
        ok = send(text, voice=True) if voice else send(text)
        notes: list = said.pop(text, []) if ok else []
        if ok and text in reports:
            notes.append(partial(mail.mark_reported, reports.pop(text), now))
        if ok and text in listed:
            notes.append(partial(mail.mark_followed_up, listed.pop(text), now))
        for note in notes:  # one that fails must not count as a message that didn't go: it would be sent again
            try:
                note()
            except Exception as exc:  # noqa: BLE001 - said again tomorrow; the brief itself went out
                print(f"what was sent couldn't be noted: {exc}", file=sys.stderr)
        return ok

    unread: list[str] = []  # what a message had to go without

    def mail_lines() -> tuple[str, list[str]]:
        try:
            return mail.digest(store, now or datetime.now())
        except Exception as exc:  # noqa: BLE001 - the brief goes out without the mail rather than not at all
            print(f"the mail couldn't be summed up: {exc}", file=sys.stderr)
            unread.append("mail")
            return "", []

    def morning(at: datetime) -> str:
        unread.clear()
        lines, ids = mail_lines()
        try:
            waiting, due = mail.waiting(store, now or datetime.now(), skip=ids)  # each email said once
        except Exception as exc:  # noqa: BLE001 - the brief goes out without it
            print(f"mail waiting for an answer couldn't be listed: {exc}", file=sys.stderr)
            waiting, due = "", []
            unread.append("mail waiting for an answer")
        from . import all_clear

        notes: list = []
        # the mail someone wrote, not how many newsletters came
        text = brief.morning(store, schedule, now or datetime.now(), mail=_personal(lines), waiting=waiting, sent=notes,
                             clear=lambda: not unread and all_clear.nothing_open(store, schedule, now or datetime.now()))
        said[text] = notes
        if ids:
            reports[text] = ids
        if due and (not waiting or waiting in text):  # said in the brief, under Mail or Waiting for your answer
            listed[text] = due
        return text

    def weekly(at: datetime) -> str | None:
        notes: list = []
        text = brief.digest(store, now or datetime.now(), sent=notes, at=at)
        if text:
            said[text] = notes
        return text

    def evening_mail(at: datetime) -> str | None:
        lines, ids = mail_lines()
        try:
            from . import mailreceipts

            filed, more = mailreceipts.digest_lines(store, now or datetime.now())
        except Exception as exc:  # noqa: BLE001 - the digest goes out without them
            print(f"the receipts from the mail couldn't be listed: {exc}", file=sys.stderr)
            filed, more = "", []
        if not _personal(lines) and not filed:
            return None  # nothing new, or only newsletters: nothing sent
        text = mail.evening_text(store, now or datetime.now(), lines, filed)
        reports[text] = ids + more
        return text

    def diary(at: datetime) -> str | None:
        from .config import load_config
        from .diarist import write_day

        model = load_config().diary_model
        # days in between that the computer was off for: their pages, oldest first (a week at most)
        last = schedule.last_ran("diary")
        if last is not None and last.date() < at.date():
            day = max(last.date(), at.date() - timedelta(days=MISSED_DAYS + 1)) + timedelta(days=1)
            skipped = schedule.jobs()["diary"].get("skip") or []
            while day < at.date():
                page = store.root / "journal" / f"{day:%Y}" / f"{day:%m}" / f"{day.isoformat()}.md"
                if day.isoformat() not in skipped and not page.exists():
                    try:
                        write_day(store, day, model=model)
                    except Exception as exc:  # noqa: BLE001 - the day it is due for still gets its page
                        print(f"the journal page for {day} wasn't written: {exc}", file=sys.stderr)
                day += timedelta(days=1)
        page = store.root / "journal" / f"{at:%Y}" / f"{at:%m}" / f"{at.date().isoformat()}.md"
        # tried again after a failure further on: the page is kept, as another run could lose its summary
        if not (schedule.failing("diary", at) and page.exists() and read_front_matter(
                page.read_text(encoding="utf-8", errors="replace"))[0].get("summary")):
            write_day(store, at.date(), model=model)
        from .timeline import write_timeline

        try:
            write_timeline(store)  # the page stays current without you asking
        except (OSError, ValueError) as exc:  # the journal page is what matters; the page waits for tomorrow
            print(f"timeline.html wasn't written: {exc}", file=sys.stderr)
        return None  # the journal page is quiet: it is there when you ask

    def checkin(at: datetime) -> str | None:
        at, here = owner_time(schedule, at, now or datetime.now())
        notes: list = []
        try:
            from . import hours

            asked = hours.evening(store, at, here, notes) if at.date() == here.date() else ""
        except Exception as exc:  # noqa: BLE001 - the check-in goes out without them
            print(f"the hours couldn't be asked for: {exc}", file=sys.stderr)
            asked, notes = "", []
        text = brief.checkin(at, here, asked, *_question(store, now or datetime.now()))
        if text:
            try:
                from . import evening

                text = evening.with_tomorrow(store, schedule, text, now or datetime.now())
            except Exception as exc:  # noqa: BLE001 - the check-in goes out without it
                print(f"tomorrow morning couldn't be looked at: {exc}", file=sys.stderr)
        if text and notes:
            said[text] = notes
        return text

    def profile(at: datetime) -> str | None:
        from .config import load_config
        from .giving_way import hold_profile
        from .profile import write_profile

        if hold_profile(now or datetime.now()):
            return None  # written later, once Claude has room
        write_profile(store, load_config())
        return None

    def backup(at: datetime) -> str | None:
        from .backup import backup as run_backup
        from .config import load_config

        cfg = load_config()
        if cfg.backup_dir:
            result = run_backup(store, cfg)  # one missed night isn't worth a message then: caretaker.py tells of two
            if not result.startswith("Backed up"):
                print(result, file=sys.stderr)
        return None

    def leaving(at: datetime) -> str | None:
        from . import money

        text, days = money.ahead(store, now or datetime.now())
        if text:
            said[text] = [lambda: money.told(store, days, now or datetime.now())]
        return text

    jobs = {
        "brief": morning,
        "digest": weekly,
        "diary": diary,
        "profile": profile,
        "backup": backup,
        "checkin": checkin,
        "nudge": lambda at: brief.nudge(store, schedule, now or datetime.now()),
        "mail": evening_mail,
        "house": lambda at: caretaker.house_report(store, schedule, now or datetime.now()),
        "money": leaving,
    }
    from .config import load_config

    try:
        voice_jobs = frozenset({"brief"}) if schedule.brief_voice(load_config().brief_voice) else frozenset()
    except Exception as exc:  # noqa: BLE001 - a broken config.toml: the brief still goes, as text
        print(f"brief_voice couldn't be read: {exc}", file=sys.stderr)
        voice_jobs = frozenset()
    from . import silence

    try:  # before anything is sent: what is late now was due while nothing ran
        silence.look(store, schedule, now or datetime.now())
    except Exception as exc:  # noqa: BLE001 - the tick itself goes on
        print(f"how long nothing ran couldn't be told: {exc}", file=sys.stderr)
    try:  # first, so a landing moves the brief and reminders before they are worked out
        done = travel.tick(store, now or datetime.now(), send)
    except Exception as exc:  # noqa: BLE001 - the reminders and jobs still run
        print(f"the trips couldn't be looked at: {exc}", file=sys.stderr)
        done = []
    try:
        from . import there_and_back

        done += there_and_back.tick(store, now or datetime.now(), send)
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick runs
        print(f"what to say around a trip couldn't be looked at: {exc}", file=sys.stderr)
    done += schedule.tick(sending, jobs, now, voice_jobs=voice_jobs)
    try:
        from . import evening

        done += evening.tick(store, schedule, send, now or datetime.now())
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"tomorrow morning couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import taps

        if taps.tidy(store, now):
            done.append("marks on what is settled")
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"the marks couldn't be put: {exc}", file=sys.stderr)
    try:
        if late_replies(store, schedule, now or datetime.now()):
            done.append("late replies")
    except Exception as exc:  # noqa: BLE001 - last night's page stays as it is; the rest of the tick ran
        print(f"last night's journal page wasn't brought up to date: {exc}", file=sys.stderr)
    try:
        if mail.poll_due(store, schedule, (now or datetime.now()).replace(second=0, microsecond=0), send,
                         connect=connect):
            done.append("mail")
    except Exception as exc:  # noqa: BLE001 - the mail is looked at again in five minutes; the rest of the tick ran
        print(f"the mail couldn't be checked: {exc}", file=sys.stderr)
    try:
        from . import hints

        done += hints.tick(store, send, now or datetime.now())
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"what your answers say couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import errands

        if errands.check(store, now or datetime.now(), send):
            done.append("parcels and subscriptions")
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"parcels and subscriptions couldn't be checked: {exc}", file=sys.stderr)
    try:
        from . import loose_ends

        if loose_ends.check(store, now or datetime.now(), send):
            done.append("what you are waiting for")
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"what you are waiting for couldn't be checked: {exc}", file=sys.stderr)
    try:
        done += papers.tick(store, now or datetime.now(), send, send_file, connect)
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"tickets and bookings couldn't be looked at: {type(exc).__name__}", file=sys.stderr)
    try:
        from . import owed

        done += owed.check(store, now or datetime.now())
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"payments between people couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import texts

        done += texts.listen(store, send, now or datetime.now())
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; what came in is never in the log
        print(f"Signal couldn't be looked at: {type(exc).__name__}", file=sys.stderr)
    try:
        from .errand_runner import next_step

        done += [f"errand {name}" for name in next_step.catch_up(store, send, now)]
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"errands that were cut off couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import checks

        done += checks.tick(store, send, now)
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"the repeat checks couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import giving_way

        done += giving_way.tick(store, schedule, now or datetime.now(), send)
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"what waits for Claude couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import ahead

        done += ahead.tick(store, now or datetime.now(), send)
    except Exception as exc:  # noqa: BLE001 - looked at again next minute; the rest of the tick ran
        print(f"the calendar's copy couldn't be looked at: {exc}", file=sys.stderr)
    try:
        from . import trips

        if trips.tick(store, now or datetime.now()):
            done.append("a look at your trips")
    except Exception as exc:  # noqa: BLE001 - tried again later; the rest of the tick ran
        print(f"the look at your trips couldn't be started: {exc}", file=sys.stderr)
    try:
        if silence.tell(store, now or datetime.now(), send):
            done.append("told that nothing ran for a while")
    except Exception as exc:  # noqa: BLE001 - tried again next minute
        print(f"that nothing ran for a while couldn't be said: {exc}", file=sys.stderr)
    try:
        done += caretaker.look(store, schedule, now or datetime.now(), send)
    except Exception as exc:  # noqa: BLE001 - looked at again in five minutes
        print(f"the caretaker couldn't look around: {exc}", file=sys.stderr)
    return done


def _personal(lines: str) -> str:
    """The mail digest's lines without the count of newsletters."""
    return "\n".join(line for line in lines.splitlines()
                     if not re.match(r"- (?:and )?\d+ newsletters? (?:or|and) updates?\b", line))


def _question(store: Store, now: datetime) -> list[str]:
    """The check-in's first line, about the day that was. Without one it asks as it always did."""
    try:
        from . import evening

        return [evening.question(store, now)]
    except Exception as exc:  # noqa: BLE001 - the check-in goes out all the same
        print(f"the day couldn't be looked at for the check-in: {exc}", file=sys.stderr)
        return []


def owner_time(schedule: Schedule, at: datetime, now: datetime) -> tuple[datetime, datetime]:
    """A job's time and now as wall-clock times where the owner is, for jobs that ask about "today"."""
    from . import travel

    where = schedule.zone_for("checkin", now)
    return travel.local(at, where), travel.local(now, where)


LATE_REPLIES = "late-replies"  # kept in tick.json beside the jobs, but not a job you set


def late_replies(store: Store, schedule: Schedule, now: datetime) -> bool:
    """Once a day at LATE_REPLY_HOUR, writes yesterday's journal page again if replies arrived after it was written
    (after 23:45, or after midnight to the 22:00 nudge). Quiet: sends nothing. True when the page was rewritten."""
    from .diarist import LATE_REPLY_HOUR, rewrite_if_replied_late

    at = now.replace(hour=LATE_REPLY_HOUR, minute=0, second=0, microsecond=0)
    last = schedule.last_ran(LATE_REPLIES)
    if now < at or (last is not None and last >= at):
        return False
    schedule.mark_ran(LATE_REPLIES, at)  # first, so a failing rewrite isn't tried every minute
    if now - at > timedelta(hours=12) or schedule.jobs()["diary"].get("off"):
        return False
    from .config import load_config

    return rewrite_if_replied_late(store, at.date() - timedelta(days=1), model=load_config().diary_model) is not None


def _word(text: str, program: bool = False) -> str:
    """One word of an ExecStart line, whatever is in it: systemd splits the line at spaces, and % and $ mean something to it
    ($ not in the program's own path)."""
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{text if program else text.replace("$", "$$")}"'


def install_timer(root: Path) -> str:
    if not sys.platform.startswith("linux"):
        return "The timer is for Linux. Run `black-box tick` every minute with your system's scheduler instead."
    units = Path.home() / ".config" / "systemd" / "user"
    units.mkdir(parents=True, exist_ok=True)
    python, data = _word(sys.executable, program=True), _word(str(root))
    (units / f"{UNIT}.service").write_text(
        "[Unit]\nDescription=black-box reminders and daily jobs\n\n[Service]\nType=oneshot\n"
        # a oneshot has no time limit: a tick stuck on a dead mount or a lock would stop every reminder for good
        "TimeoutStartSec=1h\n"
        f"ExecStart={python} -m black_box --data {data} tick\n", encoding="utf-8")
    (units / f"{UNIT}.timer").write_text(
        "[Unit]\nDescription=black-box every minute\n\n[Timer]\nOnCalendar=*-*-* *:*:00\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n", encoding="utf-8")
    (units / f"{DRIVE_UNIT}.service").write_text(
        "[Unit]\nDescription=black-box reads the drive for a while\n\n[Service]\nType=oneshot\nNice=10\n"
        "IOSchedulingClass=idle\n"
        f"ExecStart={python} -m black_box --data {data} drive --minutes 10\n", encoding="utf-8")
    (units / f"{DRIVE_UNIT}.timer").write_text(
        "[Unit]\nDescription=black-box drive reading, hourly\n\n[Timer]\nOnCalendar=hourly\n"
        "RandomizedDelaySec=300\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n", encoding="utf-8")
    (units / f"{PRESENCE_UNIT}.service").write_text(
        "[Unit]\nDescription=black-box notes when you are at the computer (keyboard and mouse in use or not)\n"
        "PartOf=graphical-session.target\nAfter=graphical-session.target\n\n[Service]\n"
        f"ExecStart={python} -m black_box presence\nRestart=on-failure\nRestartSec=30\n\n"
        "[Install]\nWantedBy=graphical-session.target\n", encoding="utf-8")
    from . import at_boot

    said = [at_boot.add_path()]  # before the reload, which reads it
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    for unit in (UNIT, DRIVE_UNIT):
        subprocess.run(["systemctl", "--user", "enable", "--now", f"{unit}.timer"], check=True)
    # only in a graphical session: without one it would just fail and retry
    started = subprocess.run(["systemctl", "--user", "enable", "--now", f"{PRESENCE_UNIT}.service"],
                             check=False).returncode == 0
    said.append(at_boot.add_linger())
    return "\n".join([f"Installed and started {UNIT}.timer and {DRIVE_UNIT}.timer"
                      + (f", and {PRESENCE_UNIT}.service" if started else f"; {PRESENCE_UNIT}.service is installed for "
                         "your next desktop session"), *(line for line in said if line)])
