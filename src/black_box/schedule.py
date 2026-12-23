"""Reminders and the daily jobs (brief, digest, diary, the evening check-in, the mail digest), run by
`black-box tick` once a minute.

Reminders live in ``reminders.json`` and job times in ``schedule.json`` in the data folder, so both are versioned
with everything else. When each job last ran is kept in ``tick.json`` in the config folder, outside the data. A reminder or a job
whose time passed while the computer was off or asleep runs at the next tick, and says it is late.
A job that fails is tried again RETRY_AFTER, within its late limit, and only then given up and told, once and by day.
A job that has never run starts from its next time instead (``<job>.since`` in tick.json).

Times: the jobs that talk to the owner (the brief, the check-in, the digests...) run at their HH:MM where the owner
is (travel.owner_zone); the computer's own jobs (PC_TIME: the diary, the profile, the backup) at its own clock. A
reminder's "when" is wall-clock time in its "tz" (the owner's zone when it was set; none, in reminders from before
travel mode, means the computer's). Everything else here (now, tick.json) is the computer's local time, no zone.
"""

from __future__ import annotations

import calendar
import json
import logging
import os
import shutil
import subprocess
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from . import taps, travel
from .store import FilingError, Store

REPEATS = ("", "daily", "weekdays", "weekly", "monthly", "yearly")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
JOBS = {
    "brief": {"at": "09:00", "days": "daily"},
    "digest": {"at": "18:00", "days": "sun"},
    "diary": {"at": "23:45", "days": "daily"},
    "profile": {"at": "17:00", "days": "sun"},
    "backup": {"at": "03:00", "days": "daily"},
    "checkin": {"at": "20:00", "days": "daily"},  # asks for a few lines about the day
    "nudge": {"at": "22:00", "days": "daily"},  # asks again, only if nothing arrived since the check-in
    "mail": {"at": "19:30", "days": "daily"},  # the evening mail digest: what came since the morning brief
    "house": {"at": "18:00", "days": "sun"},  # the house report: how the computer is (caretaker.py)
    "money": {"at": "10:00", "days": "daily"},  # looks whether to say what leaves the account; once a month it does
}
# On the computer's clock wherever you are: the journal page is about the computer's day, and the backup and the
# profile are housekeeping. Every other job (and any new one) follows you.
PC_TIME = ("diary", "profile", "backup")
SKIPS_WITH = {"checkin": ("nudge",)}  # "not tonight" for the check-in means no asking again at 22:00 either
LATE_LIMIT = timedelta(hours=12)  # a job missed by more than this is skipped, not run late (no 9 am brief at 10 pm)
# The journal sends nothing, so it can't arrive at an odd hour: after a night with the laptop shut, yesterday's page
# is written the next afternoon instead of never
QUIET_LATE_LIMIT = {"diary": timedelta(hours=36)}
# "Good morning" makes no sense in the evening: a brief more than 3 hours late waits for tomorrow's
JOB_LATE_LIMIT = {**QUIET_LATE_LIMIT, "brief": timedelta(hours=3), "mail": timedelta(hours=3),
                  "money": timedelta(hours=11),
                  "backup": timedelta(hours=2)}  # at night or not at all: it may go to a computer in use by day
RETRY_AFTER = (timedelta(minutes=10), timedelta(minutes=20), timedelta(minutes=30))  # an hour in all
SAY_HOURS = (9, 22)  # that a job was given up is said between these hours where the owner is
SAY_FOR = timedelta(days=2)  # and tried this long
NAMES = {"brief": "the morning brief", "digest": "the Sunday digest", "diary": "the journal page",
         "profile": "the weekly update of your profile", "backup": "the nightly backup", "checkin": "the evening check-in",
         "nudge": "the second check-in", "mail": "the evening mail digest", "house": "the Sunday house report",
         "money": "the message about what leaves your account"}
CHAT = "black-box"
log = logging.getLogger(__name__)


def parse_when(text: str, now: datetime | None = None) -> datetime:
    """YYYY-MM-DDTHH:MM or YYYY-MM-DD HH:MM (local time). A bare date means 09:00 that day."""
    text = str(text).strip().replace(" ", "T", 1)
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        raise FilingError(f"when must be YYYY-MM-DDTHH:MM in local time, not {text!r}") from None
    if len(text) <= 10:
        when = when.replace(hour=9)
    return when.replace(second=0, microsecond=0, tzinfo=None)


def parse_days(text: str) -> str:
    """daily, weekdays, weekends, or days like "mon,wed,fri". Returns the cleaned form."""
    text = text.strip().casefold().replace(" ", "")
    if text in ("daily", "weekdays", "weekends"):
        return text
    days = [d[:3] for d in text.split(",") if d]
    if not days or any(d not in DAYS for d in days):
        raise FilingError(f"days must be daily, weekdays, weekends or days like mon,wed,fri; not {text!r}")
    return ",".join(sorted(set(days), key=DAYS.index))


def runs_on(days: str, day: date) -> bool:
    if days == "daily":
        return True
    if days == "weekdays":
        return day.weekday() < 5
    if days == "weekends":
        return day.weekday() >= 5
    return DAYS[day.weekday()] in days.split(",")


def next_repeat(when: datetime, repeat: str, anchor: int = 0) -> datetime:
    """The next time after `when`. `anchor` is the day of the month a monthly or yearly reminder was set for, so the
    31st comes back as the 31st after a shorter month, and 29 February after a year without one."""
    anchor = anchor or when.day
    if repeat == "daily":
        return when + timedelta(days=1)
    if repeat == "weekdays":
        nxt = when + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt
    if repeat == "weekly":
        return when + timedelta(weeks=1)
    if repeat == "monthly":
        month = when.month % 12 + 1
        year = when.year + (when.month == 12)
        return when.replace(year=year, month=month, day=min(anchor, calendar.monthrange(year, month)[1]))
    if repeat == "yearly":
        year = when.year + 1
        return when.replace(year=year, day=min(anchor, calendar.monthrange(year, when.month)[1]))
    raise ValueError(repeat)


def _first_time(at: datetime, repeat: str, anchor: int, here: datetime) -> datetime:
    """When a repeating reminder first goes off, given the time asked for: not in the past, and for one on weekdays not in a
    weekend. One that doesn't repeat stays as it is."""
    while repeat and (at < here or repeat == "weekdays" and at.weekday() >= 5):
        at = next_repeat(at, repeat, anchor)
    return at


class Schedule:
    def __init__(self, store: Store, ran_path: Path | None = None):
        from .config import config_dir

        self.store = store
        self.root = store.root
        self.ran_path = ran_path or config_dir() / "tick.json"

    # reminders

    def reminders(self, include_done: bool = False, strict: bool = False) -> list[dict]:
        """The reminders. strict (for code that writes the file back) raises when the file is broken; otherwise a
        broken file reads as no reminders, so the brief and questions about a day still work."""
        items = _read_json(self.root / "reminders.json", [], strict=strict)
        if not isinstance(items, list):
            if strict:
                raise FilingError("reminders.json should hold a list. Fix or move it; black-box won't overwrite it.")
            items = []
        good = [r for r in items if _well_formed(r)]
        if strict and len(good) != len(items):
            raise FilingError("reminders.json has an entry without an id, a text and a valid time. Fix or remove "
                              "it; black-box won't overwrite the file.")
        return [r for r in good if include_done or not r.get("done")]

    def remind(self, when: str, text: str, repeat: str = "", now: datetime | None = None,
               until_done: bool = False, about: str = "") -> dict:
        """Sets a reminder. With until_done (something to do, not an appointment) it is asked again each day, then
        each week, until the owner says it is done; a repeating one comes back by itself anyway. about is the name in
        it (an account, a person, a shop) that the owner has to mention for it to be ticked off: see said.py."""
        now = now or datetime.now()
        if not text.strip():
            raise FilingError("a reminder needs text")
        from .redact import redact

        text = redact(text)
        about = " ".join(about.split())
        if about:
            from .said import names

            given = [n.strip() for n in about.split(",") if n.strip()]
            about = ", ".join(n for n in given if names(n, text))
            if given and not about:
                about = ", ".join(given)
                raise FilingError(f"about must be names that are in the text, and {about!r} isn't")
        if repeat not in REPEATS:
            raise FilingError(f"repeat must be one of {', '.join(r or '(none)' for r in REPEATS)}")
        where = self.owner_zone(now)  # "tomorrow at 10" means 10 where the owner is now
        here = travel.local(now, where)
        at = parse_when(when)
        if at < here - timedelta(minutes=1) and not repeat:
            raise FilingError(f"{at:%Y-%m-%d %H:%M} has passed (it is now {here:%Y-%m-%d %H:%M})")
        anchor = at.day  # monthly and yearly reminders keep this day of the month (31st, 29 Feb) where it exists
        at = _first_time(at, repeat, anchor, here)
        item = {"id": uuid.uuid4().hex[:6], "when": at.isoformat(timespec="minutes"), "text": text.strip(),
                "repeat": repeat, "day": anchor, "created": now.isoformat(timespec="minutes"), "done": False,
                "tz": travel.zone_key(where), **({"until_done": True} if until_done and not repeat else {}),
                **({"about": about} if about else {})}
        with self.store.locked():  # read, change and write back with nobody else in between
            items = self.reminders(include_done=True, strict=True)
            items.append(item)
            self._save_reminders(items, f"Reminder for {at:%Y-%m-%d %H:%M}: {text.strip()[:60]}")
        try:
            from . import said

            said.made(item["id"], now)  # "undo that" right after it is about this one, however it was set
        except OSError as exc:
            log.warning("a new reminder couldn't be noted: %s", exc)
        return item

    def finish(self, rid: str, now: datetime | None = None, said: str | None = None) -> dict:
        """The owner did it. A repeating reminder isn't ended by that: its next time comes as usual. said (from the
        chat): the owner's words, which must fit this reminder; they are kept with it and shown to the owner."""
        with self.store.locked():
            items = self.reminders(include_done=True, strict=True)
            item = next((r for r in items if r["id"] == rid.strip() and not r.get("done")), None)
            if item is None:
                raise FilingError(f"no open reminder with id {rid!r}")
            if item.get("repeat"):
                raise FilingError("that one repeats, so there is nothing to finish: cancel_reminder ends it for good")
            if said is not None:
                item["said"] = _checked(item, items, said, now=now)
            item.update(done=True, finished=(now or datetime.now()).isoformat(timespec="minutes"))
            self._save_reminders(items, f"Did it: {item['text'][:60]}")
        return item

    def reopen(self, rid: str = "", now: datetime | None = None) -> dict:
        """Brings back a reminder that was ticked off or cancelled, or the words one had before it lost some. With no
        id, the last one that happened to."""
        now = now or datetime.now()
        where = self.owner_zone(now)
        here = travel.local(now, where)
        with self.store.locked():
            items = self.reminders(include_done=True, strict=True)

            def changed(r: dict) -> str:
                return str(r.get("finished") or "") if r.get("done") else str((r.get("was") or {}).get("at") or "")

            could = [r for r in items if changed(r) and rid.strip() in ("", r["id"])]
            if not could:
                raise FilingError(f"no reminder with id {rid!r} was ticked off, cancelled or shortened" if rid else
                                  "no reminder was ticked off, cancelled or shortened")
            item = max(could, key=changed)
            if item.get("done"):
                for key in ("finished", "cancelled", "said", "told"):
                    item.pop(key, None)
                item["done"] = False
                at = datetime.fromisoformat(item["when"])
                if moment_of(item) <= travel.aware(now, travel.pc_zone()):
                    at = datetime.combine(here.date(), at.time())
                    at += timedelta(days=1 if at <= here else 0)
                    at = _first_time(at, item.get("repeat") or "", at.day, here)
                    item.update(when=at.isoformat(timespec="minutes"), tz=travel.zone_key(where))
            else:
                item["text"] = item.pop("was")["text"]
            self._save_reminders(items, f"Open again: {item['text'][:60]}")
        return item

    def ticked_off(self, now: datetime) -> list[str]:
        """What was ticked off in the last day on no more than a "done" or a "yes", for the brief, so a wrong one is
        seen. Left out: what they named themselves (the chat confirmed that already), and what a reminder still open
        about the same thing says, or has said."""
        from .said import ANSWERS, telling

        items = self.reminders(include_done=True)
        about = set().union(*(_about(r) for r in items if not r.get("done")))
        start = (now - timedelta(days=1)).isoformat(timespec="minutes")
        return [_ticked(r) for r in items if r.get("done") and r.get("said") and not r.get("told")
                and not r.get("cancelled") and str(r.get("finished") or "") > start and not _about(r) & about
                and not telling(str(r["said"])) - ANSWERS]

    def cancel(self, rid: str, said: str | None = None, now: datetime | None = None) -> dict:
        with self.store.locked():
            items = self.reminders(include_done=True, strict=True)
            for item in items:
                if item["id"] == rid.strip() and not item.get("done"):
                    if said is not None:
                        item["said"] = _checked(item, items, said, closing=False, now=now)
                    item["done"] = True
                    item["cancelled"] = True
                    item["finished"] = (now or datetime.now()).isoformat(timespec="minutes")
                    self._save_reminders(items, f"Cancelled reminder: {item['text'][:60]}")
                    return item
        raise FilingError(f"no open reminder with id {rid!r}")

    def change(self, rid: str, when: str = "", text: str = "", now: datetime | None = None,
               said: str | None = None) -> dict:
        """Move an open reminder to a new time or give it new words, keeping its id and how it repeats. said (from the
        chat): the owner's words, which must fit this reminder when the new words leave out something it said."""
        if not when.strip() and not text.strip():
            raise FilingError("give the new time or the new text")
        now = now or datetime.now()
        where = self.owner_zone(now)
        here = travel.local(now, where)
        with self.store.locked():
            items = self.reminders(include_done=True, strict=True)
            item = next((r for r in items if r["id"] == rid.strip() and not r.get("done")), None)
            if item is None:
                raise FilingError(f"no open reminder with id {rid!r}")
            if text.strip():
                from .redact import redact
                from .said import telling

                text = redact(text).strip()
                # only taking something out needs their word for it: a new address or name is a correction
                if said is not None and telling(item["text"]) - telling(text) and not telling(text) - telling(item["text"]):
                    words = _checked(item, items, said, closing=False, now=now)
                    item["was"] = {"text": item["text"], "said": words, "at": now.isoformat(timespec="minutes")}
                elif said is not None and text != item["text"]:  # kept for "put it back", with no need to mention it
                    item["was"] = {"text": item["text"], "told": True, "at": now.isoformat(timespec="minutes")}
                item["text"] = text
            if when.strip():
                repeat = item.get("repeat") or ""
                at = parse_when(when)
                if at < here - timedelta(minutes=1) and not repeat:
                    raise FilingError(f"{at:%Y-%m-%d %H:%M} has passed (it is now {here:%Y-%m-%d %H:%M})")
                anchor = at.day
                at = _first_time(at, repeat, anchor, here)
                item.update(when=at.isoformat(timespec="minutes"), day=anchor, tz=travel.zone_key(where))
            self._save_reminders(items, f"Changed reminder: {item['text'][:60]}")
        return item

    def due(self, now: datetime) -> list[dict]:
        moment = travel.aware(now, travel.pc_zone())
        return [r for r in self.reminders() if moment_of(r) <= moment]

    def local_when(self, item: dict, now: datetime | None = None) -> datetime:
        """A reminder's time as the owner reads it now: wall-clock time where they are, no zone."""
        return travel.local(moment_of(item), self.owner_zone(now))

    def follow(self, where, now: datetime) -> int:
        """The owner moved to `where`: each open repeating reminder moves there at the same clock time ("pills at
        8" stays at 8), unless that moment has passed there, in which case this one goes out as it was and the next
        follows. One-off reminders stay where they were set. Returns how many moved."""
        moment = travel.aware(now, travel.pc_zone())
        name = travel.zone_key(where)
        moved = 0
        with self.store.locked():
            items = self.reminders(include_done=True, strict=True)
            for item in items:
                if item.get("done") or not item.get("repeat") or item.get("tz") == name:
                    continue
                wall = datetime.fromisoformat(item["when"])
                if travel.aware(wall, where) > moment:
                    item["tz"] = name
                    moved += 1
            if moved:
                self._save_reminders(items, f"Repeating reminders moved to {name}", commit=False)
        return moved

    def owner_zone(self, now: datetime | None = None):
        return travel.owner_zone(self.root, now)

    def zone_for(self, job: str, now: datetime | None = None):
        """The clock a job's HH:MM is on: the computer's for PC_TIME, else the owner's."""
        return travel.pc_zone() if job in PC_TIME else self.owner_zone(now)

    def _save_reminders(self, items: list[dict], message: str, commit: bool = True) -> None:
        items.sort(key=lambda r: (r.get("done", False), moment_of(r).astimezone(travel.ZoneInfo("UTC")).isoformat()))
        with self.store.locked():
            _write_json(self.root / "reminders.json", items)
            if commit:
                self.store.commit(message)

    # job times

    def jobs(self) -> dict[str, dict[str, str]]:
        """Each job's settings. A hand-edited schedule.json with the wrong shape falls back to the defaults, entry
        by entry, so one bad value doesn't stop every job."""
        saved = _read_json(self.root / "schedule.json", {})
        if not isinstance(saved, dict):
            log.warning("schedule.json should hold an object; using the default job times")
            saved = {}
        out = {}
        for name, default in JOBS.items():
            mine = saved.get(name)
            entry = {**default, **(mine if isinstance(mine, dict) else {})}
            for key in ("at", "days"):
                if not isinstance(entry.get(key), str):
                    entry[key] = default[key]
            if "skip" in entry and not isinstance(entry["skip"], list):
                entry.pop("skip")
            elif "skip" in entry:
                entry["skip"] = [d for d in entry["skip"] if isinstance(d, str)]
            out[name] = entry
        return out

    def brief_voice(self, default: bool = False) -> bool:
        """Whether the morning brief also goes as a voice message: the chat's choice, else ``default`` (config)."""
        saved = _read_json(self.root / "schedule.json", {})
        voice = _entry(saved, "brief").get("voice") if isinstance(saved, dict) else None
        return voice if isinstance(voice, bool) else default

    def set_brief_voice(self, on: bool) -> bool:
        with self.store.locked():
            saved = _saved_jobs(self.root / "schedule.json")
            saved["brief"] = {**_entry(saved, "brief"), "voice": bool(on)}
            _write_json(self.root / "schedule.json", saved)
            self.store.commit("brief: voice " + ("on" if on else "off"))
        return bool(on)

    def set_job(self, job: str, at: str = "", days: str = "", off: bool = False) -> dict[str, object]:
        """Turning the check-in off takes its nudge with it, and turning it on again brings that back. A nudge that was
        turned off by itself stays off."""
        if job not in JOBS:
            raise FilingError(f"job must be one of {', '.join(JOBS)}")
        with self.store.locked():
            saved = _saved_jobs(self.root / "schedule.json")
            was_off = bool(_entry(saved, job).get("off"))
            for other in SKIPS_WITH.get(job, ()):
                entry = {**JOBS[other], **_entry(saved, other)}
                if off and not was_off and not entry.get("off"):
                    entry.update(off=True, off_with=job)
                elif not off and entry.get("off_with") == job:
                    entry.pop("off", None)
                    entry.pop("off_with")
                else:
                    continue
                saved[other] = entry
            return self._set_job(saved, job, at, days, off)

    def _set_job(self, saved: dict, job: str, at: str, days: str, off: bool) -> dict[str, object]:
        entry = {**JOBS[job], **_entry(saved, job)}
        if at:
            if _clock(at) is None:
                raise FilingError(f"at must be HH:MM, not {at!r}")
            entry["at"] = "{:02d}:{:02d}".format(*_clock(at))
        if days:
            entry["days"] = parse_days(days)
        entry.pop("off_with", None)
        entry["off"] = bool(off)
        if not entry["off"]:
            entry.pop("off")
        saved[job] = entry
        with self.store.locked():
            _write_json(self.root / "schedule.json", saved)
            self.store.commit(f"{job}: " + ("off" if off else f"{entry['at']} {entry['days']}"))
        return entry

    def skip(self, job: str, day: date, undo: bool = False, now: datetime | None = None) -> list[str]:
        """Skip a job on one day only ("not tonight"), or with undo, run it again that day. Skipping the check-in
        skips that day's nudge too. Returns the job's skipped days from today on; older ones are dropped."""
        if job not in JOBS:
            raise FilingError(f"job must be one of {', '.join(JOBS)}")
        today = travel.local(now or datetime.now(), self.zone_for(job, now)).date().isoformat()
        if day.isoformat() < today:
            raise FilingError(f"{day.isoformat()} has passed (today is {today})")
        names = [job, *SKIPS_WITH.get(job, ())]
        with self.store.locked():
            saved = _saved_jobs(self.root / "schedule.json")
            for name in names:
                entry = {**JOBS[name], **_entry(saved, name)}
                days = {d for d in entry.get("skip") or [] if isinstance(d, str) and d >= today}
                if undo:
                    days.discard(day.isoformat())
                else:
                    days.add(day.isoformat())
                entry["skip"] = sorted(days)
                if not entry["skip"]:
                    entry.pop("skip")
                saved[name] = entry
            _write_json(self.root / "schedule.json", saved)
            self.store.commit(f"{job}: " + ("on again" if undo else "skipped") + f" on {day.isoformat()}")
        return self.jobs()[job].get("skip", [])

    def jobs_due(self, now: datetime) -> list[tuple[str, datetime]]:
        """Jobs whose time today has passed and that haven't run since. Missed by over LATE_LIMIT (or the
        job's own JOB_LATE_LIMIT), or skipped for that day: not run."""
        last = self._ran()
        due: list[tuple[str, datetime]] = []
        pc, owner = travel.pc_zone(), self.owner_zone(now)
        for name, entry in self.jobs().items():
            hm = _clock(entry.get("at", ""))
            if entry.get("off") or hm is None:
                continue
            try:
                when = self._due_at(name, entry, hm, last, now, pc if name in PC_TIME else owner)
            except Exception:  # noqa: BLE001 - one job's odd settings don't stop the others
                log.exception("couldn't tell whether job %s is due", name)
                continue
            if when is not None:
                due.append((name, when))
        return due

    def _due_at(self, name: str, entry: dict, hm: tuple[int, int], last: dict, now: datetime,
                where=None) -> datetime | None:
        """The time (the computer's, no zone) the job is due for, or None. `where` is the zone its HH:MM is in. At
        home that is plain clock arithmetic, as it always was; away, each day's HH:MM there is turned into a real
        moment (summer time included) and compared with now."""
        pc = travel.pc_zone()
        where = where or pc
        home = travel.same(where, pc)
        moment = now if home else travel.aware(now, pc)
        today = now.date() if home else moment.astimezone(where).date()
        limit = JOB_LATE_LIMIT.get(name, LATE_LIMIT)
        for back in (0, 1):  # today's, or yesterday's if it is still within the late limit
            day = today - timedelta(days=back)
            wall = datetime.combine(day, datetime.min.time()).replace(hour=hm[0], minute=hm[1])
            at = wall if home else travel.aware(wall, where)
            if not runs_on(entry.get("days", "daily"), day) or at > moment or moment - at > limit:
                continue
            at = at if home else travel.pc_time(at)
            ran = last.get(name, "")
            ran = ran if isinstance(ran, str) else ""
            if name not in last:  # never run: it starts from the first time after the tick first saw it
                since = last.get(f"{name}.since")
                if not isinstance(since, str) or at.isoformat(timespec="minutes") < since:
                    break
            if ran < at.isoformat(timespec="minutes") and day.isoformat() not in (entry.get("skip") or []) \
                    and not _ran_that_day(name, last, day, where):
                return at
            break
        return None

    def status(self, now: datetime | None = None) -> dict[str, dict]:
        """Each job's settings, the scheduled time it last ran for, and when it next runs (None when off). A job
        whose time has passed but that hasn't run yet has due_now, and next is that time: the next tick runs it."""
        now = (now or datetime.now()).replace(second=0, microsecond=0)
        due = dict(self.jobs_due(now))
        out: dict[str, dict] = {}
        pc, owner = travel.pc_zone(), self.owner_zone(now)
        for name, entry in self.jobs().items():
            where = pc if name in PC_TIME else owner
            here = travel.local(now, where)
            last = self.last_ran(name)
            last = travel.local(last, where) if last else None
            info = {**entry, "last_ran": last.isoformat(timespec="minutes") if last else None,
                    "tz": travel.zone_name(where), "clock": "computer" if name in PC_TIME else "owner"}
            skips = [d for d in entry.get("skip") or [] if d >= here.date().isoformat()]
            info.pop("skip", None)
            if skips:
                info["skip"] = skips
            if name in due:
                info["next"] = travel.local(due[name], where).isoformat(timespec="minutes")
                info["due_now"] = True
            else:
                info["next"] = _next_run(entry, here, lambda day, job=name, on=where: self.ran_for(job, day, on))
            out[name] = info
        return out

    def ran_for(self, job: str, day: date, where) -> bool:
        """Whether the job already ran for this day, on the clock its time is on."""
        return _ran_that_day(job, self._ran(), day, where)

    def last_ran(self, job: str) -> datetime | None:
        """The scheduled time the job last ran for, or None."""
        try:
            return datetime.fromisoformat(self._ran().get(job, ""))
        except (TypeError, ValueError):
            return None

    def last_sent(self, job: str) -> datetime | None:
        """When the job's message last actually went out (later than its time when it ran late), or None."""
        try:
            return datetime.fromisoformat(self._ran().get(f"{job}.sent", ""))
        except (TypeError, ValueError):
            return None

    def _ran(self) -> dict:
        """tick.json: when each job last ran. Anything but an object in it reads as nothing run yet."""
        last = _read_json(self.ran_path, {})
        return last if isinstance(last, dict) else {}

    def mark_ran(self, job: str, at: datetime, sent: datetime | None = None) -> None:
        last = self._ran()
        last[job] = at.isoformat(timespec="minutes")
        if job in JOBS:  # the day it ran for, on its clock, so moving zones never brings the same day round again
            where = self.zone_for(job, at)
            last[f"{job}.for"] = f"{travel.local(at, where).date().isoformat()} {travel.zone_name(where)}"
        if sent is not None:
            last[f"{job}.sent"] = sent.isoformat(timespec="minutes")
        self.ran_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_json(self.ran_path, last)

    def _first_seen(self, now: datetime) -> None:
        """Notes when the tick first saw each job that has never run (a new install, or a job added in an update),
        so it starts from its next time instead of running at once for a time that passed before it existed."""
        last = self._ran()
        new = [n for n in JOBS if n not in last and not isinstance(last.get(f"{n}.since"), str)]
        if new:
            for name in new:
                last[f"{name}.since"] = now.isoformat(timespec="minutes")
            self.ran_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_json(self.ran_path, last)

    # the minute tick

    def tick(self, send: Callable[..., bool], jobs: dict[str, Callable[[datetime], str | None]],
             now: datetime | None = None, voice_jobs: frozenset[str] = frozenset()) -> list[str]:
        """Send due reminders and run due jobs. Returns what was done, for the log. What the jobs in voice_jobs
        send goes with send(text, voice=True)."""
        now = (now or datetime.now()).replace(second=0, microsecond=0)
        done: list[str] = []
        try:
            self._send_due(send, now, done)
        except Exception as exc:  # a broken reminders.json or a failed commit: say so once a day, run the jobs
            if not isinstance(exc, FilingError):
                log.exception("reminders couldn't be sent")
            try:
                today = datetime.combine(now.date(), datetime.min.time())
                told = self._ran().get("reminders-broken", "")
                log.warning("reminders couldn't be sent: %s", exc)
                if (not isinstance(told, str) or told < today.isoformat(timespec="minutes")) \
                        and send("⚠️ Something is wrong with your reminders, so some may not arrive. "
                                 "Ask me to look into it."):
                    self.mark_ran("reminders-broken", today)
            except Exception:  # noqa: BLE001 - the jobs still run
                log.exception("couldn't warn about the reminders")
        try:
            self._first_seen(now)
            due = self.jobs_due(now)
        except Exception:  # noqa: BLE001 - logged; the next tick tries again
            log.exception("couldn't tell which jobs are due")
            due = []
        for name, at in due:
            run = jobs.get(name)
            if run is None:
                continue
            try:
                self._run_job(name, run, at, now, send, done, voice=name in voice_jobs)
            except Exception:  # noqa: BLE001 - one job failing (a broken commit, tick.json) doesn't stop the rest
                log.exception("job %s couldn't be run or recorded", name)
        try:
            self._missed({name for name, _ in due}, now)
            self._say_given_up(send, now)
        except Exception:  # noqa: BLE001 - tried again next minute
            log.exception("couldn't say which jobs were given up")
        return done

    def _run_job(self, name: str, run: Callable[[datetime], str | None], at: datetime, now: datetime,
                 send: Callable[..., bool], done: list[str], voice: bool = False) -> None:
        before = self.failing(name, at)
        if str(before.get("next") or "") > now.isoformat(timespec="minutes"):
            return  # not time to try it again yet
        try:
            text = run(at)
        except Exception:
            log.exception("job %s failed", name)
            tries = int(before.get("tries") or 0) + 1
            again = now + RETRY_AFTER[tries - 1] if tries <= len(RETRY_AFTER) else None
            if again is None or again - at > JOB_LATE_LIMIT.get(name, LATE_LIMIT):
                self._give_up(name, at, now)
            else:
                self._note({f"{name}.failing": {"at": at.isoformat(timespec="minutes"), "tries": tries,
                                                "next": again.isoformat(timespec="minutes")}})
            return
        if before:
            self._note({f"{name}.failing": None})
        if text and not (send(text, voice=True) if voice else send(text)):
            return  # not marked: tried again next minute
        self.mark_ran(name, at, sent=now if text else None)
        done.append(name)

    def failing(self, job: str, at: datetime) -> dict:
        """How often the job failed for this time and when it is tried again, {} when it didn't."""
        found = self._ran().get(f"{job}.failing")
        return found if isinstance(found, dict) and found.get("at") == at.isoformat(timespec="minutes") else {}

    def _give_up(self, name: str, at: datetime, now: datetime) -> None:
        self.mark_ran(name, at)
        given_up = self._given_up() + [{"job": name, "at": at.isoformat(timespec="minutes"),
                                        "since": now.isoformat(timespec="minutes")}]
        self._note({f"{name}.failing": None, f"{name}.gave-up": at.isoformat(timespec="minutes"), "given-up": given_up})

    def _given_up(self) -> list[dict]:
        found = self._ran().get("given-up")
        return [g for g in found if isinstance(g, dict) and g.get("job") in JOBS] if isinstance(found, list) else []

    def _missed(self, due: set[str], now: datetime) -> None:
        """Gives up a failing job whose late limit passed while the computer slept. One the owner turned off, skipped or
        moved meanwhile is let go without a word."""
        for name, found in [(n, self._ran().get(f"{n}.failing")) for n in JOBS if n not in due]:
            if not isinstance(found, dict):
                continue
            try:
                at = datetime.fromisoformat(str(found.get("at")))
            except ValueError:
                at = None
            if at and now - at > JOB_LATE_LIMIT.get(name, LATE_LIMIT) and not self.jobs()[name].get("off"):
                self._give_up(name, at, now)
            else:
                self._note({f"{name}.failing": None})

    def _say_given_up(self, send: Callable[..., bool], now: datetime) -> None:
        """Tells the owner once about the jobs given up, in one message. The reason is in the log."""
        found = self._given_up()
        if not found:
            return
        where = self.owner_zone(now)
        if any(now - datetime.fromisoformat(str(g.get("since"))) > SAY_FOR for g in found):
            self._note({"given-up": [g for g in found
                                     if now - datetime.fromisoformat(str(g.get("since"))) <= SAY_FOR] or None})
            return
        if not SAY_HOURS[0] <= travel.local(now, where).hour < SAY_HOURS[1]:
            return
        lines = []
        for job, at in dict((g["job"], g.get("at")) for g in found).items():
            day = travel.local(datetime.fromisoformat(str(at)), self.zone_for(job, now))
            nxt = _next_run(self.jobs()[job], travel.local(now, self.zone_for(job, now)))
            then = f" The next one is on {datetime.fromisoformat(nxt):%a} at {nxt[11:16]}." if nxt else ""
            lines.append(f"{NAMES.get(job, 'the ' + job)} of {day:%a} {day.day} {day:%b} didn't work, after several tries."
                         + then)
        text = "\n".join(line[:1].upper() + line[1:] for line in lines)
        if send(f"⚠️ {text}" if len(lines) == 1 else "⚠️ Some of my regular jobs didn't work:\n"
                + "\n".join(f"- {line}" for line in text.split("\n"))):
            self._note({"given-up": None})

    def _note(self, what: dict) -> None:
        """Keeps these in tick.json, beside when each job ran; None takes one out."""
        last = self._ran() | what
        self.ran_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_json(self.ran_path, {k: v for k, v in last.items() if v is not None})

    def _brief_today(self, now: datetime) -> str:
        """Whether today's brief, which says birthdays, has gone out ("said"), is still to go out today ("later"), or
        doesn't today ("none"): it isn't to run, or it was given up."""
        entry = self.jobs()["brief"]
        hm = _clock(entry.get("at", ""))
        where = self.zone_for("brief", now)
        here = travel.local(now, where)
        day = here.date()
        if entry.get("off") or hm is None or not runs_on(entry.get("days", "daily"), day) \
                or day.isoformat() in (entry.get("skip") or []):
            return "none"
        last, ran = self.last_ran("brief"), self._ran()
        if last is not None and travel.local(last, where).date() == day:
            return "none" if ran.get("brief.gave-up") == ran.get("brief") else "said"
        if _ran_that_day("brief", ran, day, where):
            return "said"
        due = any(name == "brief" for name, _ in self.jobs_due(now))
        return "later" if due or (here.hour, here.minute) < hm else "none"

    def _send_due(self, send: Callable[[str], bool], now: datetime, done: list[str]) -> None:
        """Send what is due, then record it. Sending happens outside the lock (wrong-number can take a while), so
        filings from the chat never wait on it; a reminder changed or cancelled meanwhile is left as it now is."""
        moment = travel.aware(now, travel.pc_zone())
        owner = self.owner_zone(now)
        everything = self.reminders(include_done=True, strict=True)
        due = [r for r in everything if not r.get("done") and moment_of(r) <= moment]
        sent: dict[str, str] = {}  # id -> the "when" it was sent for
        told: set[str] = set()  # ids of those whose ticking off or shortening was said with them
        brief = None
        together: list[dict] = []
        for item in sorted(due, key=moment_of):
            at = moment_of(item)
            if item.get("person") and travel.local(at, owner).date() == travel.local(moment, owner).date():
                brief = brief or self._brief_today(now)
                if brief == "later":
                    continue  # the brief says the birthday: kept until it has gone out
                if brief == "said":
                    sent[item["id"]] = item["when"]  # on to next year, without a message of its own
                    continue
            together.append(item)
        if together:  # one message for all that is due this minute
            together.sort(key=lambda r: bool(r.get("until_done")))  # what is for now first, then what to do
            text, said = _message(together, everything, moment, owner)
            with taps.reminding(together):  # one to do is ticked off with a tap
                went = send(text)
            if went:  # else wrong-number is down: again next minute
                told |= said
                sent.update({r["id"]: r["when"] for r in together})
        if not sent:
            return
        with self.store.locked():
            items = self.reminders(include_done=True, strict=True)
            for item in items:
                if item["id"] in told:
                    if item.get("done"):
                        item["told"] = True
                    elif item.get("was"):
                        item["was"]["told"] = True
                if sent.get(item["id"]) != item["when"] or item.get("done"):
                    continue
                at = datetime.fromisoformat(item["when"])
                if item.get("repeat"):
                    # the next one is at the same clock time where the owner is now
                    anchor = int(item.get("day") or at.day)
                    nxt = next_repeat(at, item["repeat"], anchor)
                    while travel.aware(nxt, owner) <= moment:
                        nxt = next_repeat(nxt, item["repeat"], anchor)
                    item["when"] = nxt.isoformat(timespec="minutes")
                    if "tz" in item or not travel.same(owner, travel.pc_zone()):
                        item["tz"] = travel.zone_key(owner)
                elif item.get("until_done"):
                    _ask_again(item, at, moment, owner)
                else:
                    item["done"] = True
                done.append(f"reminder {item['id']}")
            self._save_reminders(items, "Sent due reminders")


ASK_DAILY = 7  # times a reminder is asked again each day; each week after that
ASK_HOURS = (8, 21)  # asked again within these hours, whenever it was first set for
ASK_AT = 10  # when its own time isn't


def _checked(item: dict, items: list[dict], words: str, closing: bool = True, now: datetime | None = None) -> str:
    from . import said

    return said.check(item, items, words, closing, now)


def _about(item: dict) -> set[str]:
    return {" ".join(n.split()).casefold() for n in str(item.get("about") or "").split(",") if n.strip()}


def _ticked(item: dict) -> str:
    text = item["text"] if len(item["text"]) <= 100 else item["text"][:99].rstrip() + "…"
    return f"Ticked off: {text.rstrip('.')}."


def _message(together: list[dict], everything: list[dict], moment: datetime, owner) -> tuple[str, set[str]]:
    """One message for the reminders that go out together, with what was ticked off about the same things since the
    last one, so a wrong guess is seen. Also gives the ids whose ticking off or shortening it says."""
    lines, told = [], set()
    todo = [r["id"] for r in together if r.get("until_done")]  # only what can be answered has a number: "done 2"
    for item in together:
        number = f"{todo.index(item['id']) + 1}. " if len(todo) > 1 and item["id"] in todo else ""
        due = travel.local(moment_of(item), owner)
        late = f" (due {due:%a} {due.day} {due:%b %H:%M})" if moment - moment_of(item) > timedelta(minutes=10) else ""
        lines.append(_again(item, number) if item.get("asked") else f"⏰ {number}{item['text']}{late}")
    about = set().union(*(_about(r) for r in together))
    for item in everything:
        if item.get("done") and item.get("said") and not item.get("told") and not item.get("cancelled") \
                and _about(item) & about:
            lines.append(_ticked(item))
            told.add(item["id"])
    for item in together:
        was = item.get("was")
        if isinstance(was, dict) and was.get("text") and not was.get("told"):
            lines.append(f"It was: {was['text'].rstrip('.')}.")
            told.add(item["id"])
    if told:
        lines.append("If that's wrong, say so and it comes back.")
    if any(r.get("asked") for r in together):
        lines.append("Done, later, or stop asking?" if len(todo) == 1 else
                     "Done (which number?), later, or stop asking?")
    return "\n".join(lines), told


def _again(item: dict, number: str = "") -> str:
    try:
        first = datetime.fromisoformat(str(item.get("first")))
        since = f" (since {first:%a} {first.day} {first:%b})"
    except ValueError:
        since = ""
    return f"⏰ {number}Still to do{since}: {item['text']}"


def _ask_again(item: dict, at: datetime, moment: datetime, owner) -> None:
    """Moves a reminder that was just sent to the next time it is asked, on the owner's clock where they are."""
    here = travel.local(moment, owner)
    item.setdefault("first", item["when"])
    item["asked"] = int(item.get("asked") or 0) + 1
    clock = at if ASK_HOURS[0] <= at.hour < ASK_HOURS[1] else at.replace(hour=ASK_AT, minute=0)
    day = here.date() + timedelta(days=1 if item["asked"] <= ASK_DAILY else 7)
    item.update(when=datetime.combine(day, clock.time()).isoformat(timespec="minutes"), tz=travel.zone_key(owner))


def _well_formed(item: object) -> bool:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("when"), str):
        return False
    if not isinstance(item.get("text"), str):
        return False
    if (item.get("repeat") or "") not in REPEATS:
        return False
    try:
        when = datetime.fromisoformat(item["when"])
        day = int(item.get("day") or 0)
    except (ValueError, TypeError):
        return False
    if not 0 <= day <= 31:
        return False
    tz = item.get("tz", "")
    if not isinstance(tz, str):
        return False
    if tz:
        try:
            travel.ZoneInfo(tz)
        except (travel.ZoneInfoNotFoundError, ValueError):
            return False
    return when.tzinfo is None  # wall-clock time in its tz, which is kept beside it


def moment_of(item: dict) -> datetime:
    """When a reminder is due, as a real moment: its wall-clock time in its zone (the computer's when it has none)."""
    return travel.aware(datetime.fromisoformat(item["when"]), travel.zone(item.get("tz")))


def _ran_that_day(job: str, last: dict, day: date, where) -> bool:
    """Whether the job already ran for this calendar day, going by tick.json (`last`): given a later time after it ran, it
    waits for the next day, and flying west, Tuesday's brief that went out in Malta isn't sent again when it is Tuesday
    9:00 in New York. One that was given up didn't run, so on the same clock a new time that day still counts."""
    stamp = last.get(f"{job}.for")
    if not isinstance(stamp, str) or " " not in stamp:
        return False
    ran_day, ran_zone = stamp.split(" ", 1)
    gave_up = last.get(f"{job}.gave-up") == last.get(job)
    return ran_day == day.isoformat() and (ran_zone != travel.zone_name(where) or not gave_up)


def wrong_number_sender(chat: str = CHAT, command: str = "") -> Callable[..., bool]:
    """Posts into the chat with `wrong-number notify`, with voice=True also as a voice message. False when that
    failed (wrong-number not running)."""
    exe = command or shutil.which("wrong-number") or str(Path.home() / ".local" / "bin" / "wrong-number")

    def send(text: str, voice: bool = False) -> bool:
        if chat == CHAT and not voice and (went := taps.post(exe, text)) is not None:
            if went:
                from . import posted

                posted.record(text)
            return went
        args = [exe, "notify", "--chat", chat] + (["--voice"] if voice else []) + [text]
        try:
            result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if voice and result.returncode == 2 and "--voice" in result.stderr:
            log.warning("this wrong-number can't send voice messages: sent the text alone")
            return send(text)  # an older wrong-number: the text still goes
        if result.returncode == 0 and chat == CHAT:
            from . import posted

            posted.record(text)  # the chat's Claude is shown it with the owner's next message
        return result.returncode == 0

    return send


def _next_run(entry: dict, now: datetime, ran: Callable[[date], bool] = lambda day: False) -> str | None:
    """The next time after now that a job runs, over the coming 8 days, or None (off, or every day skipped). ran: whether it
    ran for a day already, which a time later that day doesn't bring round again."""
    hm = _clock(entry.get("at", ""))
    if entry.get("off") or hm is None:
        return None
    for ahead in range(9):
        day = now.date() + timedelta(days=ahead)
        at = datetime.combine(day, datetime.min.time()).replace(hour=hm[0], minute=hm[1])
        if at > now and runs_on(entry.get("days", "daily"), day) and day.isoformat() not in (entry.get("skip") or []) \
                and not ran(day):
            return at.isoformat(timespec="minutes")
    return None


def _clock(text: str) -> tuple[int, int] | None:
    try:
        h, m = (int(x) for x in str(text).strip().split(":"))
    except ValueError:
        return None
    return (h, m) if 0 <= h < 24 and 0 <= m < 60 else None


def _read_json(path: Path, default, strict: bool = False):
    """The file's JSON, or `default` when there is no file. With strict, a file that is there but broken (a hand
    edit gone wrong) raises instead, so it is never quietly replaced by an empty list."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        if strict:
            raise FilingError(f"{path.name} can't be read ({exc}). Fix or move it; black-box won't overwrite it.") \
                from None
        return default


def _saved_jobs(path: Path) -> dict:
    """schedule.json for code that writes it back: raises rather than overwrite a file it can't make sense of."""
    saved = _read_json(path, {}, strict=True)
    if not isinstance(saved, dict):
        raise FilingError("schedule.json should hold an object. Fix or move it; black-box won't overwrite it.")
    return saved


def _entry(saved: dict, job: str) -> dict:
    mine = saved.get(job)
    return mine if isinstance(mine, dict) else {}


def _write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
