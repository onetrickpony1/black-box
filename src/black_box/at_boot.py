"""Working before anybody has logged in, such as after a power cut: Linux only.

Two things are needed. The user's services have to start at boot (systemd calls that lingering), and the services have to
find `claude`: started with nobody logged in, they get a PATH without ~/.local/bin, which ``environment.d`` adds.
`black-box install-timer` sets both up and `black-box doctor` says when either is missing.
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
from pathlib import Path

LINGER = Path("/var/lib/systemd/linger")  # a file by your name here is what lingering is
SYSTEM = ("/usr/local/sbin", "/usr/local/bin", "/usr/bin", "/bin")  # on a service's PATH anyway
CONF = "10-local-bin.conf"


def _me() -> str:
    try:
        return getpass.getuser()
    except (OSError, KeyError):  # a user without a name, in a container
        return str(os.getuid())


def lingers() -> bool:
    return (LINGER / _me()).exists()


def _folder() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "environment.d"


def _needed() -> str:
    """The folder `claude` is in, as environment.d writes it, or "" when services look there anyway."""
    found = shutil.which("claude")
    where = str(Path(found).parent) if found else str(Path.home() / ".local" / "bin")
    if where in SYSTEM:
        return ""
    home = str(Path.home())
    return "${HOME}" + where[len(home):] if where.startswith(home + "/") else where


def finds_claude() -> bool:
    """Whether a file in environment.d puts claude's folder on the PATH."""
    want = _needed()
    if not want:
        return True
    ways = {want, want.replace("${HOME}", "$HOME"), want.replace("${HOME}", str(Path.home()))}
    for path in sorted(_folder().glob("*.conf")) if _folder().is_dir() else []:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for value in re.findall(r"(?m)^\s*PATH=(.*)$", text):
            if any(re.search(rf"(?:^|[:\"']){re.escape(way)}/?(?:$|[:\"'\s])", value) for way in ways):
                return True
    return False


def add_path() -> str:
    """Puts claude's folder on the services' PATH, in a file of its own. Returns what to say about it."""
    if finds_claude():
        return ""
    path = _folder() / CONF
    line = f"PATH={_needed()}:${{PATH:-/usr/local/sbin:/usr/local/bin:/usr/bin}}"
    try:
        if not path.parent.exists():
            path.parent.mkdir(parents=True)
        with open(path, "x", encoding="utf-8") as fh:  # never over a file that is there
            fh.write("# Services started before you log in find `claude` with this (black-box install-timer)\n" + line + "\n")
    except FileExistsError:
        return (f"{path} is there already without the folder `claude` is in, so it was left alone. Before you log in, "
                f"black-box won't find `claude` until you add this line to it: {line}")
    except OSError as exc:
        return f"{path} couldn't be written ({exc.strerror}), so before you log in black-box won't find `claude`."
    return f"Wrote {path}, so black-box finds `claude` before you log in."


def add_linger() -> str:
    """Has the user's services start at boot. Returns what to say about it."""
    if lingers():
        return ""
    try:
        done = subprocess.run(["loginctl", "--no-ask-password", "enable-linger"], capture_output=True, text=True,
                              check=False, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        done = False
    if done:
        return ("Turned on lingering (loginctl enable-linger): your services, black-box's among them, now start with the "
                "computer, not only when you log in. `loginctl disable-linger` turns it off.")
    return ("black-box only runs once you have logged in: lingering couldn't be turned on. To have it start with the "
            f"computer, run: sudo loginctl enable-linger {_me()}")


def check() -> list[tuple[bool, str]]:
    """For `black-box doctor`."""
    linger, path = lingers(), finds_claude()
    return [
        (linger, "black-box starts with the computer" if linger else
         "black-box waits until you log in after a restart: run loginctl enable-linger"),
        (path, "Services find `claude` before you log in" if path else
         "Services started before you log in don't find `claude`: run black-box install-timer, or put its folder on the "
         f"PATH in {_folder() / CONF}")]
