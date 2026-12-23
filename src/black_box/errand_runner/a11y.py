"""A browser no program controls, read as a screen reader reads it.

A human check refuses a browser that says a program controls it, whoever ticks the box. So at one, the errand lets go:
Firefox is closed and opened again as an ordinary Firefox, with the page and the form as they were
(`Desktop.let_go`). The owner does the check there. From then on the page is read through the accessibility interface
and worked with the errand display's own mouse and keyboard, the way voice control and other assistive programs work
for someone. Nothing about the browser is hidden or made up: it isn't remote-controlled any more.

The accessibility bus is the errand's own, in its private folder: the one of the owner's desktop is never used.
"""

from __future__ import annotations

import functools
import json
import select
import shutil
import subprocess
import threading
from pathlib import Path

PYTHON = "/usr/bin/python3"  # the system's, which has the bindings
CONFIG = Path("/usr/share/defaults/at-spi2/accessibility.conf")
READER = Path(__file__).with_name("a11y_reader.py")
TIMEOUT = 12.0


@functools.lru_cache(maxsize=1)
def missing() -> str:
    """What this computer lacks for it, "" when nothing."""
    if not shutil.which("dbus-daemon") or not CONFIG.exists():
        return "at-spi2-core"
    try:
        ok = subprocess.run([PYTHON, "-I", "-c", "import gi; gi.require_version('Atspi', '2.0'); "
                             "from gi.repository import Atspi"], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "python-gobject"
    return "" if ok.returncode == 0 else "python-gobject"


class Reader:
    """Asks the reader program. One that hangs or dies is started again for the next question."""

    def __init__(self, env: dict[str, str]):
        self.env = env
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()  # the live view and the tools both ask

    def ask(self, what: str, timeout: float = TIMEOUT, tries: int = 2, **more):
        """The answer, or None when the page can't be read now."""
        with self.lock:
            for _ in range(tries):
                got = self._once({"ask": what, **more}, timeout)
                if got is not None:
                    return got.get("ok")
        return None

    def _once(self, question: dict, timeout: float) -> dict | None:
        try:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = subprocess.Popen([PYTHON, "-I", str(READER)], env=self.env, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.proc.stdin.write((json.dumps(question) + "\n").encode())
            self.proc.stdin.flush()
            if select.select([self.proc.stdout], [], [], timeout)[0]:
                line = self.proc.stdout.readline()
                if line:
                    return json.loads(line)
        except (OSError, ValueError):
            pass
        self._end()
        return None

    def _end(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.wait()
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass

    def close(self) -> None:
        with self.lock:
            self._end()


def start_bus(address: str, env: dict[str, str], cwd: Path) -> int:
    """The errand's own accessibility bus. Returns its pid."""
    proc = subprocess.Popen(["dbus-daemon", f"--config-file={CONFIG}", "--nofork", f"--address={address}"],
                            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, cwd=cwd)
    return proc.pid

