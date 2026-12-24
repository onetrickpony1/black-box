"""A QR code on a page, shown to the owner to scan with an app of theirs. The codes here have the shape of one (the corners, the
dotted lines) and say nothing: qrencode isn't needed, and no reader is either."""

import json
import os
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from black_box.errand_runner import QUESTION, STATE, a11y, codes, qr, read_json, runner, scan
from black_box.errand_runner.channel import FileChannel, LiveChannel
from black_box.errand_runner.desktop import Desktop
from black_box.errand_runner.session import Session
from black_box.store import Store
from test_errand_runner import FakeDesktop, answer_when_asked, errand, everything

ASK = "Scan this with your Example Bistro app to sign in?"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    s.init()
    return s


def rows(seed=1, n=33):
    """What looks like a QR code of n small squares on a side."""
    chance = random.Random(seed)
    grid = [[chance.random() < 0.5 for _ in range(n)] for _ in range(n)]
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                if 0 <= top + r < n and 0 <= left + c < n:
                    grid[top + r][left + c] = 0 <= r < 7 and 0 <= c < 7 and qr._corner(r, c)
    for i in range(8, n - 8):
        grid[6][i] = grid[i][6] = i % 2 == 0
    return tuple("".join("1" if dark else "0" for dark in row) for row in grid)


def drawn(code, each=4, quiet=4, ink="black", paper="white"):
    n = len(code) + 2 * quiet
    small = Image.new("RGB", (n, n), paper)
    for r, row in enumerate(code):
        for c, dark in enumerate(row):
            if dark == "1":
                small.putpixel((c + quiet, r + quiet), {"black": (0, 0, 0), "white": (255, 255, 255)}[ink])
    return small.resize((n * each, n * each), Image.Resampling.NEAREST)


def screen(picture=None, at=(400, 260), paper="white"):
    page = Image.new("RGB", (1024, 768), paper)
    draw = ImageDraw.Draw(page)
    for y in range(20, 240, 24):
        draw.text((40, y), "Open the app and scan the code on this page to sign in at Example Bistro", fill="grey")
    if picture:
        page.paste(picture, at)
    return page


class Screen(FakeDesktop):
    """A page with a code. pages: what the screen shows at each look, the last one from then on."""

    def __init__(self, *pages, **kw):
        super().__init__(**kw)
        self.pages, self.looks_at = list(pages), 0
        self.current = "https://bistro.example/sign-in"

    def picture(self):
        self.looks_at += 1
        return self.pages[min(self.looks_at, len(self.pages)) - 1]

    def screenshot(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.pages[min(max(self.looks_at, 1), len(self.pages)) - 1].save(path, "JPEG", quality=70)
        return path

    def url(self):
        return self.current


class Kept(FileChannel):
    """A chat that keeps the pictures it is sent, as they were when they were sent."""

    def __init__(self, folder, fails=0):
        super().__init__(folder, hands_off=True)
        self.got, self.fails = [], fails

    def ask(self, folder, n, text, choices, image, expires, link=""):
        self.got.append((text, Image.open(BytesIO(image.read_bytes()))))
        return super().ask(folder, n, text, choices, image, expires, link)

    def post_image(self, path, caption):
        if self.fails:
            self.fails -= 1
            return False
        self.got.append((caption, Image.open(BytesIO(path.read_bytes()))))
        return super().post_image(path, caption)


def scanning(store, *pages, **kw):
    folder = errand(store)
    d = Screen(*pages)
    return Session(folder, d, Kept(folder, **kw), sleep=lambda s: time.sleep(0.001)), d


def read(picture):
    """The rows of a picture of a code by itself."""
    return qr.find(picture, picture.width // 2, picture.height // 2)


# finding it and drawing it again

@pytest.mark.parametrize("n, each", [(21, 5), (33, 4), (41, 4), (57, 3), (65, 3), (89, 2)])
def test_a_code_is_read_off_the_screen_square_by_square(n, each):
    code = rows(n, n)
    found = qr.find(screen(drawn(code, each)), 400 + (n + 8) * each // 2, 260 + (n + 8) * each // 2)
    assert found.rows == code and found.size == n
    assert found.box == (400 + 4 * each, 260 + 4 * each, 400 + (n + 4) * each, 260 + (n + 4) * each)


@pytest.mark.parametrize("change", [
    lambda c: drawn(c, 4).resize((187, 187), Image.Resampling.BILINEAR),  # the page scales it
    lambda c: drawn(c, 5, quiet=1),
    lambda c: drawn(c, 5, ink="white", paper="black")])
def test_a_code_that_is_scaled_tight_or_light_on_dark_is_read_too(change):
    code = rows(3)
    picture = change(code)
    assert qr.find(screen(picture), 400 + picture.width // 2, 260 + picture.height // 2).rows == code


def on_a_page(code, side, paper, margin, at=0.0, logo=0):
    """The code `side` pixels wide in a white block with round corners, that far from the edge, on a page with words and
    pictures right beside it. at: part of a pixel that it is off by."""
    whole = int(side + 2 * margin) + 3
    large = Image.new("RGB", (whole * 4, whole * 4), paper)
    end = round((at + side + 2 * margin) * 4)
    ImageDraw.Draw(large).rounded_rectangle((round(at * 4), round(at * 4), end, end), radius=4 * min(margin, 8), fill="white")
    large.paste(drawn(code, 8, quiet=0).resize((round(side * 4),) * 2, Image.Resampling.NEAREST), (round((margin + at) * 4),) * 2)
    page = Image.new("RGB", (1024, 768), paper)
    page.paste(large.resize((whole, whole), Image.Resampling.BOX), (400, 300))
    draw = ImageDraw.Draw(page)
    for y in range(280, 300 + whole, 13):
        draw.text((403 + whole, y), "Scan the code with your app", fill="#888")
        draw.text((250, y), "Wait here for the app", fill="#888")
    for x in range(400, 400 + whole, 40):
        draw.rectangle((x, 286, x + 25, 297), fill="#3a6ea5")
        draw.rectangle((x, 303 + whole, x + 25, 314 + whole), fill="#3a6ea5")
    if logo:
        middle = 400 + whole // 2, 300 + whole // 2
        draw.rectangle((middle[0] - logo // 2, middle[1] - logo // 2, middle[0] + logo // 2, middle[1] + logo // 2), fill="#3a6ea5")
    return page, (400 + whole // 2, 300 + whole // 2)


@pytest.mark.parametrize("paper", ["#282828", "black", "white", "#1c2b3a", "#777777"])
@pytest.mark.parametrize("margin", [0, 2, 4, 6, 8, 16])
def test_a_code_is_found_on_a_page_of_any_colour_that_comes_close_to_it(paper, margin):
    code = rows(60, 41)
    for side, at in ((150, 0), (163.4, 0.3), (196, 0), (221.7, 0.6), (300, 0.5)):
        page, middle = on_a_page(code, side, paper, margin, at)
        assert qr.find(page, *middle).rows == code, (side, at)
        assert qr.anywhere(page).rows == code and qr.anywhere(page, rows(61, 41)) is None


def test_a_logo_in_the_middle_doesnt_hide_the_code():
    code = rows(60, 41)
    found = qr.find(*(lambda page, middle: (page, *middle))(*on_a_page(code, 196, "#282828", 4, logo=44)))
    wrong = {(r, c) for r in range(41) for c in range(41) if found.rows[r][c] != code[r][c]}
    assert wrong and all(14 < r < 27 and 14 < c < 27 for r, c in wrong)


def test_a_screenshot_of_a_dark_page_shows_its_code_too(tmp_path):
    page, _ = on_a_page(rows(60, 41), 196, "#282828", 4)
    page.save(tmp_path / "a.jpg", quality=70)
    assert scan.shows(tmp_path / "a.jpg")


def test_a_photo_on_the_page_neither_hides_a_code_nor_keeps_the_look_busy():
    page, _ = on_a_page(rows(60, 41), 196, "#282828", 4)
    page.paste(Image.effect_noise((240, 760), 200).convert("RGB"), (0, 0))
    began = time.process_time()
    assert qr.shows(page) and not qr.shows(Image.effect_noise((1024, 768), 200))
    assert time.process_time() - began < 2


def test_the_picture_for_the_owner_is_the_code_alone_large_with_its_white_edge():
    code = rows(4)
    page = screen(drawn(code))
    page.paste(drawn(rows(5)), (100, 500))  # another one on the page, for the app itself
    picture = qr.find(page, 480, 340).picture()
    each = picture.width // (33 + 8)
    assert picture.width == picture.height == each * (33 + 8) and picture.width >= qr.SIDE
    assert set(picture.get_flattened_data() if hasattr(picture, "get_flattened_data") else picture.getdata()) == {0, 255}
    edge = 4 * each
    for side in ((0, 0, picture.width, edge), (0, 0, edge, picture.height), (picture.width - edge, 0, picture.width, picture.height),
                 (0, picture.height - edge, picture.width, picture.height)):
        assert picture.crop(side).getextrema() == (255, 255)
    assert picture.getpixel((edge, edge)) == 0 and read(picture).rows == code


@pytest.mark.parametrize("page, at", [
    (screen(), (480, 340)), (screen(), (100, 50)), (screen(drawn(rows(6))), (20, 700)), (screen(drawn(rows(6))), (5000, 1)),
    (screen(drawn(rows(6)), at=(400, 690)), (480, 730)),  # its bottom is below the screen
    (screen(Image.effect_noise((160, 160), 200)), (480, 340)), (screen(Image.new("RGB", (160, 160), "black")), (480, 340))])
def test_what_is_no_whole_code_isnt_taken_for_one(page, at):
    assert qr.find(page, *at) is None


# showing it

def test_the_owner_gets_the_code_large_with_the_site_and_may_say_done(store):
    s, d = scanning(store, screen(drawn(rows(7))))
    answer_when_asked(s.folder, "done")
    reply = s.ask_owner(ASK, "scan", x=480, y=340)
    (text, picture), = s.channel.got
    assert read(picture).rows == rows(7) and picture.format == "PNG"
    assert "bistro.example" in text and "from another screen" in text and "press and hold" in text and "yes / no" not in text
    assert "'done'" in reply.text or "done" in reply.text
    assert "Don't load it again" in reply.text and "to a final step" in reply.text
    assert s.approvals.live(s.clock()) is None and d.done == []  # nothing was pressed, opened or allowed


def test_the_errand_goes_on_by_itself_when_the_page_does(store):
    s, _ = scanning(store, *[screen(drawn(rows(8)))] * 4, screen())
    reply = s.ask_owner(ASK, "scan", x=480, y=340)
    assert "gone from the page" in reply.text and "to a final step" in reply.text and reply.shot.exists()
    assert len(s.channel.got) == 1 and not s.lapsed


def test_another_site_ends_the_wait_whatever_it_shows(store):
    s, d = scanning(store, screen(drawn(rows(8))), screen(drawn(rows(9))))
    threading.Timer(0.05, lambda: setattr(d, "current", "https://other.example/")).start()
    d.pages = d.pages[:1]
    assert "gone from the page" in s.ask_owner(ASK, "scan", x=480, y=340).text


def test_a_page_that_blinks_or_moves_the_code_is_no_reason_to_stop_or_to_send_it_again(store):
    same = drawn(rows(10))
    s, _ = scanning(store, screen(same), screen(), screen(), screen(same, at=(300, 200)), screen(same, at=(300, 200)), screen(), screen(),
                    screen(same, at=(300, 200)))
    answer_when_asked(s.folder, "done", after=0.3)
    assert "The owner answered: done" in s.ask_owner(ASK, "scan", x=480, y=340).text
    assert len(s.channel.got) == 1


def test_a_new_code_is_sent_once_and_only_when_it_really_changed(store):
    old, new = screen(drawn(rows(11))), screen(drawn(rows(12)))
    s, _ = scanning(store, *[old] * 5, new, new, new, new, screen())
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert [read(p).rows for _, p in s.channel.got] == [rows(11), rows(12)]
    assert "the one before is over" in s.channel.got[1][0] and "bistro.example" in s.channel.got[1][0]


def test_a_new_code_that_couldnt_be_sent_is_tried_again(store):
    s, _ = scanning(store, screen(drawn(rows(11))), *[screen(drawn(rows(12)))] * 12, screen(), fails=1)
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert [read(p).rows for _, p in s.channel.got] == [rows(11), rows(12)]


def test_the_owner_isnt_flooded_with_codes(store):
    pages = [screen(drawn(rows(seed))) for seed in range(20, 32) for _ in range(3)]
    s, d = scanning(store, *pages)
    reply = s.ask_owner(ASK, "scan", x=480, y=340)
    assert len(s.channel.got) == 1 + scan.NEW and "ready to scan" in reply.text
    for _ in range(3):
        d.looks_at = 0
        reply = s.ask_owner(ASK, "scan", x=480, y=340)
    assert len(s.channel.got) <= scan.MOST and scan.ENOUGH in reply.text


def test_a_code_that_cant_be_read_goes_as_the_whole_screen_the_second_time(store):
    s, _ = scanning(store, screen())
    assert "no whole QR code" in s.ask_owner(ASK, "scan", x=480, y=340).text and not s.channel.got
    answer_when_asked(s.folder, "done")
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert s.channel.got[0][1].size == (1024, 768)


def test_a_code_needs_a_place_and_is_never_a_captcha(store):
    s, d = scanning(store, screen(drawn(rows(13))))
    assert "give x and y" in s.ask_owner(ASK, "scan").text
    assert "human check" in s.ask_owner("Scan the captcha?", "scan", x=480, y=340).text
    d.probes[(480, 340)] = {"kind": "iframe", "src": "https://challenges.cloudflare.com/x"}
    assert "human check" in s.ask_owner(ASK, "scan", x=480, y=340).text
    assert not s.channel.got


def test_a_no_leads_to_another_way_in(store):
    s, _ = scanning(store, screen(drawn(rows(14))))
    answer_when_asked(s.folder, "no, it doesn't work")
    assert "another way in" in s.ask_owner(ASK, "scan", x=480, y=340).text


def test_nobody_answering_is_no_answer(store):
    folder = errand(store, answer_wait=0.2)
    s = Session(folder, Screen(screen(drawn(rows(14)))), Kept(folder), sleep=lambda s: time.sleep(0.01))
    assert "No answer came in time" in s.ask_owner(ASK, "scan", x=480, y=340).text and s.lapsed


def test_a_repeat_check_shows_nobody_a_code(store):
    folder = errand(store, check={"id": "c1"})
    s = Session(folder, Screen(screen(drawn(rows(15)))), Kept(folder))
    assert s.check and "Nobody is there" in s.ask_owner(ASK, "scan", x=480, y=340).text
    assert not s.channel.got and not (folder / QUESTION).exists()


# keeping none of it

def test_no_picture_of_the_code_is_left(store):
    code = screen(drawn(rows(16)))
    s, d = scanning(store, code)
    s.screenshot()
    answer_when_asked(s.folder, "done")
    s.ask_owner(ASK, "scan", x=480, y=340)
    assert not (s.folder / scan.FILE).exists()
    s.screenshot()
    assert len(list((s.folder / "shots").iterdir())) == 1  # the one the model is looking at now
    d.pages = [screen()]
    s.screenshot()
    s.finish("done", "Signed in.")
    left = list((s.folder / "shots").iterdir())
    assert left and not any(scan.shows(p) for p in left) and read_json(s.folder / STATE)["scan"] is True


def test_what_a_session_that_was_cut_off_leaves_goes_too(store):
    folder = errand(store)
    (folder / "shots").mkdir()
    screen(drawn(rows(17))).save(folder / "shots" / "003.jpg", quality=70)
    screen().save(folder / "shots" / "002.jpg", quality=70)
    (folder / scan.FILE).write_bytes(b"x")
    picture = {"type": "image", "source": {"type": "base64", "data": "AAAA"}}
    line = {"type": "user", "message": {"content": [{"type": "tool_result", "content": [{"type": "text", "text": "Here"}, picture]}]}}
    (folder / "claude.jsonl").write_text(json.dumps(line) + "\n")
    codes.forget(folder)
    assert "AAAA" in (folder / "claude.jsonl").read_text()  # an errand that showed no code is left as it is
    (folder / STATE).write_text(json.dumps({"scan": True}))
    codes.forget(folder)
    assert [p.name for p in (folder / "shots").iterdir()] == ["002.jpg"] and not (folder / scan.FILE).exists()
    assert "AAAA" not in (folder / "claude.jsonl").read_text() and "Here" in (folder / "claude.jsonl").read_text()


def test_the_last_picture_isnt_sent_when_it_shows_the_code(store):
    folder = errand(store)
    d = Screen(screen(drawn(rows(18))))

    def claude(folder, text, should_stop, limit):
        s = Session(folder, d, Kept(folder), sleep=lambda s: time.sleep(0.01))
        answer_when_asked(folder, "no")
        s.ask_owner(ASK, "scan", x=480, y=340)
        s.finish("needs_owner", "The sign-in wasn't finished.")

    assert runner.run(folder, desktop=d, claude=claude)["outcome"] == "needs_owner"
    assert not list(folder.rglob("*.jpg")) and not list(folder.rglob("*.png")) and "final.jpg" not in everything(folder)


def test_in_the_chat_it_is_no_yes_or_no_question(store, monkeypatch):
    folder, said = errand(store), []
    (folder / QUESTION).write_text(json.dumps({"n": 1, "kind": "scan"}))
    channel = LiveChannel(store.root, command="/nonexistent", send=lambda t: said.append(t) or True)
    from datetime import datetime, timedelta
    channel.ask(folder, 1, ASK, [], None, datetime.now() + timedelta(minutes=15))
    assert ASK in said[0] and "yes / no" not in said[0]


# in a real browser

@pytest.mark.skipif(not os.environ.get("BLACK_BOX_REAL") or bool(a11y.missing()), reason="needs BLACK_BOX_REAL=1, KWin and Firefox")
@pytest.mark.parametrize("paper, block", [
    ("background:white", "border:1px solid #888;padding:10px"),
    ("background:#282828;color:#eee", "background:white;border-radius:6px;padding:2px"),
    ("background:#282828;color:#eee", "")])
def test_a_real_page_that_changes_its_code_and_then_goes_on(store, tmp_path, paper, block):
    import base64

    def inline(code, side):
        raw = BytesIO()
        edge = 0 if "282828" in paper else 4
        drawn(code, side // (len(code) + 2 * edge), edge).save(raw, "PNG")
        return "data:image/png;base64," + base64.b64encode(raw.getvalue()).decode()

    first, second = rows(41, 41), rows(42, 41)
    page = f"""<!doctype html><title>Example Bistro</title><body style="font:18px sans-serif;PAPER"><h1>Scan the code</h1>
<p>Open the app and scan this.</p><div style="BLOCK;display:inline-block;line-height:0"><img id=c width=196 height=196
src="{inline(first, 196)}"></div><p>Waiting for your app</p><script>
setTimeout(() => {{ document.getElementById('c').src = "{inline(second, 196)}" }}, 9000);
setTimeout(() => {{ document.body.innerHTML = '<h1>Signed in</h1>' }}, 20000)</script>""".replace("PAPER", paper).replace("BLOCK", block or "margin:0")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(page.encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    d = Desktop()
    try:
        d.start(tmp_path / "profile", f"http://127.0.0.1:{server.server_port}/", offline=True)
        folder = errand(store)
        d.settle()
        there = qr.anywhere(d.picture())
        s = Session(folder, d, Kept(folder))
        reply = s.ask_owner(ASK, "scan", x=there.middle[0], y=there.middle[1])
        assert [read(p).rows for _, p in s.channel.got] == [first, second]
        assert "gone from the page" in reply.text and "Signed in" in s.read_page().text
        assert not any(scan.shows(p) for p in (folder / "shots").iterdir()) and not (folder / scan.FILE).exists()
    finally:
        d.stop()
        server.shutdown()
