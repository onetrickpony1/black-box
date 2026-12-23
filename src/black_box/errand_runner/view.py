"""A live view of an errand's browser for the owner's phone, so they can do what only they may: tick an "I'm not a
robot" box, solve a picture puzzle, or sign in.

Off unless `errand_view = true` in config.toml. It is a small web page (live.html) on the computer's Tailscale address
only, behind a random token that is good for one question and a password that each phone gives once (view_password.py).
The page holds one WebSocket open. Pictures of the errand's screen go down it
whenever the screen changes, each sent only once the phone has room for it, with where the page's text boxes,
sliders and captchas are; the owner's touches and typing come up it as they happen. Input only ever goes to the
errand's own display (`Hand` checks that), never to the computer's real screen. "Done" answers the question; "Give
up" says no. The view closes when the question is over.

Nothing the owner types is logged or kept, so a password typed here goes nowhere but the site.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from ..config import ConfigError, load_config
from . import ANSWER, view_password, write_json

TEXT_CHARS = 500  # typed at once
RATE = 15  # pictures a second at most
IN_FLIGHT = 3  # pictures sent that the phone hasn't said it has shown
QUALITY, STILL_QUALITY = 60, 85  # while the screen is changing, and once it has stopped
STILL_AFTER = 0.4  # seconds
QUIET = 30.0  # seconds without a word from the phone (it says something every few) before it counts as gone
MESSAGE_BYTES = 16_384
LEFT_FOR = 20.0  # seconds after the phone went away with the check passed: then they are done, "Done" or not
BUSY_FOR = 90.0  # seconds since the last touch in which the owner is still at it, and isn't cut off


def host() -> str:
    """The address to listen on: the computer's Tailscale address, or "" for no view: none, or not turned on."""
    if os.environ.get("BLACK_BOX_VIEW_HOST"):  # "off" for none
        return "" if os.environ["BLACK_BOX_VIEW_HOST"] == "off" else os.environ["BLACK_BOX_VIEW_HOST"]
    try:
        if not load_config().errand_view:
            return ""
    except ConfigError:
        return ""
    exe = shutil.which("tailscale")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    first = (out.stdout.split() or [""])[0] if out.returncode == 0 else ""
    return first if first.startswith("100.") else ""


class Screen:
    """The errand's screen as it changes: the browser window from a running ffmpeg, with any dropdown lists laid on
    top. Without ffmpeg, a picture every half second."""

    def __init__(self, desktop):
        self.desktop = desktop
        self.cond = threading.Condition()
        self.seq, self.image, self.changed = 0, None, 0.0
        self.over = False
        self.popups: list = []  # (image, x, y)
        self.proc: subprocess.Popen | None = None
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._watch, self._watch_popups)]
        for t in self.threads:
            t.start()

    def _publish(self, image) -> None:
        popups = self.popups
        if popups:
            image = image.copy()
            for img, x, y in popups:
                image.paste(img, (x, y), img if img.mode == "RGBA" else None)
        with self.cond:
            self.seq, self.image, self.changed = self.seq + 1, image, time.monotonic()
            self.cond.notify_all()

    def _watch(self) -> None:
        while not self.over:
            try:
                if not self._stream():
                    self._publish(self.desktop.picture())
                    time.sleep(0.5)
            except Exception:  # noqa: BLE001 - the browser is changing windows, or has gone: look again shortly
                time.sleep(0.5)

    def _stream(self) -> bool:
        """Follows the window until its ffmpeg ends (the window closed). False when there is no ffmpeg."""
        from PIL import Image

        wid, w, h = self.desktop.main()
        if not wid:
            time.sleep(0.3)
            return True
        proc = self.proc = self.desktop.stream(wid, w, h, RATE)
        if proc is None:
            return False
        full, size = (self.desktop.width, self.desktop.height), w * h * 4
        last, shown, looked = b"", None, time.monotonic()
        try:
            while not self.over:
                raw = proc.stdout.read(size)
                if len(raw) < size:
                    time.sleep(0.2)
                    break
                if raw != last or shown is not self.popups:
                    last, shown = raw, self.popups
                    image = Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX", 0, 1)
                    if (w, h) != full:
                        canvas = Image.new("RGB", full, (40, 40, 40))
                        canvas.paste(image, (0, 0))
                        image = canvas
                    self._publish(image)
                if time.monotonic() - looked > 1:  # a sign-in window opened over this one, or closed
                    looked = time.monotonic()
                    if self.desktop.main() != (wid, w, h):
                        break
        finally:
            proc.kill()
            proc.stdout.close()
            proc.wait()
        return True

    def _watch_popups(self) -> None:
        while not self.over:
            try:
                found = self.desktop.popup_pictures()
                if found != self.popups:
                    self.popups = found
            except Exception:  # noqa: BLE001 - it closed while being looked at
                self.popups = []
            time.sleep(0.15)

    def next(self, seen: int, wait: float):
        """(number, image, when it changed) once it is newer than `seen`, or None after `wait` seconds."""
        with self.cond:
            if self.seq <= seen:
                self.cond.wait(wait)
            return (self.seq, self.image, self.changed) if self.seq > seen else None

    def stop(self) -> None:
        self.over = True
        if self.proc:
            self.proc.kill()
        for t in self.threads:
            t.join(5)


class Socket:
    """The server's end of one WebSocket (RFC 6455), as much of it as the page uses."""

    def __init__(self, req):
        key = req.headers.get("Sec-WebSocket-Key", "")
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        self.sock, self.file = req.connection, req.rfile
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(QUIET)
        self.lock = threading.Lock()
        self.sock.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")

    def _frame(self, op: int, data: bytes) -> None:
        n = len(data)
        size = bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)
        with self.lock:
            self.sock.sendall(bytes([0x80 | op]) + size + data)

    def send(self, data: dict | bytes) -> None:
        if isinstance(data, bytes):
            self._frame(2, data)
        else:
            self._frame(1, json.dumps(data).encode())

    def _exactly(self, n: int) -> bytes:
        data = self.file.read(n)
        if len(data) < n:
            raise ConnectionError("closed")
        return data

    def read(self) -> dict:
        """The next message. ConnectionError or a timeout when the phone has gone."""
        whole = b""
        while True:
            first, second = self._exactly(2)
            n = second & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._exactly(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._exactly(8))[0]
            if not second & 0x80 or len(whole) + n > MESSAGE_BYTES:
                raise ConnectionError("not a message from the page")
            mask = self._exactly(4)
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(self._exactly(n)))
            op = first & 0x0F
            if op == 8:
                raise ConnectionError("closed")
            if op == 9:
                self._frame(10, data)
            elif op in (0, 1, 2):
                whole += data
                if first & 0x80:
                    got = json.loads(whole)
                    if not isinstance(got, dict):
                        raise ValueError
                    return got

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class LiveView:
    """One question's view. `start` returns the link, or "" when it can't be offered."""

    def __init__(self, desktop, folder: Path, n: int, question: str = "", kind: str = "captcha"):
        self.desktop, self.folder, self.n = desktop, Path(folder), n
        self.question, self.kind = question, kind
        self.token = secrets.token_hex(16)  # letters and digits only: chat apps turn _ and - into formatting
        self.server: ThreadingHTTPServer | None = None
        self.lock = threading.Lock()  # opening and closing the screen, the hand and the phone's connection
        self.screen: Screen | None = None
        self.hand = None
        self.phone: Socket | None = None  # the newest one: opening the link again takes over
        self.map: dict = {}
        self.mapper: threading.Thread | None = None
        self.over = ""  # how it ended: "done", "giveup" or "closed"
        self.until = 0.0  # when the question runs out (time.time()), 0 for not known
        self.passed = False  # whether the check says it has passed
        self.touched = self.left = 0.0  # when the last touch came, and when the phone went away (time.monotonic())
        self.used = 0  # taps, drags, keys and text sent: counted, never what they were
        self.url = ""
        self.door = view_password.Door()

    def start(self) -> str:
        where = host()
        if not where:
            return ""
        view = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # nothing about requests is logged
                pass

            def do_GET(self):
                view._get(self)

            def do_POST(self):
                view._post(self)

        try:
            self.server = ThreadingHTTPServer((where, 0), Handler)
        except OSError:
            return ""
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        shown = f"[{where}]" if ":" in where else where
        self.url = f"http://{shown}:{self.server.server_address[1]}/{self.token}/"
        return self.url

    def stop(self) -> None:
        with self.lock:
            self.over = self.over or "closed"
            phone, hand, screen, mapper = self.phone, self.hand, self.screen, self.mapper
            self.hand = self.screen = None
        if phone:
            try:
                phone.send({"t": "over", "how": self.over})
            except OSError:
                pass
            phone.close()
        if hand:
            hand.close()
        if screen:
            screen.stop()
        if mapper:
            mapper.join(5)  # the errand uses the same connection to the browser next
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def busy(self) -> bool:
        """Whether the owner is working in it right now: their time doesn't run out under their fingers."""
        return bool(self.phone and self.used and time.monotonic() - self.touched < BUSY_FOR)

    def lasts(self, seconds: float) -> None:
        """How much longer the question waits, for the page to say when it is nearly over."""
        self.until = time.time() + seconds
        if phone := self.phone:
            try:
                phone.send({"t": "left", "s": round(seconds)})
            except OSError:
                pass

    # requests

    def _mine(self, req) -> str | None:
        """The path after the token, or None for anything else ("/token" without its slash is the page too)."""
        path = req.path.split("?", 1)[0]
        prefix = f"/{self.token}/"
        if path == prefix[:-1]:
            return "/"
        if not path.startswith(prefix):
            return None
        return path[len(prefix):]

    def _send(self, req, code: int, body: bytes, kind: str) -> None:
        req.send_response(code)
        req.send_header("Content-Type", kind)
        req.send_header("Content-Length", str(len(body)))
        req.send_header("Cache-Control", "no-store")
        req.send_header("Referrer-Policy", "no-referrer")
        req.send_header("X-Frame-Options", "DENY")
        req.end_headers()
        req.wfile.write(body)

    def _note(self, req, what: str) -> None:
        """Whether requests arrive, for when the owner says the link didn't work: when, from where, what kind.
        Never the token, the path or anything typed."""
        try:
            with open(self.folder / "view.log", "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {req.client_address[0]} {what}\n")
        except OSError:
            pass

    def _get(self, req) -> None:
        what = self._mine(req)
        if what == "/":  # the slash the page's own links need
            req.send_response(301)
            req.send_header("Location", f"/{self.token}/")
            req.send_header("Content-Length", "0")
            req.end_headers()
        elif what in ("", "live") and not view_password.known(req.headers.get("Cookie")):
            self._note(req, "asked for the password")
            self._ask(req, 200 if what == "" else 403)
        elif what == "":
            self._note(req, "page")
            self._send(req, 200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif what == "live" and req.headers.get("Upgrade", "").lower() == "websocket":
            self._note(req, "connected")
            req.close_connection = True
            self._live(req)
            self._note(req, f"left after {self.used} touches and keys in all")
        else:
            if req.path != "/favicon.ico":
                self._note(req, "wrong link")
            self._send(req, 404, GONE.encode(), "text/html; charset=utf-8")

    def _ask(self, req, code: int, said: str = "") -> None:
        self._send(req, code, PASSWORD.replace("SAID", said).encode(), "text/html; charset=utf-8")

    def _post(self, req) -> None:
        """The password, typed on a phone that hasn't given it before."""
        req.close_connection = True
        try:
            size = int(req.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if self._mine(req) != "" or not 0 < size <= 1000:
            self._send(req, 404, GONE.encode(), "text/html; charset=utf-8")
            return
        typed = parse_qs(req.rfile.read(size).decode("utf-8", "replace")).get("password", [""])[0]
        with self.lock:
            good = self.door.opens(typed)
            shut = self.door.shut()
        if not good:
            self._note(req, "wrong password")
            self._ask(req, 429 if shut else 403, "Too many tries. Wait a minute, then try again." if shut
                      else "That isn't it.")
            return
        self._note(req, "gave the password")
        req.send_response(303)
        req.send_header("Location", f"/{self.token}/")
        req.send_header("Set-Cookie", view_password.cookie())
        req.send_header("Cache-Control", "no-store")
        req.send_header("Content-Length", "0")
        req.end_headers()

    # the live connection

    def _live(self, req) -> None:
        phone = Socket(req)
        with self.lock:
            if self.over:
                self._moved(phone, self.over)
                return
            old, self.phone = self.phone, phone
            try:
                self.screen = self.screen or Screen(self.desktop)
                self.hand = self.hand or self.desktop.hand()
            except Exception:  # noqa: BLE001 - the errand's screen has gone
                phone.close()
                return
            if self.mapper is None:
                self.mapper = threading.Thread(target=self._watch_map, daemon=True)
                self.mapper.start()
        if old:  # not waited for: a phone that dropped off takes its time
            threading.Thread(target=self._moved, args=(old,), daemon=True).start()
        acked = [0]
        sender = threading.Thread(target=self._pictures, args=(phone, self.screen, acked), daemon=True)
        try:
            phone.send({"t": "hello", "w": self.desktop.width, "h": self.desktop.height, "kind": self.kind,
                        "question": self.question})
            if self.map:
                phone.send({"t": "map", **self.map})
            if self.passed:
                phone.send({"t": "passed", "on": True})
            if self.until:
                phone.send({"t": "left", "s": round(self.until - time.time())})
            sender.start()
            while not self.over and self.phone is phone:
                message = phone.read()
                if self.phone is not phone:
                    break
                if message.get("t") == "ack":
                    acked[0] += 1
                else:
                    self._act(phone, message)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # the phone went away, or sent nonsense: the page connects again
        except Exception:  # noqa: BLE001 - not the errand's own display any more, or it has gone
            pass
        finally:
            with self.lock:
                if self.phone is phone:
                    self.phone, self.left = None, time.monotonic()
                    if self.hand:
                        try:
                            self.hand.up()  # a finger never stays down when the phone goes away
                        except OSError:
                            self.hand = None
            phone.close()

    def _moved(self, old: Socket, how: str = "moved") -> None:
        """Tells a page that another one has taken over, or the two would take the view from each other for ever."""
        try:
            old.send({"t": "over", "how": how})
        except OSError:
            pass
        old.close()

    def _pictures(self, phone: Socket, screen: Screen, acked: list[int]) -> None:
        """Each change of the screen, as soon as the phone has room for it, and a sharper one once it is still."""
        seen, sent, sharp = 0, 0, True
        try:
            while not self.over and self.phone is phone:
                if sent - acked[0] >= IN_FLIGHT:
                    time.sleep(0.01)
                    continue
                got = screen.next(seen, 0.1)
                if got:
                    seen, sharp = got[0], False
                    quality = QUALITY
                elif not sharp and time.monotonic() - screen.changed > STILL_AFTER:
                    got, sharp, quality = (seen, screen.image, 0), True, STILL_QUALITY
                else:
                    continue
                out = io.BytesIO()
                got[1].save(out, "JPEG", quality=quality)
                phone.send(out.getvalue())
                sent += 1
        except (OSError, AttributeError):
            phone.close()

    def _watch_map(self) -> None:
        looked = 0.0
        while not self.over:
            phone = self.phone
            if self.kind == "captcha" and (phone or self.used) and time.monotonic() - looked > 1:
                self._watch_check(phone)
                looked = time.monotonic()
            if phone:
                new = self.desktop.touch_map()
                if new and new != self.map:
                    self.map = new
                    try:
                        phone.send({"t": "map", **new})
                    except OSError:
                        pass
            time.sleep(0.25)

    def _watch_check(self, phone: Socket | None) -> None:
        """Tells the page once the check has passed. When the owner leaves then without tapping Done, that is their
        answer: they did what was asked, and anything final still needs their yes."""
        passed = bool(self.desktop.check_passed())
        if passed != self.passed:
            self.passed = passed
            if phone:
                try:
                    phone.send({"t": "passed", "on": passed})
                except OSError:
                    pass
        with self.lock:
            if passed and self.used and not self.over and self.phone is None and time.monotonic() - self.left > LEFT_FOR:
                self._answer("done")

    def _answer(self, how: str) -> None:
        self.over = how
        write_json(self.folder / ANSWER, {"n": self.n, "answer": "done" if how == "done" else "no",
                                          "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "view": True})

    def _point(self, data: dict) -> tuple[int, int]:
        x, y = int(float(data["x"])), int(float(data["y"]))
        return max(0, min(x, self.desktop.width - 1)), max(0, min(y, self.desktop.height - 1))

    def _act(self, phone: Socket, data: dict) -> None:
        what, hand = data.get("t"), self.hand
        if what in ("done", "giveup"):
            self._answer(what)
            phone.send({"t": "over", "how": what})
            return
        if what == "ping":
            phone.send({"t": "pong"})
            return
        if hand is None:
            raise ConnectionError("the errand's screen has gone")
        if what == "move":
            hand.move(*self._point(data))
            return
        if what == "up":
            hand.up()
            return
        if what == "tap":
            hand.tap(*self._point(data))
        elif what == "down":
            hand.down(*self._point(data))
        elif what == "wheel":
            hand.wheel(*self._point(data), int(data["n"]))
        elif what == "text":
            text = "".join(c for c in str(data["s"])[:TEXT_CHARS] if c.isprintable())
            if text:
                hand.text(text)
        elif what == "key":
            hand.key(str(data["k"]), int(data.get("n") or 1))
        else:
            return
        self.used += 1
        self.touched = time.monotonic()


PAGE = Path(__file__).with_name("live.html")

GONE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Link ended</title></head>
<body style="font: 17px/1.4 -apple-system, system-ui, sans-serif; margin: 0; padding: 32px; min-height: 100vh;
box-sizing: border-box; display: flex; flex-direction: column; justify-content: center; background: #23272e; color: #a9b1bd">
<h1 style="margin: 0 0 8px; font-size: 26px; color: #f3f4f6">This link has ended</h1>
<p style="margin: 0">The errand has moved on or stopped waiting. The chat has the rest.</p>
</body></html>
"""

PASSWORD = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Password</title></head>
<body style="font: 17px/1.4 -apple-system, system-ui, sans-serif; margin: 0; padding: 32px; min-height: 100vh;
box-sizing: border-box; display: flex; flex-direction: column; justify-content: center; background: #23272e; color: #a9b1bd">
<form method="post" style="margin: 0"><label for="p" style="display: block; font-size: 26px; color: #f3f4f6">Password</label>
<p style="margin: 8px 0 16px">Asked once on each phone. On the computer, <code>black-box errand password</code> shows it.</p>
<input id="p" name="password" type="password" autocomplete="current-password" autocapitalize="none" autofocus required
style="font: inherit; width: 100%; max-width: 360px; box-sizing: border-box; padding: 12px; border: 1px solid #6b7280;
border-radius: 6px; background: #15181d; color: #f3f4f6">
<p role="alert" style="margin: 12px 0; min-height: 24px; color: #ffb4a8">SAID</p>
<button style="font: inherit; padding: 12px 24px; border: 0; border-radius: 6px; background: #f3f4f6; color: #15181d">Open</button>
</form></body></html>
"""
