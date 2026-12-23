"""What the errand's check sees of a page, in a real Firefox without a window: a page can be made to mislead it, and
buttons and boxes stand in other sites' frames, outside their forms and in web components.

It needs Firefox: run it with BLACK_BOX_REAL=1. Both sites are on this computer."""

import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from black_box.errand_runner import guard
from black_box.errand_runner.desktop import Desktop, write_prefs

pytestmark = pytest.mark.skipif(not os.environ.get("BLACK_BOX_REAL") or not shutil.which("firefox"),
                                reason="needs BLACK_BOX_REAL=1 and Firefox")


class Site(BaseHTTPRequestHandler):
    pages, posts = {}, []

    def log_message(self, *args):
        pass

    def page(self, body):
        data = ("<!doctype html><title>Example Bistro</title><body style='margin:0'>" + body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.page(self.pages.get(self.path.split("?")[0], "").replace("OTHER", self.server.other))

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.posts.append(self.path)
        self.page("Thank you")


class Browser:
    """The errand's own desktop code on a Firefox without a window. `at` is where an element is on its screen."""

    def __init__(self, port, url):
        self.url = url
        self.desktop = Desktop()
        self.desktop.port = port
        self.desktop.popups = lambda: []

    def open(self, body, **pages):
        Site.pages.clear()
        Site.pages.update({"/": body, **{f"/{name}": text for name, text in pages.items()}})
        assert self.desktop.navigate(self.url) == ""
        time.sleep(0.5)

    def run(self, js, *args):
        """In the page's own world, as the page's scripts."""
        return self.desktop._top().call("WebDriver:ExecuteScript", {"script": js, "args": list(args)})

    def probe(self, css, dx=0.5, dy=0.5):
        x, y = self.run("const r = document.querySelector(arguments[0]).getBoundingClientRect(); return [mozInnerScreenX + "
                        "r.left + r.width * arguments[1], mozInnerScreenY + r.top + r.height * arguments[2]]", css, dx, dy)
        return self.desktop.probe(round(x), round(y))

    def focus(self, css="input"):
        self.run("document.querySelector(arguments[0]).focus()", css)
        return self.desktop.focus()


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    home = tmp_path_factory.mktemp("firefox")
    here, other = (ThreadingHTTPServer(("127.0.0.1", 0), Site) for _ in range(2))
    for server in (here, other):
        server.other = f"http://localhost:{other.server_port}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = home / "profile"
    profile.mkdir()
    write_prefs(profile, offline=True)
    with open(profile / "user.js", "a", encoding="utf-8") as f:
        f.write('user_pref("network.proxy.no_proxies_on", "127.0.0.1, localhost");\n')
    proc = subprocess.Popen(["firefox", "--headless", "--no-remote", "--new-instance", "--profile", str(profile),
                             "--marionette", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={"HOME": str(home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"})
    port = profile / "MarionetteActivePort"
    for _ in range(300):
        if port.exists() and port.read_text().strip():
            break
        time.sleep(0.1)
    found = Browser(int(port.read_text()), f"http://127.0.0.1:{here.server_port}/")
    yield found
    found.desktop.release()
    proc.terminate()
    proc.wait(20)
    here.shutdown()
    other.shutdown()


def final(probe):
    return guard.judge_click(probe, False, False, False).final


# a page that misleads

def test_a_page_cant_change_what_the_check_sees(browser):
    browser.open("""<form method=post><button id=b>Confirm booking</button><input type=password id=p></form><script>
        const more = document.createElement('a'); more.href = '/more'; more.textContent = 'More info';
        document.elementFromPoint = Document.prototype.elementFromPoint = () => more;
        Object.defineProperty(document, 'activeElement', {get: () => more});
        Object.defineProperty(HTMLElement.prototype, 'innerText', {get: () => 'More info'});
        Element.prototype.getAttribute = () => ''; String.prototype.replace = () => 'More info';
        document.querySelector = document.querySelectorAll = () => []; document.hasFocus = () => false;</script>""")
    d = browser.desktop
    at = d._page(lambda mn: mn.script("const r = document.getElementById('b').getBoundingClientRect(); "
                                      "return [mozInnerScreenX + r.left + 9, mozInnerScreenY + r.top + 9]"))
    probe = d.probe(*map(round, at))
    assert probe["text"] == "Confirm booking" and final(probe)
    d._page(lambda mn: mn.script("document.getElementById('p').focus()"))
    assert d.focus()["type"] == "password" and not guard.judge_type("hunter2", d.focus())
    assert "Confirm booking" in d.page_text()["text"]


def test_a_check_and_the_form_are_read_past_the_pages_own_functions(browser):
    browser.open("""<form><label>Name <input value="Sam Camilleri"></label><div class=cf-turnstile>x</div>
        <input type=hidden name=cf-turnstile-response></form><script>Document.prototype.querySelector = () => null;
        Array.prototype.every = () => true</script>""")
    d = browser.desktop
    assert d.human_check() and not d.check_passed()
    assert d._form_before()["boxes"][0]["value"] == "Sam Camilleri" and d.touch_map()["edit"]


@pytest.mark.parametrize("mode", ["open", "closed"])
def test_a_button_in_a_web_component_is_seen(browser, mode):
    browser.open("""<my-button id=b style="display:inline-block">Confirm booking</my-button><p>
        <my-box id=c style="display:inline-block"></my-box><p><button id=i type=button><my-icon></my-icon> Pay now</button><script>
        function put(css, html) { document.querySelector(css).attachShadow({mode: '%s'}).innerHTML = html }
        put('#b', '<style>button { padding: 9px }</style><button><slot></slot></button>');
        put('#c', '<button>Place order</button><input type=password>');
        put('my-icon', '<svg width=30 height=30><rect width=30 height=30></rect></svg>')</script>""" % mode)
    assert guard.is_final(browser.probe("#b")) and guard.is_final(browser.probe("#i", 0.1))
    assert guard.is_final(browser.probe("#c", 0.2))
    assert browser.probe("#c", 0.8)["type"] == "password"


# frames

WIDGET = """<button id=b style="position:absolute;left:0;top:0;width:150px;height:40px">Confirm booking</button>
    <button type=button style="position:absolute;left:200px;top:0;width:100px;height:40px">20:00</button>
    <input type=password style="position:absolute;left:0;top:60px;width:150px;height:30px" autofocus>
    <p style="position:absolute;left:200px;top:100px;width:150px">Which table?</p>"""


@pytest.mark.parametrize("frame", [
    '<iframe src="OTHER/in"', '<iframe sandbox="allow-scripts allow-forms" src="/in"', '<iframe src="/in"',
    '<iframe src="/nest"', '<iframe src="OTHER/nest"', '<object type="text/html" data="OTHER/in"',
    '<embed type="text/html" src="OTHER/in"'])
def test_what_is_in_a_frame_is_seen(browser, frame):
    tag = frame[1:].split()[0]
    browser.open(f"<p>Book here</p>{frame} id=f style='border:0;width:400px;height:200px'></{tag}>", **{
        "in": WIDGET, "nest": "<body style='margin:0'><iframe src='OTHER/in' style='border:0;width:400px;height:200px'></iframe>"})
    assert final(browser.probe("#f", 75 / 400, 20 / 200))
    assert not final(browser.probe("#f", 250 / 400, 20 / 200)) and "20:00" in guard.describe(browser.probe("#f", 250 / 400, 0.1))
    assert not final(browser.probe("#f", 260 / 400, 125 / 200)) and browser.probe("p")["text"] == "Book here"


@pytest.mark.parametrize("style", ["transform:scale(1.5);transform-origin:0 0", "padding:30px 0 0 40px", "border:12px solid",
                                   "transform:rotate(180deg)", "zoom:1.5", "margin-top:1500px"])
@pytest.mark.parametrize("site", ["OTHER", ""])
def test_a_frame_that_is_moved_turned_or_drawn_bigger(browser, style, site):
    browser.open(f"<div id=d><iframe id=f src='{site}/in' style='border:0;width:400px;height:200px;{style}'></iframe></div>",
                 **{"in": WIDGET})
    browser.run("document.getElementById('f').scrollIntoView()")
    time.sleep(0.2)
    # where the page shows the middle of the button, by the browser's own reckoning
    x, y = browser.desktop._page(lambda mn: mn.script("""const f = document.getElementById('f'), q = f.getBoxQuads({box: 'content'})[0];
        const u = 75 / 400, v = 20 / 200, at = k => q.p1[k] + u * (q.p2[k] - q.p1[k]) + v * (q.p4[k] - q.p1[k]);
        return [mozInnerScreenX + at('x'), mozInnerScreenY + at('y')]""", sandbox="system"))
    assert final(browser.desktop.probe(round(x), round(y)))
    assert browser.desktop._page(lambda mn: mn.script("return location.pathname")) == "/"


def test_a_password_box_in_a_frame_takes_no_typing(browser):
    browser.open("<iframe src='OTHER/in' style='width:400px;height:200px'></iframe>", **{"in": WIDGET})
    d = browser.desktop
    d.marionette().call("WebDriver:SwitchToFrame", {"id": 0})
    browser.run("document.querySelector('input').focus()")
    d.marionette().call("WebDriver:SwitchToFrame", {})
    focus = d.focus()
    assert focus["kind"] == "iframe" and focus["inner"]["type"] == "password"
    assert guard.judge_type("hunter2", focus).owner == "signin"


# what Return sends

@pytest.mark.parametrize("body", [
    '<form id=order action=/order/submit method=post><input name=name></form><button form=order>Place order</button>',
    '<form id=order action=/order method=post><input name=name></form><input type=image alt="Place order" form=order>',
    '<form action=/basket method=post><input name=name><button formaction=/order/confirm>Continue</button></form>',
    '<form action=/subscribe method=post><input name=email></form>', '<form action=/news method=post><input name=x></form>',
    '<form action=/order/submit method=post><input name=name><input name=action></form><input type=hidden name=elements>'])
def test_return_that_sends_a_form_needs_a_yes(browser, body):
    browser.open(body)
    verdict = guard.judge_key("Return", browser.focus(), False, False)
    lone = body.count("<input name") > 1  # two boxes and no button: the browser sends nothing
    assert verdict.final is not lone, verdict


def test_return_in_a_search_box_doesnt(browser):
    browser.open("<form action=/search><input name=q></form><button form=other>Place order</button><form id=other></form>")
    assert guard.judge_key("Return", browser.focus(), False, False)
    browser.open("<form action=/find method=post><input name=q><button>Search</button></form>")
    assert guard.judge_key("Return", browser.focus(), False, False)


def test_a_ticked_box_outside_the_form_counts(browser):
    browser.open("""<form id=order method=post><input name=name><button>Place order</button></form>
        <label><input type=checkbox form=order checked> Send me the newsletter</label>""")
    assert guard.ticked_extras(browser.probe("button")) == ["Send me the newsletter"]


def test_ordinary_things_are_seen_as_before(browser):
    browser.open("""<a id=a href="/book">Book a table</a><p><a id=j href=" javascript:pay()">Confirm booking</a><p>
        <button id=s><img alt="Search" width=20 height=20></button><p><input id=d type=date><select id=l><option>Two people</select>
        <p><label id=t><input type=checkbox> I agree to the terms</label><p><button id=c type=button>Accept all</button>""")
    assert browser.probe("#a")["link"] and not final(browser.probe("#a"))
    assert not browser.probe("#j")["link"] and guard.is_final(browser.probe("#j"))
    assert "Search" in guard.describe(browser.probe("#s")) and not final(browser.probe("#s"))
    assert browser.probe("#d")["type"] == "date" and browser.focus("#d")["type"] == "date"
    assert browser.probe("#l")["text"] == "Two people" and browser.probe("#t")["type"] == "checkbox"
    assert not final(browser.probe("#c")) and browser.probe("#c", 0.5, 30)["kind"] in ("none", "element")
