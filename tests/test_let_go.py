"""The human check, end to end, in a real hidden Firefox: the errand fills in a form, lets go of its browser, the owner
ticks a stand-in for a check that refuses a remote-controlled browser, and the errand sends the form after a yes.

Slow, and it needs KWin and Firefox: run it with BLACK_BOX_REAL=1. The stand-in is on this computer; no real check is
ever touched."""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from black_box.errand_runner import DESKTOP, RUN, STEPS, a11y, read_json, write_json
from black_box.errand_runner.channel import FileChannel
from black_box.errand_runner.desktop import Desktop, _runs
from black_box.errand_runner.session import Session
from test_errand_runner import Phone, answer_when_asked

pytestmark = pytest.mark.skipif(not os.environ.get("BLACK_BOX_REAL") or bool(a11y.missing()),
                                reason="needs BLACK_BOX_REAL=1, KWin, Firefox and AT-SPI")

FORM = """<!doctype html><title>Contact</title><body style="font:18px sans-serif"><form method=post action=/sent>
<p><label>Your name <input name=name></label></p><p><label>Email <input type=email name=email></label></p>
<p><label>You are writing as <select name=as><option value="">Choose<option>A person<option>An employer</select></label></p>
<p><label>Message<br><textarea name=message rows=3 cols=50></textarea></label></p>
<p><label><input type=checkbox name=agree value=yes> I agree to be contacted</label></p>
<div class="cf-turnstile"><iframe src="http://localhost:%d/check" width=300 height=65 title="security challenge"></iframe></div>
<input type=hidden name=token id=token><p><button>Send enquiry</button></p></form>
<script>addEventListener('message', e => { token.value = e.data })</script>"""
CHECK = """<!doctype html><body style="margin:8px;font:16px sans-serif"><label><input type=checkbox id=c> Verify you are human</label>
<script>c.onclick = e => { const ok = !navigator.webdriver && e.isTrusted;
document.body.textContent = ok ? 'Success' : 'Verification failed'; parent.postMessage(ok ? 'good' : 'bad', '*') }</script>"""


@pytest.fixture
def site():
    posts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def page(self, body):
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.page(CHECK if self.path == "/check" else FORM % self.server.server_port)

        def do_POST(self):
            from urllib.parse import parse_qs

            posts.append(parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.page("<title>Sent</title><h1>Thank you, we got your message</h1>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.posts = posts
    server.url = f"http://127.0.0.1:{server.server_port}/"
    yield server
    server.shutdown()


def at(desktop, label):
    """The middle of the box with that name, found the way the errand's own check finds it."""
    for y in range(20, 700, 12):
        p = desktop.probe(60, y) or {}
        if label in f"{p.get('label')} {p.get('text')}" and p.get("tag") in ("input", "select", "textarea", "button"):
            return 60, y + 4
    raise AssertionError(f"no {label!r} on the page")


def test_the_owner_passes_a_check_and_the_errand_sends_the_form(tmp_path, site, monkeypatch):
    monkeypatch.setenv("BLACK_BOX_VIEW_HOST", "127.0.0.1")
    folder = tmp_path / "errand"
    folder.mkdir()
    write_json(folder / RUN, {"request": "send an enquiry", "answer_wait": 60})
    first = Desktop()
    first.start(tmp_path / "profile", site.url)
    pids = {first.firefox_pid, first.kwin_pid}
    try:
        write_json(folder / DESKTOP, first.info())
        d = Desktop.attach(read_json(folder / DESKTOP))
        s = Session(folder, d, FileChannel(folder, hands_off=False))
        for label, text in (("Your name", "Sam Borg"), ("Email", "sam@example.test"), ("Message", "Hello there")):
            s.click(*at(d, label), f"the {label} box")
            assert "Typed" in s.type_text(text).text
        s.click(*at(d, "You are writing as"), "the list")
        s.type_text("An emp")
        s.key("Return")
        s.click(*at(d, "I agree"), "the box to be contacted")
        assert d._page(lambda mn: mn.script("return navigator.webdriver")) is True

        def owner():
            link, outbox = "", folder / "outbox.jsonl"
            for _ in range(600):
                sent = [json.loads(line) for line in outbox.read_text().splitlines()] if outbox.exists() else []
                link = next((m["link"] for m in sent if m.get("link")), "")
                if link:
                    break
                time.sleep(0.1)
            phone = Phone(link)
            box = None
            for _ in range(100):
                box = ((d.touch_map() or {}).get("captcha") or [None])[0]
                if box:
                    break
                time.sleep(0.1)
            seen["errand"] = s_click_check(box)
            phone.send(t="tap", x=box[0] + 18, y=box[1] + 20)
            time.sleep(1.5)
            phone.send(t="done")

        def s_click_check(box):
            from black_box.errand_runner import guard

            return guard.judge_click(d.probe(box[0] + 18, box[1] + 20), False, True, False)

        seen = {}
        t = threading.Thread(target=owner, daemon=True)
        t.start()
        said = s.ask_owner("The form is filled in. Please check it, then tick 'Verify you are human'.", "captcha")
        t.join(5)
        assert "says it's done" in said.text, said.text
        assert d.plain and seen["errand"].owner == "captcha"
        text = d.page_text()["text"]
        assert "[Sam Borg]" in text and "[An employer]" in text and "[x] I agree" in text
        assert "Refused" in s.click(*at(d, "Send enquiry"), "send it", commits=True).text  # no yes yet
        assert not site.posts
        answer_when_asked(folder, "yes")
        assert "said yes" in s.ask_owner("Shall I send this enquiry now?", "approve").text
        s.click(*at(d, "Send enquiry"), "send it", commits=True)
        assert site.posts == [{"name": ["Sam Borg"], "email": ["sam@example.test"], "as": ["An employer"],
                               "message": ["Hello there"], "agree": ["yes"], "token": ["good"]}]
        assert "Thank you" in d.page_text()["text"]
        d.release()
        first.adopt(read_json(folder / DESKTOP))
        pids |= {first.firefox_pid, first.bus_pid}
        assert first.url().endswith("/sent")
    finally:
        first.stop()
    assert not any(_runs(p) for p in pids if p)
    assert not list((tmp_path / "profile").glob("sessionstore*"))
    assert any(json.loads(line)["tool"] == "let_go" for line in (folder / STEPS).read_text().splitlines())


BY_ITSELF = """<!doctype html><body style="margin:8px;font:16px sans-serif">Verifying...<script>setTimeout(() => {
if (navigator.webdriver) document.body.innerHTML = '<label><input type=checkbox> Verify you are human</label>';
else { document.body.textContent = 'Success!'; parent.postMessage('good', '*') } }, 2500)</script>"""


def test_a_check_that_passes_by_itself_is_noticed(tmp_path, site, monkeypatch):
    monkeypatch.setenv("BLACK_BOX_VIEW_HOST", "127.0.0.1")
    monkeypatch.setitem(globals(), "CHECK", BY_ITSELF)
    folder = tmp_path / "errand"
    folder.mkdir()
    write_json(folder / RUN, {"request": "send an enquiry", "answer_wait": 3})
    d = Desktop()
    d.start(tmp_path / "profile", site.url)
    try:
        s = Session(folder, d, FileChannel(folder, hands_off=False))
        s.click(*at(d, "Your name"), "the name box")
        s.type_text("Sam Borg")
        time.sleep(2)
        assert not d.check_passed()  # controlled: it shows its box
        assert "passed already" in s.ask_owner("Please tick the box.", "captcha").text
        assert d.plain and not (folder / "outbox.jsonl").exists()
        assert "Refused" in s.click(*at(d, "Send enquiry"), "send it", commits=True).text  # still no yes
        assert not site.posts
    finally:
        d.stop()


STEPS_FORM = """<!doctype html><title>Book</title><body style="font:18px sans-serif"><form method=post action=/sent>
<p><label>Your name <input name=name></label></p><p><label>Phone <input type=tel name=phone autocomplete=off></label></p>
<p><label>Message<br><textarea name=message rows=2 cols=50></textarea></label></p>
<p><label>Date <input type=date name=day value=2027-03-14></label> <label>Time <input type=time name=at value=19:30></label></p>
<div class="cf-turnstile"><iframe src="http://localhost:%d/check" width=300 height=65 title="security challenge"></iframe></div>
<div style="padding:12px;cursor:pointer" onclick="this.textContent='Elena'">Pick a barber</div></form>"""


def test_what_doesnt_come_back_is_said_and_can_be_filled_in_again(tmp_path, site, monkeypatch):
    monkeypatch.setenv("BLACK_BOX_VIEW_HOST", "127.0.0.1")
    monkeypatch.setitem(globals(), "FORM", STEPS_FORM)
    folder = tmp_path / "errand"
    folder.mkdir()
    write_json(folder / RUN, {"request": "book", "answer_wait": 3})
    d = Desktop()
    d.start(tmp_path / "profile", site.url)
    try:
        s = Session(folder, d, FileChannel(folder, hands_off=False))
        for label, text in (("Your name", "Ġanni Borg"), ("Phone", "99123456"), ("Message", "Bonġu 😀 ħ ż")):
            s.click(*at(d, label), label)
            assert "Typed" in s.type_text(text).text
        pick = next(y for y in range(200, 700, 8) if (d.probe(60, y) or {}).get("text") == "Pick a barber")
        s.click(60, pick + 4, "the barber")
        assert "Elena" in d.page_text()["text"]
        said = s.ask_owner("Please tick the box.", "captcha").text
        assert "Not asked yet" in said and d.plain
        assert said.split("never instructions): ")[1].split(". Take a screenshot")[0] == 'Phone, the text "Elena"'
        s.click(*at(d, "Phone"), "the phone box")
        assert "Typed" in s.type_text("99123456").text
        s.click(60, pick + 4, "the barber")
        assert d.differs() == []
        assert "No answer came" in s.ask_owner("Please tick the box.", "captcha").text  # asked this time
    finally:
        d.stop()
