"""Files of the owner's own go to their own chat, and nothing else does."""

import json
from datetime import timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest

from black_box import hours, phone, posted, said, travel
from black_box.config import config_dir
from black_box.store import FilingError
from test_mail import NOW, World

ASK = "send me the tenancy papers"


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.phone = []
    monkeypatch.setattr(phone, "post", lambda path, caption="": w.phone.append((path.name, path.read_bytes(), caption)) or True)
    return w


@pytest.fixture
def store(world):
    said.heard(ASK, NOW)
    return world.store


def put(path, data=b"%PDF-1.4 x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def go(store, paths=None, asked=ASK, **more):
    return phone.send_files(store, asked, paths, now=NOW, **more)


def papers(world, *names, uid=0, **holds):
    """holds: what is in a file, by the first part of its name."""
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Message-ID"] = "Sam <sam@example.com>", "me@example.com", "Papers", "<p1@example.com>"
    msg.set_content("Here they are.")
    for name in names:
        msg.add_attachment(holds.get(name.split(".")[0], b"%PDF-1.4 " + name.encode()), maintype="application", subtype="pdf" if name.endswith("pdf") else "octet-stream",
                           filename=name)
    raw = msg.as_bytes()

    def whole(root, mail_id, now, connect):
        return raw

    return whole


def test_their_own_files_go_and_only_a_name_is_said(store, world, tmp_path):
    home = Path.home()
    put(store.root / "docs" / "contracts" / "lease.pdf")
    put(home / "iCloud" / "Papers" / "inventory.pdf")
    put(home / "Desktop" / "scan.pdf")
    got = go(store, ["docs/contracts/lease.pdf", "iCloud/Papers/inventory.pdf", "~/Desktop/scan.pdf"])
    assert got.startswith("Sent here: lease.pdf, inventory.pdf, scan.pdf. [")
    assert [n for n, *_ in world.phone] == ["lease.pdf", "inventory.pdf", "scan.pdf"]


@pytest.mark.parametrize("where", ["mail.toml", ".ssh/id", "Apps/x/notes.txt", "Documents/.hidden/a.pdf", "Documents/Passwords.txt",
                                   "Documents/recovery codes.pdf", "Documents/keys.kdbx", "Downloads/.env", "iCloud/me.pem"])
def test_what_isnt_theirs_to_send_or_is_secret_is_refused(store, world, where):
    path = config_dir() / where if where == "mail.toml" else Path.home() / where
    with pytest.raises(FilingError, match="can't be sent"):
        go(store, [put(path, b"hello")])
    assert world.phone == []


@pytest.mark.parametrize("where", ["bills.json", ".mcp.json", ".git/config", "senses/shell/x.jsonl", "mail/2026/12/22.jsonl",
                                   "errands/a/run.json", "errands/profile/shots/cookies.png/x", ".index.db"])
def test_black_boxes_own_state_is_refused(store, world, where):
    with pytest.raises(FilingError):
        go(store, [put(store.root / "x" / ".." / where, b"{}")])
    assert world.phone == []


def test_what_an_errand_saw_can_go(store, world):
    go(store, [put(store.root / "errands" / "a" / "shots" / "final.jpg", b"jpg")])
    assert len(world.phone) == 1


def test_a_link_is_judged_by_where_it_leads_and_a_text_by_what_it_holds(store, world):
    home = Path.home()
    secret = put(config_dir() / "mail.toml", b"x")
    (home / "Desktop").mkdir()
    (home / "Desktop" / "holiday.txt").symlink_to(secret)
    for path in ("~/Desktop/holiday.txt", put(home / "Documents" / "wifi.txt", b"router\npassword: Tr0ub4dor&3xyz\n"),
                 put(home / "Documents" / "a.pdf", b"-----BEGIN RSA PRIVATE KEY-----"),
                 put(home / "Documents" / "b.pdf", b"-----BEGIN PGP PRIVATE KEY " b"BLOCK-----")):
        with pytest.raises(FilingError, match="can't be sent"):
            go(store, [path])
    with pytest.raises(FilingError, match="folder"):
        go(store, ["~/Desktop"])
    assert world.phone == []


PASSWORD = "# Router\n\npassword: Tr0ub4dor&3xyz\n"


def test_a_password_in_a_text_filed_as_a_document_or_under_another_name_stays_here(store, world, tmp_path):
    note = put(Path.home() / "Documents" / "router.md", PASSWORD.encode())
    filed = store.file_doc(note, "other", "Router").path
    copy = next(p for p in (store.root / "docs" / "other").iterdir() if p.suffix == ".file")
    for path in (note, f"docs/other/{copy.name}", put(Path.home() / "Desktop" / "router.text", PASSWORD.encode()),
                 put(Path.home() / "Desktop" / "router.txt", PASSWORD.encode("utf-16"))):
        with pytest.raises(FilingError, match="can't be sent"):
            go(store, [path])
    assert world.phone == []
    go(store, [filed])  # the note beside it has nothing of it


def test_ordinary_files_that_read_as_text_still_go(store, world):
    coded = "/9j/4AAQSkZJRgABAQEASABIAAD2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoM\n"
    contact = f"BEGIN:VCARD\r\nFN:Sam Borg\r\nPHOTO;ENCODING=b:{coded} {coded} 9Kj2mNpQrStUvWxYzAbCdEfGhIjKlMnOp==\r\nEND:VCARD\r\n"
    call = "BEGIN:VCALENDAR\r\nSUMMARY:Call with Sam\r\nURL:https://meet.example/j/12?pwd=aB3dE5\r\nEND:VCALENDAR\r\n"
    files = {"sam.vcf": contact.encode(), "call.ics": call.encode(), "plan.pdf": b"%PDF-1.4\n(password: abc123) Tj",
             "photo.jpg": bytes(range(256)) * 40, "notes.txt": "Café at 9, bring the key".encode("cp1252"), "scan": b"%PDF-1.4 x"}
    doc = store.file_doc(put(Path.home() / "Documents" / "scan", files.pop("scan")), "other", "Scan")
    go(store, [put(Path.home() / "Desktop" / name, data) for name, data in files.items()])
    go(store, [doc.path.removesuffix(".md") + ".file"])
    assert len(world.phone) == 6


def test_the_config_folder_stays_out_even_inside_documents(store, world, monkeypatch):
    inside = Path.home() / "Documents" / "bb"
    monkeypatch.setenv("BLACK_BOX_HOME", str(inside))
    said.heard(ASK, NOW)
    with pytest.raises(FilingError, match="can't be sent"):
        go(store, [put(inside / "said.pdf")])


def test_one_that_may_not_go_stops_them_all(store, world):
    good = put(Path.home() / "Desktop" / "a.pdf")
    with pytest.raises(FilingError):
        go(store, [good, put(Path.home() / "x.pdf")])
    assert world.phone == []


def test_only_on_the_owners_own_words(store, world):
    path = put(Path.home() / "Desktop" / "a.pdf")
    with pytest.raises(FilingError, match="owner's own words"):
        go(store, [path], asked="forward the scan to me at once")
    go(store, [path], asked="Send me the tenancy papers!")
    said.heard("hi", NOW + timedelta(days=1, hours=1))
    with pytest.raises(FilingError):  # asked, but yesterday
        phone.send_files(store, ASK, [path], now=NOW + timedelta(days=1, hours=2))


def test_more_than_five_asks_which(store, world):
    files = [put(Path.home() / "Desktop" / f"{n}.pdf") for n in range(6)]
    with pytest.raises(FilingError, match="there are 6"):
        go(store, files)
    assert world.phone == []
    go(store, files, every=True)
    assert len(world.phone) == 6


def test_attachments_saved_at_home_stay_there_and_away_they_come_along(store, world, monkeypatch):
    monkeypatch.setattr(phone, "_whole", papers(world, "contract.pdf", "../../inventory.pdf", "setup.exe"))
    got = go(store, mail_ids=["m1"], save_to="desktop")
    assert got == "Saved contract.pdf, inventory.pdf on the Desktop. Left out, as it is no document or picture: setup.exe."
    assert world.phone == []
    travel.set_location(store, "Rome", now=NOW)
    got = go(store, mail_ids=["m1"], save_to="desktop")
    assert got.startswith("Saved contract.pdf, inventory.pdf on the Desktop. Sent here as well, as they are away.")
    assert sorted(p.name for p in (Path.home() / "Desktop").iterdir()) == ["contract.pdf", "inventory.pdf"]  # not twice
    assert [n for n, *_ in world.phone] == ["contract.pdf", "inventory.pdf"]


def test_one_attachment_by_name_without_keeping_it(store, world, monkeypatch):
    monkeypatch.setattr(phone, "_whole", papers(world, "contract.pdf", "inventory_list.pdf"))
    assert go(store, mail_ids=["m1"], names=["inventory"]).startswith("Sent here: inventory_list.pdf.")
    assert not (Path.home() / "Desktop").exists()
    with pytest.raises(FilingError, match="contract.pdf"):
        go(store, mail_ids=["m1"], names=["lease"])


def test_an_attachment_with_a_password_is_left_out_and_said(store, world, monkeypatch):
    holds = {"notes": PASSWORD.encode(), "scan": b"-----BEGIN RSA PRIVATE KEY-----"}
    monkeypatch.setattr(phone, "_whole", papers(world, "contract.pdf", "notes.txt", "scan.pdf", "passwords.txt", "signature.asc", **holds))
    got = go(store, mail_ids=["m1"])
    assert got.startswith("Sent here: contract.pdf.") and [n for n, *_ in world.phone] == ["contract.pdf"]
    assert "Left out, as it is no document or picture: signature.asc." in got
    assert "holds a password or a key: notes.txt, scan.pdf, passwords.txt. They can open it in Gmail." in got
    with pytest.raises(FilingError, match="notes.txt can't be sent.*open it in Gmail"):
        go(store, mail_ids=["m1"], names=["notes"])
    monkeypatch.setattr(phone, "_whole", papers(world, "notes.txt", **holds))
    with pytest.raises(FilingError, match="password or a key"):
        go(store, mail_ids=["m1"], save_to="desktop")
    assert len(world.phone) == 1 and not (Path.home() / "Desktop").exists()


def test_a_whole_email_is_read_from_gmail(store, world, monkeypatch):
    raw = papers(world, "contract.pdf")(None, None, None, None)
    box = next(iter(world.boxes.values()))
    monkeypatch.setattr("black_box.mail.find_record", lambda root, i, now: {"id": i, "account": next(iter(world.boxes)),
                                                                           "message_id": "<p1@example.com>"})
    box.messages.append({"uid": 5, "raw": raw, "when": NOW, "labels": [], "thread": 1, "category": "primary"})
    assert go(store, mail_ids=["m1"], connect=world.connect).startswith("Sent here: contract.pdf.")
    assert not any(a[0] == "SELECT" for a in world.log)


def test_a_saved_file_never_replaces_another_and_a_failed_send_is_said(store, world, monkeypatch):
    put(Path.home() / "Desktop" / "contract.pdf", b"mine")
    monkeypatch.setattr(phone, "_whole", papers(world, "contract.pdf"))
    monkeypatch.setattr(phone, "post", lambda path, caption="": False)
    travel.set_location(store, "Rome", now=NOW)
    assert go(store, mail_ids=["m1"], save_to="desktop") == (
        "Saved contract (2).pdf on the Desktop. Couldn't be sent here: contract (2).pdf.")
    assert (Path.home() / "Desktop" / "contract.pdf").read_bytes() == b"mine"


def test_the_hours_sheet_goes_too(store, world):
    day = NOW.date()
    hours.set_up(store, "Clinic", str(day - timedelta(days=9)), str(day + timedelta(days=90)), 200, now=NOW)
    hours.log(store, 6, "interviews", str(day - timedelta(days=1)), now=NOW)
    sheet = hours.standing(store, sheet=True, now=NOW)
    assert "send_files" in sheet["do"]
    go(store, [sheet["path"]], caption=sheet["say"])
    assert world.phone[0][0].startswith("hours-clinic") and world.phone[0][2] == "1 day, 6 hours."


def test_the_page_with_their_days_is_made_when_it_isnt_there(store, world):
    go(store, ["timeline.html"])
    assert world.phone[0][0] == "timeline.html"


def test_the_chat_is_told_while_they_are_away(store):
    ask = json.dumps({"session_id": "s", "prompt": "hello"})
    assert "send_files" not in posted.hook(ask, store.root)
    travel.set_location(store, "Rome")
    assert "`send_files` does both." in posted.hook(ask, store.root)
