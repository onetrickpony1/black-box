"""Encrypted backups of the data folder.

The data folder is a git repo with everything in it, so a backup is one `git bundle` (the whole history, every
file ever filed), encrypted with gpg using a long random passphrase kept in black-box's config folder. The
passphrase is made on the first backup: keep a copy somewhere safe, since a backup can't be opened without it.
Backups go to `backup_dir` (off until you set it), and the newest `KEEP` are kept.

The folder may be on another computer: it is touched only when a backup is made. The file is made and encrypted here,
copied over no faster than `backup_mbps`, and gets its name once all of it is there. When that was, or why it failed, is
kept in ``backup.json`` in the config folder, so nothing has to look in the folder to know.

To restore, with `umask 077` first: gpg --decrypt FILE > box.bundle && git clone box.bundle BlackBox, then
git -C BlackBox remote remove origin && rm box.bundle (docs/CONFIGURATION.md says why).
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .config import Config, config_dir, write_whole
from .store import Store

KEEP = 7
STATE = "backup.json"
NOT_THERE = "The backup folder"  # how the message about it begins
CHUNK = 256 * 1024


def passphrase_file() -> Path:
    path = config_dir() / "backup-passphrase"
    if not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_whole(path, secrets.token_urlsafe(32) + "\n")
    elif not path.read_text(encoding="utf-8", errors="replace").strip():
        # gpg would take it: a backup anyone can open, or none of the older ones opening with a new one made here
        raise OSError(f"{path} is empty. Put your copy of the passphrase back in it, or delete it to have a new one made")
    return path


def state() -> dict:
    """{"at": when the last good backup was made, "file", "failed": why the last try failed, "failed_at"}."""
    try:
        found = json.loads((config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _note(**what: str) -> None:
    path = config_dir() / STATE
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_whole(path, json.dumps(state() | what))


def last() -> datetime | None:
    try:
        return datetime.fromisoformat(str(state().get("at")))
    except ValueError:
        return None


def copy(source: Path, target: Path, mbps: float = 0) -> None:
    """Copies a file at no more than mbps megabits a second (0: as fast as it goes), under another name until it is
    whole."""
    part = target.with_name(target.name + ".part")
    try:
        start, done = time.monotonic(), 0
        with open(source, "rb") as src, open(part, "wb") as dst:
            while block := src.read(CHUNK):
                dst.write(block)
                done += len(block)
                if mbps > 0:
                    dst.flush()
                    os.fsync(dst.fileno())  # or it would all wait here and then go at once
                    time.sleep(max(0.0, done * 8 / (mbps * 1e6) - (time.monotonic() - start)))
            dst.flush()
            os.fsync(dst.fileno())
        if part.stat().st_size != source.stat().st_size:
            raise OSError("not all of it arrived")
        part.replace(target)
    except OSError:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass  # the share has gone: the next backup clears it
        raise


def backup(store: Store, cfg: Config, now: datetime | None = None) -> str:
    if not cfg.backup_dir:
        return "Backups are off: set backup_dir in black-box's config.toml."
    now = now or datetime.now()
    result = _backup(store, cfg, now)
    at = now.isoformat(timespec="seconds")
    if result.startswith("Backed up"):
        _note(at=at, failed="", failed_at="")
    else:
        _note(failed=result, failed_at=at)
    return result


def _backup(store: Store, cfg: Config, now: datetime) -> str:
    target = Path(cfg.backup_dir).expanduser()
    try:
        there = target.is_dir()
    except OSError:  # a share that can't be mounted
        there = False
    if not there:
        return f"{NOT_THERE} {target} isn't there (is the share mounted?). Nothing was backed up."
    out = target / f"black-box-{now:%Y%m%d-%H%M%S}.bundle.gpg"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            bundle, locked = Path(tmp) / "box.bundle", Path(tmp) / "box.bundle.gpg"
            store.commit("Kept what changed by hand")  # a bundle holds only what is committed
            store._git("bundle", "create", "-q", str(bundle), "--all")
            subprocess.run(["gpg", "--batch", "--yes", "--quiet", "--symmetric", "--cipher-algo", "AES256",
                            "--pinentry-mode", "loopback", "--passphrase-file", str(passphrase_file()),
                            "--output", str(locked), str(bundle)], check=True, capture_output=True)
            bundle.unlink()
            copy(locked, out, cfg.backup_mbps)
    except subprocess.CalledProcessError as exc:
        why = (exc.stderr or b"").decode(errors="replace").strip()[-200:] if isinstance(exc.stderr, bytes) \
            else str(exc.stderr or "")[-200:]
        return f"The backup failed: {exc.cmd[0]} said {why or 'nothing'}."
    except OSError as exc:
        return f"The backup failed: {exc}."
    old, size = [], 0.0
    try:
        size = out.stat().st_size / 1e6
        old = sorted(target.glob("black-box-*.bundle.gpg"))[:-KEEP]
        for path in [*old, *target.glob("black-box-*.bundle.gpg.part")]:
            path.unlink()
    except OSError:
        pass  # the backup is there; the old ones go next time
    return f"Backed up to {out} ({size:.1f} MB)" + (f", removed {len(old)} older" if old else "")
