"""The link into the DigiD app: when it is sent, and all the cases in which it isn't. The login, its number and the clinic are made up."""

import json
import os
import string
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import unquote

import pytest

from black_box import posted
from black_box.config import config_dir
from black_box.errand_runner import STEPS, a11y, digid, qr, scan
from black_box.errand_runner.channel import LiveChannel
from black_box.errand_runner.desktop import Desktop
from black_box.errand_runner.session import Session
from black_box.store import Store
from test_errand_runner import CODE_BOX, answer_when_asked, errand, everything
from test_scan import Kept, Screen, drawn, rows, screen

UUID = "0a1b2c3d-1111-4222-8333-444455556666"
LOGIN = f"digid-app-auth://app_session_id={UUID}&lb=node-1&at=1700000000&host=digid.nl"
REAL = f"digid-app-auth://app_session_id={UUID}&lb=&at=1700000000&host=digid.nl&verification_code=HWTR"  # as the page has it now
TEXT = "Stap 2 van 3\nInloggen bij\n\nExample Clinic\nScan de QR-code met de DigiD app\nHulp nodig?"
PAGE = {"code": REAL, "heads": ["Scan de QR-code met de DigiD app"], "text": TEXT}
ASK = "Scan this with your DigiD app to log in to Example Clinic?"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    s.init()
    return s


@pytest.fixture(autouse=True)
def turned_on():
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "config.toml").write_text("errand_digid_link = true\n")


class Page(Screen):
    def __init__(self, *pages, **kw):
        super().__init__(*pages, **kw)
        self.current, self.page = "https://digid.nl/inloggen", dict(PAGE)

    def read_top(self, js):
        return self.current, self.page


class Chat(Kept):
    """Keeps the messages that are kept nowhere else."""

    def __init__(self, folder):
        super().__init__(folder)
        self.links = []

    def post_unkept(self, text):
        self.links.append(text)
        return True


def login(store, *pages, code="Koppelcode: HWTR", typed="HWTR", **run):
    """A login up to its QR code: the owner gave the code from their app, and it was typed."""
    folder = errand(store, **run)
    d = Page(*(pages or [screen(drawn(rows(50)))]), focus=CODE_BOX)
    now = [1000.0]
    s = Session(folder, d, Chat(folder), clock=lambda: now[0], sleep=lambda s: time.sleep(0.001))
    s.now = now
    if code:
        answer_when_asked(folder, code)
        s.ask_owner("What is the pairing code in your DigiD app?", "code")
        for part in [typed] if isinstance(typed, str) else typed:
            s.type_text(part)
    d.looks_at = 0
    s.channel.got.clear()
    return s, d


def why(s):
    """What the steps say about the link."""
    return [json.loads(x)["result"] for x in (s.folder / STEPS).read_text().splitlines() if '"app_link"' in x]


def show(s):
    answer_when_asked(s.folder, "done", after=0.05)
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert s.channel.got  # the picture goes, link or not
    return s.channel.links


def test_a_login_the_owner_gave_a_code_for_comes_with_a_link(store):
    s, _ = login(store)
    said, = show(s)
    url = said[said.index("](") + 2:said.index(")")]
    assert url.startswith("https://app.digid.nl/digid-app?browser=safari&data=") and url.count("&") == 1
    assert unquote(url.split("&data=")[1]) == REAL
    assert set(url) <= set(string.ascii_letters + string.digits + ":/?=&-%._") and "[open the DigiD app](" in said  # no way out of the brackets
    assert 'names "Example Clinic"' in said and "log in again: ignore that" in said and len(said.replace(url, "")) < 200
    assert s.approvals.live(s.clock()) is None


def test_the_link_follows_the_picture_at_once_and_the_two_texts_fit(store, monkeypatch):
    s, d = login(store)
    order = []
    ask, link, read = s.channel.ask, s.channel.post_unkept, d.read_top
    monkeypatch.setattr(s.channel, "ask", lambda *a, **kw: order.append("picture") or ask(*a, **kw))
    monkeypatch.setattr(s.channel, "post_unkept", lambda text: order.append("link") or link(text))
    monkeypatch.setattr(d, "read_top", lambda js: order.append("page") or read(js))
    show(s)
    assert order == ["page", "picture", "link"]  # nothing is looked up between the two
    text = s.channel.got[0][0]
    assert "link for this phone comes next" in text and "Photos" not in text and "I carry on by myself" in text


def test_without_a_link_the_picture_says_how_to_scan_it_and_so_does_a_link_that_failed(store, monkeypatch):
    s, d = login(store)
    d.page.update(text="Inloggen")
    show(s)
    assert "Photos" in s.channel.got[0][0] and "comes next" not in s.channel.got[0][0]
    s, _ = login(store)
    monkeypatch.setattr(s.channel, "post_unkept", lambda text: False)
    show(s)
    assert "could not be sent" in everything(s.folder) and "Photos" in everything(s.folder) and UUID not in everything(s.folder)
    assert why(s) == ["Not sent: the message didn't go."]


def test_the_link_is_written_nowhere(store):
    s, _ = login(store)
    show(s)
    s.finish("done", "Logged in.")
    kept = everything(s.folder) + "".join(p.read_text(errors="replace") for p in config_dir().rglob("*") if p.is_file())
    assert UUID not in kept and "digid-app" not in kept
    assert why(s) == ["Sent."]


def test_it_is_off_until_the_owner_turns_it_on(store):
    for text in ("", "errand_digid_link = false\n", 'errand_digid_link = "yes"\n', "errand_digid_link = \n"):
        (config_dir() / "config.toml").write_text(text)
        assert not digid.wanted()
    s, _ = login(store)
    assert show(s) == [] and why(s) == ["Not sent: off."]


@pytest.mark.parametrize("url, ok", [
    ("https://digid.nl/inloggen", True), ("https://www.digid.nl/x?y=1", True), ("https://a.b.digid.nl:443/", True),
    ("http://digid.nl/", False), ("https://digid.nl.example.com/", False), ("https://digid.nl@example.com/", False),
    ("https://digid.nl:443@example.com/", False), ("https://example.com/digid.nl", False), ("https://notdigid.nl/", False),
    ("https://xdigid.nl/", False), ("https://digid.nl./", False), ("https://digid.nl:8443/", False), ("https://xn--digd-7pa.nl/", False),
    ("https://dіgid.nl/", False), ("https://example.com\\.digid.nl/", False), ("https://example.com#.digid.nl", False),
    ("https://example.com?.digid.nl", False), ("https://.digid.nl/", False), ("https://me@digid.nl/", False),
    ("https://digid.nl:x/", False), ("https://[digid.nl/", False), ("javascript:0", False), ("", False), (None, False)])
def test_only_digids_own_pages_count(url, ok):
    assert digid.on_site(url) is ok


@pytest.mark.parametrize("payload", [
    "", None, LOGIN.replace("digid-app-auth", "digid-app-wid"), LOGIN.replace("digid-app-auth", "DIGID-APP-AUTH"),
    "https://digid.nl/?" + LOGIN.split("//")[1], LOGIN.replace("host=digid.nl", "host=digid.nl.example.com"),
    LOGIN.replace("host=digid.nl", "host=www.digid.nl"), LOGIN.replace("&host=digid.nl", ""), LOGIN + "&host=digid.nl",
    LOGIN + "&action=change_password", LOGIN + "&browser=safari", LOGIN + "&wid=1", LOGIN + "&", LOGIN + "&x",
    LOGIN.replace(UUID, "123"), LOGIN.replace(UUID, UUID + "0"), LOGIN.replace(UUID, UUID + "\n"), LOGIN.replace("node-1", "a%26action%3Dx"),
    REAL.replace("HWTR", "hwtr"), REAL.replace("HWTR", "HWT"), REAL.replace("HWTR", "HWTRX"), REAL.replace("HWTR", "4829"),
    REAL.replace("HWTR", ""), REAL.replace("HWTR", "BCDF"), REAL + "&verification_code=HWTR", REAL + "&action=activate",
    LOGIN.replace("1700000000", ""), LOGIN.replace("1700000000", "170000000"), LOGIN.replace("&lb=node-1", ""), LOGIN.replace("lb=", "lb"),
    LOGIN.replace("node-1", "a b"), LOGIN.replace("node-1", "x" * 65), " " + LOGIN, LOGIN + "#x"])
def test_only_a_login_and_nothing_else_makes_a_link(payload):
    assert digid.link(LOGIN, "HWTR")[0] and digid.link(REAL, "HWTR")[0] and digid.link(REAL, "hwtr")[0]
    to, reason = digid.link(payload, "HWTR")
    assert to == "" and reason


@pytest.mark.parametrize("payload, reason", [
    ("", "payload: none"), ("https://example.com/secret", "payload: another kind"), (REAL + "&new_key=secret&k%20=1", "payload: unknown new_key, ?"),
    (REAL.replace("HWTR", "BCDF"), "other letters than the owner gave"), (REAL.replace("1700000000", "secret"), "payload: unexpected form of at"),
    (LOGIN.replace("&host=digid.nl", ""), "payload: without host"), (LOGIN + "&at=1700000000", "payload: not key=value once each")])
def test_why_there_is_no_link_never_says_what_the_code_holds(payload, reason):
    assert digid.link(payload, "HWTR") == ("", reason)


def test_letters_in_the_code_need_the_ones_the_owner_gave():
    assert digid.link(REAL) == ("", "other letters than the owner gave")


@pytest.mark.parametrize("heads, text, name", [
    (["Welkom", "Inloggen bij Example Clinic"], "", "Example Clinic"), (["Inloggen bij\n  Example​ Clinic"], "", "Example Clinic"),
    ([], "Stap 3\nInloggen bij Example Clinic\nScan", "Example Clinic"), (["Log in to Example Clinic"], "", "Example Clinic"),
    (["Inloggen bij [Example](https://x.example) *Clinic*"], "", "Example (https x.example) Clinic"),
    (["Inloggen bij " + "Kliniek " * 12], "", ("Kliniek " * 12)[:59].rstrip() + "…"),
    (["Scan de QR-code met de DigiD app"], TEXT, "Example Clinic"), (["Inloggen bij"], TEXT, "Example Clinic"),
    (["Inloggen bij\nExample Clinic"], "", "Example Clinic"), ([], "Log in to\n \n\tExample   Clinic \n", "Example Clinic"),
    ([], "Logging in to:\nExample Clinic", "Example Clinic"), ([], TEXT + "\nInloggen bij\nExample Clinic", "Example Clinic"),
    ([], TEXT + "\nInloggen bij\nOther Shop", ""), ([], TEXT + "\nInloggen bij Other Shop", ""), ([], "Example Clinic\nInloggen bij", ""),
    ([], "Inloggen bij\nStap 2 van 3\nExample Clinic", ""), ([], "Inloggen bij\nScan de QR-code met de DigiD app", ""),
    ([], "Inloggen bij\nDigiD", ""), (["Inloggen"], "Scan de code", ""), (["Inloggen bij"], "", ""), (["Inloggen bij 12"], "", ""),
    (["Inloggen bij Example Clinic", "Inloggen bij Other Shop"], "", ""), ([], "Hulp bij inloggen bij Example Clinic", "")])
def test_what_they_log_in_to_is_read_from_the_page_and_cleaned(heads, text, name):
    assert digid.service(heads, text) == name


@pytest.mark.parametrize("change, reason", [
    (lambda s, d: setattr(d, "current", "https://digid.nl.example.com/inloggen"), "other site"),
    (lambda s, d: setattr(d, "current", "https://www.digid.nl/inloggen"), "no recent code"),  # not where the code went
    (lambda s, d: d.page.update(text="Inloggen"), "no name"),
    (lambda s, d: d.page.update(code=REAL + "&action=activate"), "payload: unknown action"),
    (lambda s, d: d.page.update(code=REAL.replace("HWTR", "BCDF")), "other letters than the owner gave"),
    (lambda s, d: s.now.__setitem__(0, s.now[0] + digid.WITHIN + 1), "no recent code"),
    (lambda s, d: setattr(d, "read_top", lambda js: ("", {})), "page changed"),
    (lambda s, d: setattr(d, "read_top", lambda js: ("https://other.example/", d.page)), "other site"),  # it went on just then
    (lambda s, d: d.probes.update({(480, 340): {"kind": "iframe", "src": "https://digid.nl/", "now": "https://digid.nl/", "inner": {}}}),
     "other site"),
    (lambda s, d: setattr(d, "read_top", lambda js: 1 / 0), "ZeroDivisionError")])
def test_when_one_thing_is_amiss_there_is_only_the_code(store, change, reason):
    s, d = login(store)
    change(s, d)
    assert show(s) == [] and why(s) == [f"Not sent: {reason}."]
    assert UUID not in everything(s.folder) and "Clinic" not in why(s)[0]


@pytest.mark.parametrize("how", [
    {"code": ""}, {"code": "it expired"}, {"typed": ()}, {"typed": "HW"}, {"typed": ("HW", "HW")}, {"typed": "XXXX"}])
def test_without_a_code_of_theirs_that_was_typed_there_is_only_the_code(store, how):
    s, _ = login(store, **how)
    assert show(s) == [] and why(s) == ["Not sent: no recent code."]


def test_a_code_typed_in_pieces_counts(store):
    s, _ = login(store, typed=("HW", "TR"))
    assert len(show(s)) == 1


def test_a_code_on_another_site_doesnt_count(store):
    s, d = login(store, code="")
    d.current = "https://bistro.example/"
    answer_when_asked(s.folder, "HWTR")
    s.ask_owner("What is the pairing code in your app?", "code")
    s.type_text("HWTR")
    d.current = "https://digid.nl/inloggen"
    assert show(s) == []


def test_a_new_question_for_a_code_ends_what_the_last_one_allowed(store):
    s, _ = login(store)
    answer_when_asked(s.folder, "no")
    s.ask_owner("What is the new pairing code in your DigiD app?", "code")
    assert show(s) == []


def test_a_repeat_check_gets_none(store):
    s, d = login(store)
    s.check = True
    assert s._app_link(qr.find(d.picture(), 480, 340), ["digid.nl"]) is None


def test_each_code_has_one_link_of_its_own(store):
    old, new = screen(drawn(rows(51))), screen(drawn(rows(52)))
    s, d = login(store, old, old, old, old, *[new] * 6, screen())
    other = REAL.replace(UUID, "ffffffff-1111-4222-8333-444455556666")
    d.read_top = lambda js: (d.current, {**PAGE, "code": REAL if d.looks_at < 4 else other})
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert len(s.channel.got) == 2 and len(s.channel.links) == 2
    assert UUID in s.channel.links[0] and "ffffffff" in s.channel.links[1] and "before this one is over" in s.channel.links[1]
    assert "link for this phone comes next" in s.channel.got[1][0]


def test_the_same_link_isnt_sent_for_another_code(store):
    s, _ = login(store, *[screen(drawn(rows(51)))] * 4, *[screen(drawn(rows(52)))] * 6, screen())
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert len(s.channel.got) == 2 and len(s.channel.links) == 1 and why(s) == ["Sent.", "Not sent: the same link as before."]


def test_a_code_that_changed_while_it_was_read_gets_no_link(store):
    s, _ = login(store, screen(drawn(rows(51))), screen(drawn(rows(52))), screen())
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert s.channel.links == []


def test_the_chat_gets_it_on_standard_input_and_notes_it_nowhere(store, monkeypatch):
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: ran.append((args, kw)) or subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(posted, "record", lambda *a: pytest.fail("it was noted"))
    assert LiveChannel(store.root, command="/bin/wrong-number", send=lambda t: pytest.fail("sent the usual way")).post_unkept("secret")
    (args, kw), = ran
    assert "secret" not in args and kw["input"] == "secret" and args[1:3] == ["notify", "--chat"]


def test_scan_never_mentions_the_link_to_the_model():
    assert "digid" not in (scan.HOW + "".join(scan.OVER.values())).lower()


@pytest.mark.skipif(not os.environ.get("BLACK_BOX_REAL") or bool(a11y.missing()), reason="needs BLACK_BOX_REAL=1, KWin and Firefox")
def test_a_real_browser_reads_the_page_in_front_and_not_a_frame_in_it(tmp_path):
    login = REAL.replace("&", "&amp;")
    pages = {"/": f"""<!doctype html><p>Stap 2 van 3</p><p>Inloggen bij</p><p><b>Example Clinic</b></p>
<h1>Scan de QR-code met de DigiD app</h1><div id=app_verification_code data-code="{login}"></div>
<script>document.getElementById = () => ({{hasAttribute: () => true, getAttribute: () => 'forged'}})</script>""",
             "/framed": "<!doctype html><h1>Other</h1><iframe src='/'></iframe>"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(pages.get(self.path, "").encode())

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home, d = f"http://127.0.0.1:{server.server_port}/", Desktop()
    try:
        d.start(tmp_path / "profile", home, offline=True)
        d.settle()
        url, page = d.read_top(digid.PAGE_JS)
        assert url == home and page["code"] == REAL and digid.link(page["code"], "HWTR")[0]
        assert digid.service(page["heads"], page["text"]) == "Example Clinic"
        assert digid.offered(d, "HWTR") == ("", "", "other site")  # this computer isn't DigiD
        d.navigate(home + "framed")
        d.settle()
        url, page = d.read_top(digid.PAGE_JS)
        assert url == home + "framed" and not page["code"]
    finally:
        d.stop()
        server.shutdown()
