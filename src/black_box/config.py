"""Settings, in ``config.toml`` in black-box's config folder. Unknown keys are kept. A setting of the wrong kind keeps its
default and is named in ``Config.wrong``; a file that can't be read at all raises ConfigError, which says where."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

APP = "black-box"


class ConfigError(ValueError):
    """config.toml can't be read. The message says why, in one line."""


def config_dir() -> Path:
    override = os.environ.get("BLACK_BOX_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP


@dataclass
class Config:
    data_dir: str = "~/BlackBox"
    drive_dir: str = "~/iCloud"  # read in full by `black-box drive`, in short sessions
    diary_model: str = "sonnet"  # the model that writes journal pages
    profile_model: str = ""  # the model that writes me.md (diary_model while empty)
    errand_model: str = "sonnet"  # the model that does errands
    calendar_ics: list[str] = field(default_factory=list)  # private iCal addresses (secret: kept here only)
    calendar_connector: bool = True  # with no calendar_ics: ask your Claude account's Google Calendar connector
    calendar_model: str = "haiku"  # the small model that asks it
    calendar_others: list[str] = field(default_factory=list)  # calendars shared with you that are someone else's
    plex_url: str = ""  # like http://plex.local:32400
    plex_token: str = ""  # secret
    photos_dir: str = ""  # phone photos synced here (icloudpd), in YEAR/MONTH/DAY folders
    backup_dir: str = ""  # encrypted backups go here each night (off while empty)
    backup_mbps: float = 0  # copied there at no more than this many megabits a second (0: no limit)
    mail_model: str = "haiku"  # the small model that sorts new mail (accounts and app passwords: mail.toml)
    mail_receipts: bool = True  # file the receipts that come by email (their PDF, or a copy of the email)
    receipts_model: str = "sonnet"  # the model that reads what was paid out of them
    errand_signins: bool = False  # errands start with the sign-ins from your own Firefox (see errand_runner/signins.py)
    errand_view: bool = False  # captchas and sign-ins from your phone, over Tailscale (see errand_runner/view.py)
    errand_digid_link: bool = False  # a link into the DigiD app beside its QR code (see errand_runner/digid.py)
    errand_allow_sites: list[str] = field(default_factory=list)  # kept out by default (email, banks), but let through
    errand_block_sites: list[str] = field(default_factory=list)  # sites whose sign-in errands never get
    brief_voice: bool = False  # the morning brief also as a voice message; set_brief_voice in the chat overrides it
    signal_name: str = ""  # whose assistant it says it is in messages to people ("🤖 Sam's assistant: ")
    signal_without_asking: list[str] = field(default_factory=list)  # Signal ids it may write to without a yes each time
    signal_remember: list[str] = field(default_factory=list)  # Signal ids whose messages with you are kept for a week
    extra: dict[str, Any] = field(default_factory=dict)
    wrong: list[str] = field(default_factory=list)  # what is wrong in the file, for doctor and the caretaker

    @property
    def data(self) -> Path:
        return Path(os.environ.get("BLACK_BOX_DATA") or self.data_dir).expanduser()


def load_config(path: Path | None = None) -> Config:
    path = path or config_dir() / "config.toml"
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:  # a TOML mistake, or not text
        raise ConfigError(f"{path} can't be read: {exc}") from None
    cfg = Config()
    known = {f.name for f in fields(Config)} - {"extra", "wrong"}
    for key, value in data.items():
        if key not in known:
            cfg.extra[key] = value
            continue
        default = getattr(cfg, key)
        fits, wants = _fits(value, default)
        if fits:
            setattr(cfg, key, [value] if isinstance(default, list) and isinstance(value, str) else value)
        else:
            cfg.wrong.append(f"{key} should be {wants}")
    return cfg


def _fits(value: Any, default: Any) -> tuple[bool, str]:
    """Whether a setting's value is of its default's kind, and that kind in words. One text will do for a list."""
    if isinstance(default, bool):
        return isinstance(value, bool), "true or false"
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool), "a number"
    if isinstance(default, list):
        return isinstance(value, str) or isinstance(value, list) and all(isinstance(v, str) for v in value), \
            'a list, like ["one", "two"]'
    return isinstance(value, str), "text in quotes"


def write_whole(path: Path, text: str, mode: int = 0o600) -> None:
    """Writes a file so that it is always there in full, the old text or the new: a crash or a power cut halfway leaves the
    old one. The name of the half-written copy has the process in it, so two at once don't mix."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
