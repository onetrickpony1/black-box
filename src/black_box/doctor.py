"""`black-box doctor`: what is set up, what isn't, and what to do about it."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from .config import Config, ConfigError, config_dir, load_config
from .store import plural


def report(root: Path, sure: bool = True) -> tuple[str, bool]:
    """What to print, what is wrong first, and whether nothing is. sure=False: root is only the usual place, as the settings
    that may name another can't be read."""
    before: list[tuple[bool | None, str]] = []
    try:
        cfg = load_config()
    except ConfigError as exc:
        cfg = Config()
        before.append((False, f"{exc}. Until it is put right, these stop: sorting mail, the calendar, the journal, your profile, "
                              "backups, reading the drive, errands on websites and Signal. In the chat, the tools for those "
                              "refuse and the others work. Reminders and the brief still come. The rest here is checked as if "
                              "there were no settings"))
    before += [(False, f"In {_settings()}, {wrong}. It is left out until then") for wrong in cfg.wrong]
    found = before + check(root, cfg, sure)
    parts = []
    for state, mark, title in ((False, "✗", "Needs fixing"), (None, "-", "Not set up, only if you want it"),
                               (True, "✓", "Fine")):
        lines = [line for ok, line in found if ok is state]
        if lines:
            parts.append(f"{title} ({len(lines)})\n" + "\n".join(f"  {mark} {line}" for line in lines))
    wrong = sum(1 for ok, _ in found if ok is False)
    parts.append(f"{plural(wrong, 'thing needs', 'things need')} fixing: see the top." if wrong else "Nothing needs fixing.")
    return "\n\n".join(parts).replace(f"{Path.home()}/", "~/"), not wrong


def _settings() -> str:
    return str(config_dir() / "config.toml")


def _active(unit: str) -> bool:
    try:
        return subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True, check=False,
                              timeout=10).stdout.strip() == "active"
    except (OSError, subprocess.TimeoutExpired):
        return False  # no systemd here (WSL, a container)


def _last_run_failed(service: str) -> bool:
    """A timer goes on being active while every run of its service fails."""
    try:
        result = subprocess.run(["systemctl", "--user", "show", service, "--property=Result", "--value"], capture_output=True,
                                text=True, check=False, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result not in ("", "success")


def check(root: Path, cfg: Config, sure: bool = True) -> list[tuple[bool | None, str]]:
    """(ok, line) pairs, in the order they matter: True fine, False wrong, None an extra that isn't set up. sure: as in
    report."""
    out: list[tuple[bool | None, str]] = []
    there = (root / ".git").is_dir()
    if there or sure:
        out.append((there, f"Data folder {root}" if there else f"No data folder at {root}: run black-box init"))
        trusted = _trusted(root)
        out.append((trusted, "Claude Code trusts the data folder" if trusted else
                    f"Claude Code doesn't trust {root} yet, so it asks before every filing. Run `claude` there once and "
                    "accept the question"))
    else:  # it may well be elsewhere, so no advice to make one here, or to set up what is in it
        out.append((False, f"There is no data folder at {root}, and whether yours is somewhere else can't be read from the "
                           "settings. Put those right first, then run black-box doctor again"))
    if sys.platform.startswith("linux"):
        for unit in ("black-box-tick.timer", "black-box-drive.timer"):
            active, name = _active(unit), unit.removesuffix(".timer")
            what = "reminders, the brief and mail" if "tick" in unit else "reading the drive"
            if active and _last_run_failed(f"{name}.service"):
                out.append((False, f"{unit} is running, but its last run failed, and it does {what}: journalctl --user -u {name} "
                                   "-n 20 says why. If the data folder was moved, or has a space or a % in its path, run "
                                   "black-box install-timer again"))
                continue
            out.append((active, f"{unit} is running ({what})" if active else
                        f"{unit} isn't running, and it does {what}: run black-box install-timer"))
        from . import at_boot

        out += at_boot.check()
        from .presence import log_path

        watching = _active("black-box-presence.service")
        out.append((watching, "The presence watcher is running (the journal knows when you were at the computer)"
                    if watching else "The presence watcher isn't running, so the journal can only guess when you "
                    "were at the computer: run black-box install-timer (it needs a Wayland desktop)"))
        if watching and not log_path().exists():
            out.append((False, "The presence watcher has written nothing yet: see journalctl --user -u "
                               "black-box-presence"))
        elif log_path().exists():
            from .presence import describe, last_change

            if watching:
                out.append((True, describe(last_change())))
    if there or sure:
        out += _chat(root)
    from . import taps

    buttons = taps.ready(root) if there or sure else None
    if buttons is not None:
        out.append((buttons or None, "A tap under a message answers it" if buttons else
                    "No buttons under what black-box asks: put on_reaction = \"~/.local/bin/black-box tapped\" in the "
                    "chat's [[resident]] in wrong-number's config.toml, and restart it"))
    carrier = shutil.which("wrong-number") is not None or (Path.home() / ".local/bin/wrong-number").exists()
    out.append((carrier, "wrong-number is installed (reminders and the brief arrive through it)" if carrier else
                "wrong-number isn't installed, so nothing can reach your phone: "
                "https://github.com/onetrickpony1/wrong-number"))
    cal = bool(cfg.calendar_ics) or cfg.calendar_connector
    out.append((cal or None, "Calendar from your iCal addresses" if cfg.calendar_ics else
                "Calendar through your Claude account's Google Calendar connector (if the account has it: not checked "
                "here, as asking costs a Claude run)" if cfg.calendar_connector else
                f"No calendar: set calendar_ics, or calendar_connector = true, in {_settings()}"))
    out.append((bool(cfg.plex_url and cfg.plex_token) or None, "Plex connected" if cfg.plex_url and cfg.plex_token else
                f"No Plex: set plex_url and plex_token in {_settings()}"))
    photos = Path(cfg.photos_dir).expanduser()
    out.append((photos.is_dir() if cfg.photos_dir else None, f"No phone photos: sync them with icloudpd and set "
                f"photos_dir in {_settings()}" if not cfg.photos_dir else f"Photos from {photos}" if photos.is_dir() else
                f"The photos folder {photos} isn't there: sync the photos again, or change photos_dir in {_settings()}"))
    from .mail import status as mail_status

    out += [_extra(found) for found in mail_status()]
    out.append(_backups(cfg))
    if there or sure:
        out.append(_drive(root, cfg))
    out.append(_errands(cfg))
    from . import texts

    out.append(_extra(texts.status(cfg)))
    import os

    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    model = (cache / "black-box" / "models").is_dir()
    out.append((model or None, "Search model downloaded" if model else
                "The search model isn't downloaded yet: the first search does it (about 240 MB)"))
    me = root / "me.md"
    if there or sure:
        out.append((me.exists() or None, "Your profile (me.md) is there" if me.exists() else
                    "No profile of you yet: run black-box profile (or wait for Sunday)"))
    return out


def _chat(root: Path) -> list[tuple[bool | None, str]]:
    """What the chat needs in the data folder, and in wrong-number's settings."""
    from . import posted

    out: list[tuple[bool | None, str]] = [_resident(root), _instructions(root)]
    if other := posted.elsewhere(root):
        out.append((False, f"The chat in {root} is set up for another folder, {other}, as after a move: its tools don't start, or "
                           "file things there. Run black-box posted --install and black-box install-timer"))
        return out
    seen = posted.installed(root)
    out.append((seen, "The chat is shown what black-box posts in it" if seen else
                "The chat doesn't see what black-box posts in it: run black-box posted --install"))
    ready = posted.loads_tools(root)
    out.append((ready, "The chat has black-box's tools from the start" if ready else
                "The chat looks black-box's tools up at each new topic, which takes a second or two: run black-box "
                "posted --install"))
    return out


def _extra(found: tuple[bool, str]) -> tuple[bool | None, str]:
    """A part that says it isn't there ("No mail accounts: ...") is one you may not want."""
    ok, line = found
    return (None if not ok and line.startswith("No ") else ok), line


def _backups(cfg: Config) -> tuple[bool | None, str]:
    """The folder isn't looked in: it may be on a computer that is asleep, which only the backup may wake."""
    from . import backup

    if not cfg.backup_dir:
        return None, f"Backups are off: set backup_dir in {_settings()}, such as backup_dir = \"/mnt/disk/backups\""
    newest, failed = backup.last(), str(backup.state().get("failed") or "")
    when = f"the last one on {newest:%a} {newest.day} {newest:%b %H:%M}" if newest else "none made yet"
    if failed:
        return False, f"Backups to {cfg.backup_dir}: {when}. {failed} To try again now: black-box backup"
    return True, f"Backups to {cfg.backup_dir}: {when}"


def _trusted(root: Path) -> bool:
    try:
        data = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool((data.get("projects") or {}).get(str(root), {}).get("hasTrustDialogAccepted"))


def _resident(root: Path) -> tuple[bool, str]:
    try:
        import os
        import tomllib

        base = Path(os.environ.get("APPDATA") or "") if sys.platform == "win32" else \
            Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        data = tomllib.loads((base / "wrong-number" / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, (f"wrong-number's settings ({base / 'wrong-number' / 'config.toml'}) can't be read, so there is no "
                       "black-box chat")
    for entry in data.get("resident") or []:
        if isinstance(entry, dict) and Path(str(entry.get("folder", ""))).expanduser().resolve() == root.resolve():
            return True, f"wrong-number keeps the {entry.get('name')} chat open"
    return False, (f"wrong-number has no chat for {root}: add a [[resident]] with that folder to its config.toml (the "
                   "README's Quick start has one to copy), and restart it")


def _instructions(root: Path) -> tuple[bool, str]:
    """Whether the chat's AGENTS.md knows this version's tools. init never changes it, so an older data folder keeps
    instructions that don't mention newer tools, and the chat says it can't do what it can."""
    import re
    from importlib import resources

    live = root / "AGENTS.md"
    if not live.exists():
        return False, f"No AGENTS.md in {root}: run black-box init"
    named = re.compile(r"`([a-z]+_[a-z_]+|[a-z]+)`")
    template = (resources.files("black_box") / "template" / "AGENTS.md").read_text(encoding="utf-8")
    have = set(named.findall(live.read_text(encoding="utf-8")))
    missing = sorted(set(named.findall(template)) - have)
    if missing:
        return False, (f"AGENTS.md in the data folder is older than this version and doesn't name "
                       f"{', '.join(missing[:12])}{' and more' if len(missing) > 12 else ''}, so the chat doesn't know "
                       "about them. Copy in the new one from src/black_box/template/AGENTS.md (keep any lines of "
                       "your own)")
    return True, "AGENTS.md is up to date with this version"


def _errands(cfg: Config) -> tuple[bool | None, str]:
    from .errand_runner.a11y import missing as a11y_missing
    from .errand_runner.runner import owner_details
    from .errand_runner.signins import real_profile

    missing = [t for t in ("kwin_wayland", "Xwayland", "dbus-run-session", "xdotool", "import", "firefox")
               if not shutil.which(t)]
    if missing:
        return None, f"No errands on websites: install {', '.join(missing)}"
    if a11y_missing():
        return False, (f"Errands on websites can run, but without {a11y_missing()} many \"I'm not a robot\" checks will "
                       "refuse the errand's browser")
    if not shutil.which("claude"):
        return False, "Errands on websites can't run: `claude` isn't found on the PATH"
    details = owner_details()
    signed_in = " and your Firefox's sign-ins" if cfg.errand_signins and real_profile() else ""
    phone = ("" if cfg.errand_view else ". Captchas and sign-ins can't be done from your phone: errand_view = true in "
             "config.toml turns that on")
    return bool(details) or None, ("Errands on websites can run" + (
        f", with {len(details)} details for forms{signed_in}" if details
        else f", but not fill in forms: put your name, phone, email and address in {config_dir() / 'errand.toml'}") + phone)


def _drive(root: Path, cfg: Config) -> tuple[bool | None, str]:
    import sqlite3

    from .drive import Drive, away, without

    stats, vectors = {}, 0
    if (root / ".drive.db").exists():
        try:
            drive = Drive(root, Path(cfg.drive_dir), remote="")
            stats = drive.stats()
            vectors = drive.db.execute("SELECT count(DISTINCT path) FROM vectors").fetchone()[0]
            drive.close()
        except sqlite3.Error as exc:
            return False, f"The drive's database couldn't be read ({exc}). Delete .drive.db to start it again"
    known = stats and (f"{plural(stats['files'], 'file')}, {plural(stats['documents_read'], 'document')} read, "
                       f"{stats['documents_waiting']} still to read, {vectors} searchable by meaning")
    if why := away(Path(cfg.drive_dir).expanduser()):
        # only the default, and nothing was ever there: a drive nobody asked for
        wanted = cfg.drive_dir != Config().drive_dir or bool(stats and stats["files"])
        return False if wanted else None, without(Path(cfg.drive_dir), why) + (
            f". What was read before is still found: {known}" if stats and stats["files"] else "")
    if not stats:
        return None, "The drive hasn't been read yet: run black-box drive"
    return True, f"Drive: {known}" + ("" if shutil.which("pdftotext") else
                                      ". Its PDFs wait until pdftotext is installed (it comes with poppler)")
