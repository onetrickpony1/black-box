"""Whether you are at the computer: a small watcher that writes down when you go idle and when you come back.

It asks the desktop (a Wayland compositor such as KWin) to say when there has been no keyboard or mouse input for
IDLE_SECONDS, and when input starts again, through the standard ext-idle-notify protocol. It speaks the Wayland
wire protocol itself, so it needs no extra package. It reads nothing you type: the compositor only says "idle" and
"back".

The log is ``presence.jsonl`` in the config folder, one line per change: ``{"time": ..., "state": ...}``, where
state is ``active`` (input again, or the watcher started with you logged in), ``away`` (the time of your last
input before going idle) or ``stop`` (the watcher stopped: logout, shutdown). While you stay, a ``here`` is added
every HERE_SECONDS, which is no change: after a crash or a power cut it says until when you were there. The
``presence`` sense turns the log into spans of time at the computer.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

IDLE_SECONDS = 300
POLL_SECONDS = 60  # how often the watcher looks at the clocks when nothing happens
SLEEP_SECONDS = 30  # the wall clock running this far ahead of the monotonic one means the computer slept
HERE_SECONDS = 600  # how often "still here" is written down
LOG_NAME = "presence.jsonl"
KEEP_DAYS = 60  # the log keeps this many days; the journal has copied out what it needs by then

# Wayland object ids we allocate (the display is always 1)
DISPLAY, REGISTRY, SYNC, SEAT, NOTIFIER, NOTIFICATION = 1, 2, 3, 4, 5, 6


class WaylandError(Exception):
    pass


class Unsupported(WaylandError):
    """The desktop doesn't offer idle notifications. Trying again won't change that."""


def log_path() -> Path:
    from .config import config_dir

    return config_dir() / LOG_NAME


def record(state: str, when: datetime, path: Path | None = None) -> None:
    path = path or log_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)  # yours alone to read
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": when.isoformat(timespec="seconds"), "state": state}) + "\n")


def trim(path: Path | None = None, now: datetime | None = None, days: int = KEEP_DAYS) -> int:
    """Drops lines older than `days` from the log, and makes it readable by you alone. Returns how many went.
    A line that can't be read is kept: it isn't known to be old."""
    path = path or log_path()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError:
        return 0
    cutoff = ((now or datetime.now()) - timedelta(days=days)).isoformat(timespec="seconds")
    keep = []
    for line in lines:
        try:
            old = str(json.loads(line)["time"]) < cutoff
        except (ValueError, KeyError, TypeError):
            old = False
        if not old:
            keep.append(line)
    if len(keep) < len(lines):
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.writelines(keep)
        os.replace(tmp, path)
    os.chmod(path, 0o600)
    return len(lines) - len(keep)


def last_change(path: Path | None = None) -> tuple[str, datetime] | None:
    """The newest (state, time) in the log, or None when it has nothing readable. Reads only the end of the file."""
    path = path or log_path()
    try:
        with path.open("rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - 32768))  # days of "here" and no change
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
            if entry["state"] != "here":
                return str(entry["state"]), datetime.fromisoformat(entry["time"])
        except (ValueError, KeyError, TypeError):
            continue
    return None


def describe(change: tuple[str, datetime] | None, now: datetime | None = None) -> str:
    """The last change in words, for `black-box presence --status` and `doctor`."""
    if change is None:
        return "The presence watcher has written nothing yet"
    state, when = change
    now = now or datetime.now()
    at = f"{when:%H:%M}" + (" today" if when.date() == now.date() else
                            " yesterday" if when.date() == now.date() - timedelta(days=1) else f" on {when:%a %d %b}")
    return {"active": f"At the computer since {at}",
            "away": f"Away from the computer since {at} (the last keyboard or mouse use)",
            "stop": f"The presence watcher stopped at {at} (logout or shutdown)"}.get(state, f"{state} since {at}")


# the Wayland wire format: a header (object id, size << 16 | opcode), then 32-bit arguments; strings carry their
# length (with the closing NUL) and are padded to 4 bytes

def _string(text: str) -> bytes:
    raw = text.encode() + b"\0"
    return struct.pack("<I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def message(obj: int, opcode: int, *args: int | str) -> bytes:
    body = b"".join(_string(a) if isinstance(a, str) else struct.pack("<I", a) for a in args)
    return struct.pack("<II", obj, (8 + len(body)) << 16 | opcode) + body


def read_string(body: bytes, offset: int) -> tuple[str, int]:
    (n,) = struct.unpack_from("<I", body, offset)
    text = body[offset + 4: offset + 4 + n - 1].decode(errors="replace")
    return text, offset + 4 + n + (-n % 4)


class Connection:
    """A connection to the compositor. Use it in a with block, or close() it."""

    def __init__(self, path: str | None = None):
        if path is None:
            name = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
            path = name if name.startswith("/") else os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""), name)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.connect(path)
        except OSError:
            self.sock.close()
            raise
        self.buf = b""

    def close(self) -> None:
        self.sock.close()

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def send(self, data: bytes) -> None:
        self.sock.sendall(data)

    def events(self, tick=None, every: float = POLL_SECONDS):
        """(object id, opcode, body) for each event, as they arrive. Ends when the compositor hangs up. With tick,
        calls it whenever `every` seconds pass with no event."""
        self.sock.settimeout(every if tick else None)
        while True:
            while len(self.buf) >= 8:
                obj, word = struct.unpack_from("<II", self.buf)
                size, opcode = word >> 16, word & 0xFFFF
                if size < 8:
                    raise WaylandError("bad message from the compositor")
                if len(self.buf) < size:
                    break
                body, self.buf = self.buf[8:size], self.buf[size:]
                yield obj, opcode, body
            try:
                chunk = self.sock.recv(4096)
            except TimeoutError:
                tick()
                continue
            if not chunk:
                return
            self.buf += chunk


def watch(on_change, idle_seconds: int = IDLE_SECONDS, conn: Connection | None = None, tick=None,
          on_ready=None) -> None:
    """Calls on_ready() once the desktop has agreed to send idle notices, then on_change("away" | "active") as you
    go idle and come back, and tick() when nothing happens for a while. Returns when the session ends."""
    conn = conn or Connection()
    conn.send(message(DISPLAY, 1, REGISTRY) + message(DISPLAY, 0, SYNC))  # get_registry, then sync
    seat = notifier = None
    bound = False
    for obj, opcode, body in conn.events(tick):
        if obj == DISPLAY and opcode == 0:  # wl_display.error
            _, code = struct.unpack_from("<II", body)
            text, _ = read_string(body, 8)
            raise WaylandError(f"compositor error {code}: {text}")
        if obj == REGISTRY and opcode == 0:  # wl_registry.global: name, interface, version
            (name,) = struct.unpack_from("<I", body)
            interface, off = read_string(body, 4)
            (version,) = struct.unpack_from("<I", body, off)
            if interface == "wl_seat" and seat is None:
                seat = (name, min(version, 1))
            elif interface == "ext_idle_notifier_v1":
                notifier = (name, min(version, 2))
        elif obj == SYNC and opcode == 0 and not bound:  # every global has been announced
            if seat is None or notifier is None:
                raise Unsupported("this desktop doesn't offer idle notifications (ext-idle-notify)")
            conn.send(message(REGISTRY, 0, seat[0], "wl_seat", seat[1], SEAT)
                      + message(REGISTRY, 0, notifier[0], "ext_idle_notifier_v1", notifier[1], NOTIFIER)
                      # version 2 can ignore idle inhibitors (a playing video), so this is about input only
                      + message(NOTIFIER, 2 if notifier[1] >= 2 else 1, NOTIFICATION, idle_seconds * 1000, SEAT))
            bound = True
            if on_ready:
                on_ready()
        elif obj == NOTIFICATION:
            if opcode == 0:
                on_change("away")
            elif opcode == 1:
                on_change("active")


class Tracker:
    """Turns the compositor's "idle" and "back" into log lines, and notices the computer sleeping.

    The compositor says "idle" IDLE_SECONDS after the last input. When the computer sleeps sooner than that, the
    notice comes only after it wakes, and the last input minus IDLE_SECONDS would land after the sleep, so the span
    would cover the whole sleep. The monotonic clock stops while the computer sleeps and the wall clock doesn't:
    when the wall clock jumps ahead, "away" is written at the last wall time seen before the jump. If no "idle"
    comes within IDLE_SECONDS of waking, you have been at the computer since it woke."""

    def __init__(self, write, idle_seconds: int = IDLE_SECONDS, wall=datetime.now, mono=time.monotonic):
        self.write, self.idle, self.wall, self.mono = write, idle_seconds, wall, mono
        self.state = "active"
        self.woke: datetime | None = None
        self.last_wall, self.last_mono = wall(), mono()
        self.noted = self.last_wall  # when the log last said that you are here

    def tick(self) -> None:
        now, mono = self.wall(), self.mono()
        slept = (now - self.last_wall).total_seconds() - (mono - self.last_mono)
        if slept > SLEEP_SECONDS:
            if self.state == "active":
                self.write("away", self.last_wall)
                self.state, self.woke = "away", now
        elif self.woke is not None and (now - self.woke).total_seconds() >= self.idle + POLL_SECONDS:
            # no "idle" since waking, so the keyboard or mouse has been in use since then
            self.write("active", self.woke)
            self.state, self.woke, self.noted = "active", None, now
        elif self.state == "active" and (now - self.noted).total_seconds() >= HERE_SECONDS:
            self.write("here", now)
            self.noted = now
        self.last_wall, self.last_mono = now, mono

    def change(self, state: str) -> None:
        self.tick()  # a sleep is noticed before the notice that came after it
        now = self.wall()
        if state == "away":
            self.woke = None
            if self.state == "away":
                return  # already written, at the time the computer went to sleep
            # "away" is noticed idle_seconds after the last input: write down the last input
            self.write("away", now - timedelta(seconds=self.idle))
        else:
            self.woke = None
            self.write("active", now)
            self.noted = now
        self.state = state


def run(idle_seconds: int = IDLE_SECONDS, connect=None) -> int:
    """`black-box presence`: watch until the session ends, writing each change to the log. Returns 0 when the
    session ended or the desktop can't send idle notices (so systemd doesn't start it again and again), 1 on a
    failure worth another try."""
    started = False

    def stop(*_):
        if started:
            record("stop", datetime.now())
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        conn = (connect or Connection)()
    except OSError as exc:
        print(f"no desktop session to watch: {exc}", file=sys.stderr)
        return 1
    try:
        trim()
    except OSError as exc:  # an old log is no reason not to watch
        print(f"the presence log wasn't trimmed: {exc}", file=sys.stderr)
    tracker: Tracker | None = None

    def ready() -> None:
        nonlocal started, tracker
        record("active", datetime.now())  # started with you logged in
        tracker, started = Tracker(record, idle_seconds), True

    def change(state: str) -> None:
        if tracker:
            tracker.change(state)

    def tick() -> None:
        if tracker:
            tracker.tick()

    with conn:
        try:
            watch(change, idle_seconds, conn, tick=tick, on_ready=ready)
        except Unsupported as exc:
            print(f"{exc}; the presence watcher can't work on this desktop and won't try again", file=sys.stderr)
            return 0
        except (WaylandError, OSError, struct.error) as exc:
            print(f"the presence watcher stopped: {exc}", file=sys.stderr)
            if started:
                record("stop", datetime.now())
            return 1
    if started:
        record("stop", datetime.now())
    return 0
