"""A one-time code in the boxes sites really have for it, typed in a hidden Firefox on a page of this computer: a row of boxes
that move on by themselves at once, a moment later or not at all, one box, and boxes in another site's frame.

Slow, and it needs KWin and Firefox: run it with BLACK_BOX_REAL=1."""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from black_box.errand_runner import RUN, STEPS, a11y, guard, write_json
from black_box.errand_runner.channel import FileChannel
from black_box.errand_runner.desktop import Desktop
from black_box.errand_runner.session import Session
from test_errand_runner import answer_when_asked

pytestmark = pytest.mark.skipif(not os.environ.get("BLACK_BOX_REAL") or bool(a11y.missing()),
                                reason="needs BLACK_BOX_REAL=1, KWin and Firefox")

HEAD = "<!doctype html><title>Example Bistro</title><body style='font:18px sans-serif'><h1>Pair your account</h1>"
ROW = HEAD + "<p>Enter the code from your app</p><form method=post action=/in>" + "".join(
    f"<input name=bistro_verification_code_{i} aria-label='Vakje {i + 1} van 4' LIMIT style='width:40px;height:40px'> "
    for i in range(4)) + """<button>Next</button></form><script>const all = [...document.querySelectorAll('input')];
all.forEach((e, i) => e.addEventListener('input', () => { const go = () => { if (e.value) (all[i + 1] || e).focus(); MORE };
  WHEN < 0 || (WHEN ? setTimeout(go, WHEN) : go()) }))</script>"""


def row(when, limit="maxlength=1", more=""):
    return ROW.replace("WHEN", str(when)).replace("LIMIT", limit).replace("MORE", more)


ALL_AT_ONCE = "if (i === 3 && all.every(e => e.value)) e.form.submit()"
ONE = HEAD + "<form method=post action=/in><label>Koppelcode <input name=c maxlength=4></label><button>Next</button></form>"
WIDE = row(0, "").replace("width:40px", "width:83px;box-sizing:border-box")  # no limit, and no longer small
FIELDS = "<!doctype html><title>Example Bistro</title><h1>We sent a code</h1><form>{}</form>"
SHORT = "<input {} style='width:{}px;box-sizing:border-box'> "
DATE = FIELDS.format("".join(SHORT.format(f"name={n}", 83) for n in ("day", "month", "year", "hour", "minute")))
ADDRESS = FIELDS.format("".join(SHORT.format(f"name=line{i}", w) for i, w in enumerate((118, 60, 40, 90))))
BELOW = FIELDS.format("".join(SHORT.format(f"name=guest_{i}", 110) + "<br>" for i in range(4)))
LARGE = FIELDS.format("".join(SHORT.format(f"name=guest_{i}", 130) for i in range(4)))
THREE = FIELDS.format("".join(SHORT.format(f"name=part_{i}", 83) for i in range(3)))
PAGES = {"/wide": WIDE, "/date": DATE, "/address": ADDRESS, "/below": BELOW, "/large": LARGE, "/three": THREE, "/at-once": row(0), "/later": row(120), "/never": row(-1), "/no-limit": row(0, ""), "/sends-itself": row(0, more=ALL_AT_ONCE),
         "/one": ONE, "/framed": HEAD + "<iframe src='http://localhost:PORT/at-once' width=700 height=400></iframe>",
         "/password": HEAD + "<form><label>Password <input type=password name=password autocomplete=one-time-code></label></form>"}


@pytest.fixture(scope="module")
def desktop(tmp_path_factory):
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
            self.page(PAGES.get(self.path, "").replace("PORT", str(self.server.server_port)))

        def do_POST(self):
            posts.append(parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.page("<title>In</title><h1>Welcome</h1>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    d = Desktop()
    d.start(tmp_path_factory.mktemp("profile"), "about:blank")
    d.posts, d.site = posts, f"http://127.0.0.1:{server.server_port}"
    yield d
    d.stop()
    server.shutdown()


def click_first(s, d):
    """Clicks the first box on the page, found the way the errand's own check finds it."""
    for y in range(60, 500, 12):
        for x in range(12, 400, 16):
            p = guard.innermost(d.probe(x, y) or {})
            if p.get("tag") == "input" and (p.get("place") or [1])[0] == 1:
                assert "Clicked" in s.click(x + 6, y + 4, "the code's box").text
                return
    raise AssertionError("no box on the page")


@pytest.mark.parametrize("page", ["/at-once", "/later", "/never", "/no-limit", "/wide", "/sends-itself", "/one", "/framed"])
def test_a_code_the_owner_gave_goes_into_the_boxes(tmp_path, desktop, page):
    d = desktop
    d.posts.clear()
    write_json(tmp_path / RUN, {"request": "pair the account", "answer_wait": 60})
    s = Session(tmp_path, d, FileChannel(tmp_path, hands_off=True))
    assert "Opened" in s.navigate(d.site + page).text
    click_first(s, d)
    assert "kind 'code'" in s.type_text("HWTR").text  # not without the owner
    answer_when_asked(tmp_path, "Koppelcode: HWTR")
    assert "You may type" in s.ask_owner("What is the pairing code in your app?", "code").text
    asked = json.loads((tmp_path / "outbox.jsonl").read_text().splitlines()[-1])["text"]
    assert ("localhost" in asked) is (page == "/framed") and "127.0.0.1" in asked
    typed = s.type_text("HWTR")
    assert "Typed the code (4 characters)" in typed.text
    if page != "/sends-itself":
        s.key("Return")
    for _ in range(50):
        if d.posts:
            break
        time.sleep(0.1)
    assert ["".join(v) for v in d.posts[-1].values()] in (list("HWTR"), ["HWTR"])
    assert "HWTR" not in (tmp_path / STEPS).read_text()


@pytest.mark.parametrize("page, at", [
    ("/wide", [1, 4]), ("/at-once", [1, 4]), ("/date", None), ("/address", None), ("/below", None), ("/large", None), ("/three", None)])
def test_only_boxes_that_are_alike_and_on_one_line_are_a_row_for_a_code(desktop, page, at):
    desktop.navigate(desktop.site + page)
    desktop.settle()
    desktop.key("Tab")
    box = guard.innermost(desktop.focus())
    assert box["tag"] == "input" and box.get("place") == at


def test_a_password_box_stays_shut_whatever_it_says_it_is(tmp_path, desktop):
    d = desktop
    write_json(tmp_path / RUN, {"request": "pair the account", "answer_wait": 60})
    s = Session(tmp_path, d, FileChannel(tmp_path, hands_off=True))
    s.navigate(d.site + "/one")
    click_first(s, d)
    answer_when_asked(tmp_path, "HWTR")
    s.ask_owner("What is the pairing code in your app?", "code")
    s.navigate(d.site + "/password")
    click_first(s, d)
    assert "password field" in s.type_text("HWTR").text


@pytest.mark.parametrize("page", ["/at-once", "/one"])
def test_a_code_goes_in_after_a_human_check_too(tmp_path, desktop, page):
    """In the ordinary browser that is left then, read through the accessibility interface."""
    d = Desktop()
    d.start(tmp_path / "profile", desktop.site + page)
    desktop.posts.clear()
    try:
        d.let_go()
        folder = tmp_path / "errand"
        folder.mkdir()
        write_json(folder / RUN, {"request": "pair the account", "answer_wait": 60})
        s = Session(folder, d, FileChannel(folder, hands_off=True))
        click_first(s, d)
        assert "kind 'code'" in s.type_text("HWTR").text
        answer_when_asked(folder, "Koppelcode: HWTR")
        assert "You may type" in s.ask_owner("What is the pairing code in your app?", "code").text
        assert "Typed the code (4 characters)" in s.type_text("HWTR").text
        assert "Ask the owner first" in s.key("Return").text  # every button needs a yes there
        answer_when_asked(folder, "yes")
        s.ask_owner("Shall I pair the account?", "approve")
        s.key("Return")
        for _ in range(50):
            if desktop.posts:
                break
            time.sleep(0.1)
        assert ["".join(v) for v in desktop.posts[-1].values()] in (list("HWTR"), ["HWTR"])
    finally:
        d.stop()
