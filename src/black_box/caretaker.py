"""Looking after the computer while nobody is at it, and saying so when it can't.

Every LOOK_EVERY the minute tick looks at: the runs of your systemd user timers since the last look (from the
journal), free space on / and /home, black-box's own tick, presence watcher and mail reading, whether wrong-number is
running, whether mail waits because Claude is unavailable, whether config.toml can be read, and (with backup_dir set)
the age of the newest backup. Each problem is sent once, again after a day if it is still there, and "all fine again"
when it clears; several found at once go in one message. A job that runs all the time has to fail twice in a row first:
one missed run in a hundred puts itself right. When wrong-number itself is down nothing can be sent: the outage is
written down and told with the next message that gets through.

The messages are read on a phone, away from the computer: each says what it means and whether there is anything to do.

Sunday's house report (the `house` job) sums the week up in a few lines. No root, nothing listening, no daemon:
it all runs inside `black-box tick`, and reads what any user can read.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from . import travel
from .config import write_whole
from .store import Store, plural

log = logging.getLogger(__name__)
LOOK_EVERY = timedelta(minutes=5)
REMIND_AFTER = timedelta(hours=24)
FIRST_LOOK_BACK = timedelta(hours=1)  # how far back the journal is read the first time
MAX_LOOK_BACK = timedelta(days=2)  # after a long sleep, no further than this
LOW_SHARE = 0.10  # free space under 10% of the disk, or under 15 GB, whichever is less, is a problem:
LOW_BYTES = 15 * 10**9  # 15 GB on a big disk, 10% on a small one
ROOM_AGAIN = 1.2  # and one that was told clears only with this much more, or it would come and go with every download
OFTEN = timedelta(minutes=90)  # a job that runs at least this often is told about once it fails twice in a row
BACKUP_WITHIN = timedelta(hours=48)
MAIL_STALE = timedelta(hours=3)  # mail is read every 5 minutes: three hours without is broken
SLEPT = timedelta(minutes=15)  # no look for this long: the computer was asleep or off
WAKING = timedelta(minutes=15)  # after waking, the mail gets this long (three polls) before it counts as unread
OUTAGE_WORTH_TELLING = timedelta(minutes=30)  # a shorter wrong-number restart isn't worth a message
DAYTIME = (9, 22)
WRONG_NUMBER = "wrong-number.service"
PRESENCE = "black-box-presence.service"
OWN_UNITS = ("black-box-tick.service", "black-box-drive.service")
STATE = "caretaker.json"


class System:
    """What the caretaker asks the computer, all as the user, read-only. Tests put a fake in `system`."""

    def disk(self, path: str) -> tuple[int, int, int] | None:
        """(device, free bytes, total bytes), or None when the path isn't there."""
        try:
            usage = shutil.disk_usage(path)
            return os.stat(path).st_dev, usage.free, usage.total
        except OSError:
            return None

    def unit_state(self, unit: str) -> str:
        """The unit's state ("active", "inactive", "failed"...); "" when there is no such unit or no systemd."""
        try:
            out = subprocess.run(["systemctl", "--user", "show", unit, "--property=LoadState,ActiveState"],
                                 capture_output=True, text=True, check=False, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return ""
        props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        return props.get("ActiveState", "") if props.get("LoadState") == "loaded" else ""

    def timers(self) -> list[str]:
        """The services your user timers start, black-box's own included."""
        from .senses import machine

        return sorted(set(machine.timer_services()) | set(OWN_UNITS))

    def journal(self, unit: str, since: datetime) -> str:
        from .senses import machine

        return machine._run(["journalctl", "--user", "-u", unit, "-o", "json", "--no-pager",
                             "--since", since.isoformat(sep=" ", timespec="seconds")])

    def uptime(self) -> float | None:
        try:
            return float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
        except (OSError, ValueError, IndexError):
            return None

    def updates(self) -> int | None:
        """Pending package updates from `checkupdates` (Arch's pacman-contrib: no root, a copy of the database),
        or None when it isn't installed or didn't answer."""
        if not shutil.which("checkupdates"):
            return None
        try:
            result = subprocess.run(["checkupdates"], capture_output=True, text=True, check=False, timeout=180)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode == 2:  # nothing to update
            return 0
        if result.returncode != 0:
            return None
        return sum(1 for line in result.stdout.splitlines() if line.strip())


system = System()


# state, in the config folder

def _path() -> Path:
    from .config import config_dir

    return config_dir() / STATE


def read_state() -> dict:
    try:
        state = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    for key in ("problems", "timers", "last_runs", "fixed"):
        if not isinstance(state.get(key), (dict if key != "fixed" else list)):
            state[key] = {} if key != "fixed" else []
    return state


def save_state(state: dict) -> None:
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_whole(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="minutes")


# wrong-number: the only way to the owner

class Courier:
    """Wraps the tick's send. A failed send means wrong-number is down: that is written down, and once a send gets
    through again, a note about the outage follows it."""

    def __init__(self, send: Callable[[str], bool], root: Path, now: Callable[[], datetime] = datetime.now):
        self.raw, self.root, self.now = send, root, now

    def __call__(self, text: str, voice: bool = False) -> bool:
        ok = self.raw(text, voice=True) if voice else self.raw(text)
        if not ok:
            down(self.now())
        else:
            self.flush()
        return ok

    def flush(self) -> bool:
        """Tells the owner about a recorded outage, if wrong-number is back. True when nothing is left to tell."""
        state = read_state()
        outage = state.get("outage")
        if not isinstance(outage, dict):
            return True
        since, now = _when(outage.get("since")), self.now()
        last = _when(outage.get("last")) or since
        if since is None or last - since < OUTAGE_WORTH_TELLING and now - since < OUTAGE_WORTH_TELLING:
            state.pop("outage")
            save_state(state)
            return True
        from . import silence

        if silence.took(outage.get("since"), outage.get("last")):  # the computer was off then: said with that
            state.pop("outage")
            save_state(state)
            return True
        begun, until = travel.show(since, self.root, now), travel.show(last, self.root, now)
        if begun.rsplit(" ", 1)[0] == until.rsplit(" ", 1)[0]:
            until = until.rsplit(" ", 1)[1]  # the same day: said once
        span = f"from {begun} to {until}" if last > since else f"around {begun}"  # only one message found it down
        note = (f"ℹ️ This chat was down {span}{travel.stamp_zone(self.root, now)}, so what I had to say then came late or "
                "not at all. If you wrote something and got no answer, send it again.")
        if not self.raw(note):
            down(now)
            return False
        state = read_state()
        state.pop("outage", None)
        save_state(state)
        return True


def down(now: datetime) -> None:
    state = read_state()
    _mark_down(state, now)
    save_state(state)


def _mark_down(state: dict, now: datetime) -> None:
    outage = state.get("outage") if isinstance(state.get("outage"), dict) else {}
    outage.setdefault("since", _stamp(now))
    outage["last"] = _stamp(now)
    state["outage"] = outage


# the look

def look(store: Store, schedule, now: datetime, send: Callable[[str], bool], force: bool = False) -> list[str]:
    """From the minute tick, every LOOK_EVERY. Returns what it sent, for the log."""
    now = now.replace(second=0, microsecond=0)
    state = read_state()
    looked = _when(state.get("looked"))
    if not force and looked is not None and looked <= now < looked + LOOK_EVERY:
        return []
    read_to = _when(state.get("journal_read"))  # the journal is read on from where the last full look got to
    since = max(read_to or now - FIRST_LOOK_BACK, now - MAX_LOOK_BACK)
    if looked is not None and now - looked >= SLEPT:
        state["woke"] = _stamp(now)
    state["looked"] = _stamp(now)
    save_state(state)  # first, so a look that fails isn't tried every minute

    wn = system.unit_state(WRONG_NUMBER)
    if wn and wn not in ("active", "activating", "reloading"):
        down(now)
        return []  # nothing would arrive: the problems wait for it
    courier = send if isinstance(send, Courier) else Courier(send, store.root, lambda: now)
    if not courier.flush():
        return []
    state = read_state()

    def raw(text: str) -> bool:
        ok = courier.raw(text)
        if not ok:
            _mark_down(state, now)
        return ok

    _timer_runs(state, since)
    state["journal_read"] = _stamp(now)
    found = problems(store, schedule, now, state)
    done: list[str] = []
    known: dict = state["problems"]
    new, old = [], []
    for key, (text, label) in found.items():
        mine = known.setdefault(key, {"since": _stamp(now), "told": ""})
        mine["text"], mine["label"] = text, label
        told = _when(mine.get("told"))
        if told is None:
            new.append(key)
        elif not mine.get("reminded") and now - told >= REMIND_AFTER:
            old.append(key)
    for keys, when, word, several, one in (
            (new, "told", "told", f"{len(new)} things are wrong at home:", ""),
            (old, "reminded", "reminded", "Still not fixed:", "Still not fixed: ")):
        texts = [known[key]["text"] for key in keys]
        if texts and raw("⚠️ " + (one + texts[0] if len(texts) == 1 else
                                  "\n".join([several, *(f"- {text}" for text in texts)]))):
            for key in keys:
                known[key][when] = _stamp(now)
                done.append(f"{word} {key}")
    for key in [k for k in known if k not in found]:
        mine = known.pop(key)
        if mine.get("told"):
            state["fixed"].append(str(mine.get("label") or key))
    if state["fixed"]:
        labels = list(dict.fromkeys(state["fixed"]))
        if raw("✅ All fine again: " + "; ".join(labels) + "."):
            state["fixed"] = []
            done.append("all fine again")
    save_state(state)
    return done


def _timer_runs(state: dict, since: datetime) -> None:
    """Reads each timer's runs since the last look: a failed run is a problem until a later run goes well."""
    from .senses import machine

    units = system.timers()
    seen, before = state["timers"], state["last_runs"]
    for unit in [*seen, *before]:
        if unit not in units:
            seen.pop(unit, None)
            before.pop(unit, None)
    for unit in units:
        last = _when(before.get(unit))
        # the looks overlap by up to a minute: a run counts once
        runs = [r for r in machine.runs(unit, finished(system.journal(unit, since))) if last is None or r.time > last]
        if not runs:
            continue
        for run in runs:
            often = last is not None and run.time - last <= OFTEN
            last = run.time
            if run.data.get("failed"):
                mine = seen.get(unit)  # failing already
                at = _stamp(run.time)
                seen[unit] = {"first": (mine.get("first") or mine.get("at") or at) if mine else at, "at": at,
                              "fails": int(mine.get("fails") or 1) + 1 if mine else 1, "often": often, "text": run.text}
            else:
                seen.pop(unit, None)
        before[unit] = last.isoformat()


def finished(text: str) -> str:
    """The journal up to the end of the last run that ended: a run still going (the tick reading its own journal)
    says nothing yet about whether the unit works."""
    from .senses import machine

    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if machine.FINISHED in lines[i] or machine.FAILED in lines[i]:
            return "\n".join(lines[:i + 1])
    return ""


def problems(store: Store, schedule, now: datetime, state: dict) -> dict[str, tuple[str, str]]:
    """key -> (what to say, a short name for "all fine again")."""
    out: dict[str, tuple[str, str]] = {}
    for unit, run in state["timers"].items():
        own = unit == "black-box-tick.service"
        fails = int(run.get("fails") or 1)
        if fails < 2 and (own or run.get("often")):
            continue
        out[f"timer:{unit}"] = _timer_text(store, unit, run, fails, now), "my own work" if own else _name(unit)
    for path, name, free, total in _disks():
        limit = min(total * LOW_SHARE, LOW_BYTES)
        if free < limit * (ROOM_AGAIN if f"disk:{path}" in state["problems"] else 1):
            out[f"disk:{path}"] = (f"{name} is almost full: {free / 1e9:.1f} GB free ({free / total:.0%}). Once it is full, "
                                   "nothing new can be saved. Old downloads, caches or recordings can go.",
                                   f"space on {name[0].lower()}{name[1:]}")
    if system.unit_state(PRESENCE) == "failed":
        out["presence"] = ("I can't see any more when you're at the computer, so the journal can only guess it. Nothing to "
                           "do from your phone: it starts again when you next log in.", "seeing when you're at the computer")
    if settings := _settings():
        out["settings"] = settings
    woke = _when(state.get("woke"))
    waking = woke is not None and woke <= now < woke + WAKING
    # Just after waking the mail hasn't had its chance yet (the Wi-Fi may not be back): only what was told stays
    out.update({k: v for k, v in _mail(store, now).items() if not waking or k in state["problems"]})
    if unavailable := _claude(store, now, state):
        out["claude"] = unavailable
    out.update(_calendars(store, now, state))
    from . import texts

    if signal := texts.problem(now):
        out["signal"] = (signal, "messages over Signal")
    backup = _backup(store, schedule, now, state)
    if backup:
        out["backup"] = backup
    return out


def _name(unit: str) -> str:
    return unit.removesuffix(".service")


def _timer_text(store: Store, unit: str, run: dict, fails: int, now: datetime) -> str:
    since = _when(run.get("first") if fails > 1 else run.get("at"))
    when = travel.show(since, store.root, now) if since else ""
    if fails > 1:
        times = "twice" if fails == 2 else f"{fails} times"
        how = f"has failed {times} in a row" + (f", since {when}" if when else "")
    else:
        how = "failed" + (f" at {when}" if when else "")
    name = _name(unit)
    said = str(run.get("text") or "").removeprefix(f"{name} ran and failed").lstrip(": ")[:200].rstrip(". ")
    said = f": {said}." if said else "."
    if name == "black-box-tick":
        return f"My own work every minute {how}{said} Reminders, the brief and mail alerts may come late or not at all."
    return f"The scheduled job {name} {how}{said} It runs again at its next time, and I'll say so when it works."


def _disks() -> list[tuple[str, str, int, int]]:
    """(path, what to call it, free bytes, total bytes) of each disk that matters."""
    found, seen = [], set()
    for path in ("/", str(Path.home())):
        usage = system.disk(path)
        if usage is None or usage[0] in seen or not usage[2]:
            continue
        seen.add(usage[0])
        found.append((path, usage[1], usage[2]))
    names = ["The computer's disk"] if len(found) == 1 else ["The system's disk", "The disk with your own files"]
    return [(path, name, free, total) for (path, free, total), name in zip(found, names)]


def _settings() -> tuple[str, str] | None:
    from .config import ConfigError, load_config

    try:
        wrong = load_config().wrong
    except ConfigError as exc:
        line = re.search(r"at line (\d+)", str(exc))
        return ("My settings file (config.toml) has a mistake in it" + (f", on line {line[1]}" if line else "")
                + ", so I can't sort mail, make backups or read the calendar until it is put right.", "my settings")
    if not wrong:
        return None
    return f"I'm leaving out part of my settings file (config.toml): {'; '.join(wrong)}.", "my settings"


def _mail(store: Store, now: datetime) -> dict[str, tuple[str, str]]:
    from . import mail

    try:
        accounts = mail.load_accounts()
    except mail.MailError as exc:
        log.warning("the mail accounts can't be read: %s", exc)
        return {"mail": ("I can't read the list of your mail accounts, so no new mail reaches you here. Look there yourself "
                         "until it is put right at the computer.", "mail")}
    out = {}
    states = mail.read_state()["accounts"]
    for account in accounts:
        mine = states.get(account.address) or {}
        checked = _when(mine.get("checked"))
        if checked is None or now - checked < MAIL_STALE or mail.told_unread(mine):  # mail.py told them
            continue
        why = _mail_error(str(mine.get("error") or "")) if mine.get("ok") is False else ""
        out[f"mail:{account.address}"] = (
            f"I haven't been able to read the mail to {account.short} since {travel.show(checked, store.root, now)}{why}. "
            "Look there yourself for now. I keep trying, and nothing gets lost.", f"mail to {account.short}")
    return out


def _mail_error(error: str) -> str:
    """Why, when it says something to somebody on a phone. The error itself is in `black-box doctor`."""
    if "couldn't be reached" in error:
        return ": the computer can't reach Gmail"
    if "refused the app password" in error:
        return ": Google refuses my password for it, which has to be replaced at the computer"
    return ""


def _claude(store: Store, now: datetime, state: dict) -> tuple[str, str] | None:
    """Claude unavailable for a while with mail waiting for it. Nothing breaks for good, so it is said, and later that all
    is fine, only by day where the owner is."""
    from . import checks, claude_up, giving_way, mail

    known = state["problems"].get("claude")
    told = known and known.get("told")
    here = travel.local(now, travel.owner_zone(store.root, now))
    if not DAYTIME[0] <= here.hour < DAYTIME[1]:
        return (known["text"], known["label"]) if told else None
    why = claude_up.away()
    waiting = len(mail.waiting_for_sorting(store.root, now)) if why else 0
    if not why or not waiting and not told:
        return None
    limit = giving_way.paused(now) if why == claude_up.WHY["limit"] else None
    if limit and not told and giving_way.told_before(limit, now, "limit"):
        return None  # that said the mail waits too
    if limit:
        why += giving_way.until_text(store, limit, now)
    text = f"{why}, so {plural(waiting, 'email is', 'emails are')} waiting to be sorted" if waiting else why
    if limit and waiting and (held := checks.held(store, now)):
        text += f" and {giving_way.checks_text([h['name'] for h in held])} {'is' if len(held) == 1 else 'are'} paused"
    return f"{text}. " + ("Signing in again can only be done at the computer. Nothing gets lost: the mail is sorted after that."
                          if "signed out" in why else "It is tried again by itself, and nothing gets lost."), "Claude"


NO_CALENDAR = {"gone": "its iCal address doesn't exist any more", "refused": "its iCal address refuses me",
               "page": "its iCal address gives something that isn't a calendar, such as a sign-in page"}


def _calendars(store: Store, now: datetime, state: dict) -> dict[str, tuple[str, str]]:
    """iCal addresses that stopped working, which only the owner can put right. New ones are said by day where they are."""
    from . import calendar, mail
    from .config import ConfigError, load_config

    told = {k: (v["text"], v["label"]) for k, v in state["problems"].items() if k.startswith("calendar:") and v.get("told")}
    here = travel.local(now, travel.owner_zone(store.root, now))
    if not DAYTIME[0] <= here.hour < DAYTIME[1]:
        return told
    try:
        urls = load_config().calendar_ics
    except ConfigError:
        return told  # told as such
    out = {}
    for n, url in enumerate(urls, 1):
        if not (wrong := calendar.broken(url)):
            continue
        name = mail.clean_line(wrong["name"], 60)
        which = "your calendar" if len(urls) == 1 else f'your calendar "{name}"' if name else \
            f"one of your calendars (number {n} in calendar_ics)"
        made = wrong["copy"]
        instead = (f"I use the copy from {travel.show(made, store.root, now)} for a week at most, so what has changed since "
                   "then is missing.") if made else "What is in it is missing from everything I tell you."
        out[f"calendar:{calendar._copy(url).stem}"] = (
            f"I can't read {which}: {NO_CALENDAR.get(wrong['why'], NO_CALENDAR['page'])}. {instead} Copy the address again "
            "from the calendar's own settings and put it in calendar_ics in my settings file (config.toml) at the computer.",
            f"reading {which}")
    return out


def _backup(store: Store, schedule, now: datetime, state: dict) -> tuple[str, str] | None:
    """With backup_dir set and the backup job on: no backup newer than BACKUP_WITHIN is a problem. The folder itself
    isn't looked in: it may be on another computer, which only the backup may wake (backup.py keeps when it was)."""
    from . import backup
    from .config import ConfigError, load_config

    try:
        cfg = load_config()
    except ConfigError:
        return None  # told as such
    state.pop("backup", None)
    if not cfg.backup_dir or schedule.jobs()["backup"].get("off"):
        return None
    newest, failed = backup.last(), str(backup.state().get("failed") or "")
    if newest is not None and now - newest < BACKUP_WITHIN or newest is None and not failed:
        return None  # or it hasn't had its first night yet
    return ((f"No backup since {travel.show(newest, store.root, now)}." if newest else "No backup yet.")
            + (" The folder they go to can't be reached: the disk or computer it is on may be off."
               if failed.startswith(backup.NOT_THERE) else f" {failed}" if failed else "")
            + " Everything is still on this computer, and I try again every night.", "backups")


# the Sunday house report

def house_report(store: Store, schedule, now: datetime) -> str:
    """A few lines on how the computer is: up how long, disk, timers this week, backups, mail, updates."""
    lines: list[str] = []
    open_ = [str(p.get("label") or k) for k, p in read_state()["problems"].items() if p.get("told")]
    if open_:
        lines.append("Not right: " + "; ".join(open_))
    up = system.uptime()
    if up is not None:
        days, hours = int(up // 86400), int(up % 86400 // 3600)
        lines.append(f"The computer has been on for {plural(days, 'day')}" if days else
                     f"The computer restarted {plural(hours, 'hour')} ago" if hours else "The computer has just restarted")
    disks = _disks()
    lines += [f"{name if len(disks) > 1 else 'Disk'}: {free / 1e9:.0f} GB free ({free / total:.0%})"
              for _, name, free, total in disks]
    lines.append(_week_timers(now))
    from .config import ConfigError, load_config

    try:
        backups = load_config().backup_dir
    except ConfigError:
        backups = ""  # it is under "Not right"
    if backups:
        from . import backup

        newest = backup.last()
        lines.append(f"Last backup: {travel.show(newest, store.root, now)}" if newest else "No backup made yet")
    else:
        lines.append("Backups are off")
    from . import mail

    try:
        checks = mail.status(now) if mail.load_accounts() else []
    except Exception:  # noqa: BLE001 - the rest of the report still goes
        checks = []
    if checks:
        bad = [line for ok, line in checks if not ok]
        lines.append("Mail: " + ("every account is read" if not bad else "; ".join(bad)))
    from . import giving_way, usage

    lines += [line for line in (giving_way.report_line(store, now), usage.week_line(now)) if line]
    pending = system.updates()
    if pending is not None:
        lines.append(f"{plural(pending, 'update')} waiting" if pending else "No updates waiting")
    head = "all is well" if not open_ else f"{plural(len(open_), 'thing')} to put right"
    return f"🏠 House report: {head}.\n" + "\n".join(f"- {line}" for line in lines)


def _week_timers(now: datetime) -> str:
    from .senses import machine

    fine, failed = 0, []
    for unit in system.timers():
        if unit == "black-box-tick.service":
            continue  # every minute: its failures are told as they happen
        runs = machine.runs(unit, finished(system.journal(unit, now - timedelta(days=7))))
        if not runs:
            continue
        bad = sum(1 for r in runs if r.data.get("failed"))
        if bad:
            failed.append(f"{_name(unit)} failed {bad} of {len(runs)} times")
        else:
            fine += 1
    if not fine and not failed:
        return "Scheduled jobs: none ran this week"
    return "Scheduled jobs: " + "; ".join([*([f"{fine} fine"] if fine else []), *failed])
