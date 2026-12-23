"""Receipts out of the mail: filed with their PDF or a copy of the email, each purchase once, no amount that isn't
printed, and nothing ever changed on the mail server."""

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from email.message import EmailMessage

import pytest
from test_mail import NOW, OTHER, OWNER, World

from black_box import jobs, mail, mailreceipts
from black_box.mcp_server import build
from black_box.store import FilingError

PDF = b"%PDF-1.4 not a real one"


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, accounts=(OWNER, OTHER))
    w.says = {}  # a word in the email -> what Claude says of it (one answer or a list)
    w.asked = []
    monkeypatch.setattr(mailreceipts, "pdf_text", lambda data: data.partition(b"\n")[2].decode())
    return w


def email_of(sender, subject, body="", pdf=None, headers=()):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, OWNER, subject
    m["Message-ID"] = f"<{abs(hash((sender, subject, body)))}@example.com>"
    for name, value in headers:
        m[name] = value
    m.set_content(body or "Thank you.")
    if pdf is not None:
        m.add_attachment(PDF + b"\n" + pdf.encode(), maintype="application", subtype="pdf", filename="invoice.pdf")
    return m.as_bytes()


def paid(merchant, total, **more):
    return {"kind": "paid", "merchant": merchant, "total": total, "currency": "EUR", "category": "home", **more}


def ask(world):
    def answer(prompt, model, timeout=0):
        world.asked.append(prompt)
        out = []
        for ref, block in re.findall(r'<email id="(e\d+)">(.*?)</email>', prompt, re.DOTALL):
            said = next((v for word, v in world.says.items() if word in block), {"kind": "none", "why": "news"})
            out += [{"id": ref, **s} for s in (said if isinstance(said, list) else [said])]
        return json.dumps(out)
    return answer


def back(world, **kw):
    return mailreceipts.backfill(world.store, date(2026, 9, 22), connect=world.connect, ask=ask(world), now=NOW, **kw)


def states(rows):
    return [(r["state"], r.get("merchant"), r.get("total")) for r in rows]


def total(world):
    return round(sum(float(r["total"]) for r in world.store.ledger()), 2)


def test_a_receipt_with_a_pdf_is_filed_with_it(world):
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your receipt", "Attached.", pdf="Total EUR 1.234,50"))
    world.says["Shop"] = paid("Shop", 1234.5, attachment="a1", order="A-1001", what="A desk", date="2026-12-19")
    [row] = back(world)
    note = world.store.root / row["file"]
    assert row["file"] == "receipts/2026/12/2026-12-19-shop-1234.50.md"
    assert note.with_name(note.stem + ".pdf").read_bytes().startswith(PDF)
    assert "A desk" in note.read_text() and "Order a-1001" in note.read_text()
    [ledger] = world.store.ledger()
    assert (ledger["merchant"], ledger["total"], ledger["category"]) == ("Shop", "1234.50", "home")


def test_without_a_pdf_a_copy_of_the_email_is_kept_without_links_or_secrets(world):
    body = "Total: €12.50\nSee https://shop.example/order?token=abc123secret\npassword: hunter2hunter2"
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Order confirmed", body))
    world.says["Shop"] = paid("Shop", 12.5)
    [row] = back(world)
    copy = (world.store.root / row["file"]).with_suffix("").parent / "2026-12-20-shop-12.50.txt"
    text = copy.read_text()
    assert "€12.50" in text and "[link to shop.example]" in text
    assert "abc123secret" not in text and "hunter2" not in text


def test_an_amount_that_isnt_printed_is_never_filed(world):
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your order", "2 x 10.00"))
    world.says["Shop"] = paid("Shop", 20)
    assert states(back(world)) == [("check", "Shop", None)]
    assert world.store.ledger() == []


def test_the_order_the_invoice_and_the_payment_email_are_one_purchase(world):
    box = world.boxes[OWNER]
    box.add(email_of("Shop <a@shop.example>", "Order received", "First mail. Total 50.00"), when=NOW - timedelta(days=4))
    box.add(email_of("PayPal <x@paypal.example>", "Payment", "Second mail. 50.00"), when=NOW - timedelta(days=4))
    box.add(email_of("Shop <a@shop.example>", "Invoice", "Third mail.", pdf="Total 50.00"), when=NOW)
    world.says.update({"First": paid("Shop", 50, order="ORD-77"),
                       "Second": paid("Shop Holdings BV", 50, via="PayPal", invoice="PP-999"),
                       "Third": paid("Shop", 50, order="ORD-77", invoice="INV-5", attachment="a1")})
    rows = back(world)
    assert [r["state"] for r in rows] == ["filed", "same", "same"] and total(world) == 50
    note = world.store.root / rows[0]["file"]
    assert note.with_name(note.stem + ".pdf").exists() and f"![[{note.stem}.pdf]]" in note.read_text()  # came later
    assert note.with_name(note.stem + ".txt").exists()


def test_two_orders_in_one_email_are_two_receipts_and_dispatch_news_is_none(world):
    box = world.boxes[OWNER]
    box.add(email_of("Amazon <a@amazon.example>", "Ordered: 3 things", "Total 41.25 and total 162.50"))
    box.add(email_of("Amazon <a@amazon.example>", "Dispatched: 1 thing", "Total 6.63"), category="purchases")
    world.says["Ordered"] = [paid("Amazon", 41.25, order="555-01"), paid("Amazon", 162.50, order="555-02")]
    rows = back(world)
    assert states(rows) == [("filed", "Amazon", 41.25), ("filed", "Amazon", 162.50)]
    assert len({r["key"] for r in rows}) == 2 and "Dispatched" not in world.asked[0]
    assert back(world) == []  # looked at once


def test_the_same_order_with_a_larger_amount_is_for_the_owner_to_look_at(world):
    box = world.boxes[OWNER]
    box.add(email_of("Shop <a@shop.example>", "Order", "One: 20.00"), when=NOW - timedelta(days=1))
    box.add(email_of("Shop <a@shop.example>", "Order", "Two: 25.00"))
    world.says.update({"One": paid("Shop", 20, order="ORD-77"), "Two": paid("Shop", 25, order="ORD-77")})
    assert [r["state"] for r in back(world)] == ["filed", "check"] and total(world) == 20


@pytest.mark.parametrize("rest", [80, 100, 120])
def test_a_deposit_and_the_rest_of_one_booking_are_never_dropped_as_one(world, rest):
    box = world.boxes[OWNER]
    box.add(email_of("Example Inn <a@inn.example>", "Invoice", "One: 100.00"), when=NOW - timedelta(days=30))
    box.add(email_of("Example Inn <a@inn.example>", "Invoice", f"Two: {rest}.00"))
    world.says.update({"One": paid("Example Inn", 100, order="BK-4471", invoice="INV-0001", date="2026-11-20"),
                       "Two": paid("Example Inn", rest, order="BK-4471", invoice="INV-0002", date="2026-12-20")})
    rows = back(world)
    assert [r["state"] for r in rows] == ["filed", "check"] and total(world) == 100
    assert "same order as one filed (Example Inn, 2026-11-20), which says EUR 100.00" in rows[1]["why"]
    mailreceipts.file_anyway(world.store, rows[1]["key"], connect=world.connect, now=NOW)  # "yes, a separate one"
    assert total(world) == 100 + rest
    box.add(email_of("Example Inn <a@inn.example>", "Invoice", "One again: 100.00"))
    assert [r["state"] for r in back(world)] == ["same"]


def test_an_order_for_the_whole_sum_covers_the_invoices_that_follow(world):
    box = world.boxes[OWNER]
    for days, name in ((30, "Order"), (20, "One"), (1, "Two")):
        box.add(email_of("Example Inn <a@inn.example>", "Invoice", f"{name}: 180.00 100.00 80.00"), when=NOW - timedelta(days=days))
    world.says.update({"Order": paid("Example Inn", 180, order="BK-4471"),
                       "One": paid("Example Inn", 100, order="BK-4471", invoice="INV-0001"),
                       "Two": paid("Example Inn", 80, order="BK-4471", invoice="INV-0002")})
    assert [r["state"] for r in back(world)] == ["filed", "same", "same"] and total(world) == 180


def test_an_invoice_and_its_receipt_of_the_same_day_are_one(world):
    box = world.boxes[OWNER]
    box.add(email_of("Shop <a@shop.example>", "Invoice", "One: 50.00"))
    box.add(email_of("Shop <a@shop.example>", "Receipt", "Two: 50.00"))
    world.says.update({"One": paid("Shop", 50, order="ORD-77", invoice="INV-5"),
                       "Two": paid("Shop", 50, order="ORD-77", invoice="REC-90")})
    assert [r["state"] for r in back(world)] == ["filed", "same"] and total(world) == 50


def test_two_purchases_with_numbers_of_their_own_both_count(world):
    box = world.boxes[OWNER]
    box.add(email_of("Bolt <a@bolt.example>", "Your trip", "One: 7.50"))
    box.add(email_of("Bolt <a@bolt.example>", "Your trip", "Two: 7.50"))
    world.says.update({"One": paid("Bolt", 7.5, order="TRIP-1"), "Two": paid("Bolt", 7.5, order="TRIP-2")})
    assert [r["state"] for r in back(world)] == ["filed", "filed"] and total(world) == 15


def test_a_refund_is_a_minus_and_not_the_purchase_again(world):
    box = world.boxes[OWNER]
    box.add(email_of("Shop <a@shop.example>", "Order", "One: 34,45"), when=NOW - timedelta(days=2))
    box.add(email_of("Shop <a@shop.example>", "Refund", "Two: 34,45"))
    world.says.update({"One": paid("Shop", 34.45, order="ORD-77"),
                       "Two": {**paid("Shop", 34.45, order="ORD-77"), "kind": "refund"}})
    assert states(back(world)) == [("filed", "Shop", 34.45), ("filed", "Shop", -34.45)] and total(world) == 0


def test_a_purchase_filed_from_a_photo_isnt_filed_again_from_the_mail(world, tmp_path):
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x")
    world.store.file_receipt(str(photo), "Zara Valletta", "2026-12-18", 27.4)
    world.boxes[OWNER].add(email_of("ZARA <a@zara.example>", "Your receipt", "Total 27.40"))
    world.says["ZARA"] = paid("Zara", 27.4, date="2026-12-18")
    assert [r["state"] for r in back(world)] == ["same"] and len(world.store.ledger()) == 1


def test_a_photo_of_a_purchase_filed_from_the_mail_isnt_filed_twice(world, tmp_path):
    world.boxes[OWNER].add(email_of("ZARA <a@zara.example>", "Your receipt", "Total 27.40"))
    world.says["ZARA"] = paid("Zara", 27.4)
    back(world)
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x")
    server = build(world.store.root)
    args = {"image": str(photo), "merchant": "Zara Valletta", "date": "2026-12-20", "total": 27.4}
    said = str(asyncio.run(server.call_tool("file_receipt", args)))
    assert "looks like the Zara receipt of Sun 20 Dec" in said and "from an email by ZARA" in said
    assert len(world.store.ledger()) == 1
    asyncio.run(server.call_tool("file_receipt", {**args, "again": True}))
    assert len(world.store.ledger()) == 2


def photo_of(world, tmp_path, merchant, day="2026-12-20", total=27.4, **more):
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x")
    args = {"image": str(photo), "merchant": merchant, "date": day, "total": total, **more}
    return str(asyncio.run(build(world.store.root).call_tool("file_receipt", args)))


def test_a_second_copy_of_a_paper_receipt_is_asked_about(world, tmp_path):
    assert "Filed" in photo_of(world, tmp_path, "Zara Valletta")
    said = photo_of(world, tmp_path, "ZARA")
    assert "looks like the Zara Valletta receipt" in said and "from a photo" in said and "another name" not in said
    assert len(world.store.ledger()) == 1
    assert "Filed" in photo_of(world, tmp_path, "ZARA", again=True) and len(world.store.ledger()) == 2


def test_the_same_day_and_amount_under_another_name_is_asked_about(world, tmp_path):
    photo_of(world, tmp_path, "Pelican")
    assert "under another name" in photo_of(world, tmp_path, "Marlo Homes")
    assert len(world.store.ledger()) == 1


@pytest.mark.parametrize("more", [{"day": "2026-12-21"}, {"total": 27.5}, {"total": -27.4}, {"currency": "GBP"}])
def test_another_day_amount_or_currency_and_a_refund_are_just_filed(world, tmp_path, more):
    photo_of(world, tmp_path, "Zara")
    assert "Not filed" not in photo_of(world, tmp_path, "Zara", **more)
    assert len(world.store.ledger()) == 2


def test_a_photo_whose_first_filing_was_deleted_is_filed(world, tmp_path):
    photo_of(world, tmp_path, "Zara")
    world.store.forget("receipts/2026/12/2026-12-20-zara-27.40.md")
    assert "Not filed" not in photo_of(world, tmp_path, "Zara")


def test_an_email_with_the_day_and_amount_of_a_photo_under_another_name_is_a_check(world, tmp_path):
    photo_of(world, tmp_path, "Pelican")
    world.boxes[OWNER].add(email_of("Marlo Homes <a@marlo.example>", "Your receipt", "Total 27.40"))
    world.says["Marlo"] = paid("Marlo Homes", 27.4)
    [row] = back(world)
    assert row["state"] == "check" and "your Pelican receipt" in row["why"] and len(world.store.ledger()) == 1


def test_an_email_with_no_amount_goes_with_the_receipt_that_came_with_it(world):
    box = world.boxes[OWNER]
    box.add(email_of("Streamer <a@s.example>", "Your subscription is confirmed", "One"))
    box.add(email_of("Streamer <a@s.example>", "Your receipt", "Two: 23.95"))
    box.add(email_of("Pizza <a@p.example>", "Your order", "Three"))
    world.says.update({"One": paid("Streamer", None), "Two": paid("Streamer", 23.95), "Three": paid("Pizza", None)})
    assert sorted((r["merchant"], r["state"]) for r in back(world)) == [
        ("Pizza", "check"), ("Streamer", "filed"), ("Streamer", "same")]


def test_scams_and_forged_senders_are_not_filed(world):
    box = world.boxes[OWNER]
    box.add(email_of("Geek <a@g.example>", "Invoice", "One: 399.00, call us"))
    box.add(email_of("Shop <a@shop.example>", "Receipt", "Two: 5.00",
                     headers=[("Authentication-Results", "mx.google.com; dmarc=fail header.from=shop.example")]))
    world.says.update({"One": {"kind": "scam", "why": "a number to ring"}, "Two": paid("Shop", 5)})
    assert [r["state"] for r in back(world)] == ["no", "no"] and world.store.ledger() == []


def test_going_back_covers_archived_mail_every_account_and_only_from_that_day(world):
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Receipt", "Old: 1.00"), when=datetime(2026, 9, 1))
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Receipt", "Archived: 2.00"), folder="archive",
                           when=datetime(2026, 10, 1))
    world.boxes[OTHER].add(email_of("Shop <a@shop.example>", "Receipt", "Elsewhere: 3.00"), when=datetime(2026, 11, 1))
    world.boxes[OTHER].add(email_of(f"Me <{OTHER}>", "Receipt", "Sent: 4.00"), folder="sent", labels=("\\Sent",))
    world.says.update({"Old": paid("Shop", 1), "Archived": paid("Shop", 2), "Elsewhere": paid("Shop", 3),
                       "Sent": paid("Shop", 4)})
    assert [r["total"] for r in back(world)] == [2, 3]
    assert world.sent == []
    assert {c for c, _ in world.log} <= {"LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}


def test_a_dry_run_keeps_nothing(world):
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Receipt", "Total 2.00"))
    world.says["Shop"] = paid("Shop", 2)
    assert states(back(world, dry_run=True)) == [("filed", "Shop", 2)]
    assert world.store.ledger() == [] and not (world.store.root / mailreceipts.FILE).exists()


def live(world, now=NOW):
    world.poll(now=now)
    return mailreceipts.check(world.store, now, world.connect, ask(world))


def test_new_mail_is_looked_at_once_and_the_evening_digest_says_so_once(world):
    world.poll()
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your receipt", "One 12.50"), category="updates")
    world.boxes[OWNER].add(email_of("Pizza <a@p.example>", "Your order", "Two"), category="updates")
    world.boxes[OWNER].add(email_of("Jane <j@x.example>", "Lunch?", "At 1"))
    world.says.update({"One": paid("Shop", 12.5), "Two": paid("Pizza", None)})
    assert len(live(world)) == 2
    asked = len(world.asked)
    assert "Lunch" not in world.asked[0]
    assert live(world, NOW + timedelta(minutes=5)) == [] and len(world.asked) == asked
    lines, ids = mailreceipts.digest_lines(world.store, NOW)
    assert lines.splitlines() == ["- 🧾 Filed 1 receipt, EUR 12.50 (Shop)",
                                  "- 🧾 How much was Pizza on 20 Dec? The email doesn't say it clearly, "
                                  "so it isn't filed."]
    mail.mark_reported(ids, NOW)
    assert mailreceipts.digest_lines(world.store, NOW) == ("", [])


def test_a_receipt_from_while_the_inbox_couldnt_be_read_is_filed(world):
    world.poll()
    back = NOW + timedelta(days=12)
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your receipt", "One 12.50"), when=NOW + timedelta(days=1))
    world.says["One"] = paid("Shop", 12.5)
    assert states(live(world, back)) == [("filed", "Shop", 12.5)]
    assert live(world, back + timedelta(minutes=5)) == [] and "EUR 12.50" in mailreceipts.digest_lines(world.store, back)[0]


def test_the_tick_files_them_and_the_digest_goes_out_with_them(world, monkeypatch):
    from black_box import diarist

    monkeypatch.setattr(diarist, "ask_claude", ask(world))
    evening = datetime(2026, 12, 20, 19, 20)
    jobs.tick(world.store.root, evening, world.send, world.connect)
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your receipt", "One 12.50"), when=evening)
    world.says["One"] = paid("Shop", 12.5)
    jobs.tick(world.store.root, evening + timedelta(minutes=5), world.send, world.connect)
    assert total(world) == 12.5
    jobs.tick(world.store.root, evening + timedelta(minutes=10), world.send, world.connect)
    assert any("Filed 1 receipt, EUR 12.50 (Shop)" in t for t in world.sent)


def test_what_claude_couldnt_answer_for_is_tried_again_later(world):
    world.poll()
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your receipt", "One 12.50"))
    world.poll()
    assert mailreceipts.check(world.store, NOW, world.connect, lambda *a: "") == []
    world.says["One"] = paid("Shop", 12.5)
    assert mailreceipts.check(world.store, NOW + timedelta(minutes=5), world.connect, ask(world)) == []  # not yet
    assert len(mailreceipts.check(world.store, NOW + timedelta(minutes=11), world.connect, ask(world))) == 1


def test_it_can_be_turned_off(world):
    from black_box.config import config_dir

    (config_dir() / "config.toml").write_text("mail_receipts = false\n")
    world.poll()
    world.boxes[OWNER].add(email_of("Shop <a@shop.example>", "Your receipt", "One 12.50"))
    assert live(world) == [] and world.asked == []


def test_the_owner_can_have_one_filed_anyway(world):
    world.boxes[OWNER].add(email_of("Pizza <a@p.example>", "Your order", "Yum"))
    world.says["Pizza"] = paid("Pizza", None)
    [row] = back(world)
    with pytest.raises(FilingError, match="how much"):
        mailreceipts.file_anyway(world.store, row["key"], connect=world.connect)
    mailreceipts.file_anyway(world.store, row["key"], 18.5, connect=world.connect)
    assert total(world) == 18.5
    assert [r["state"] for r in mailreceipts.recent(world.store, 30, now=NOW)] == ["filed"]
    with pytest.raises(FilingError, match="filed already"):
        mailreceipts.file_anyway(world.store, row["key"], 18.5, connect=world.connect)


@pytest.mark.parametrize("amount,text,there", [
    (1234.5, "€1,234.50", True), (1234.5, "1.234,50 EUR", True), (1234.5, "1 234,5", True), (12, "EUR 12", True),
    (12, "112.00", False), (12.5, "12.505", False), (21.99, "21.990000000000002 EUR", False), (5, "15,00", False)])
def test_an_amount_is_found_however_it_is_written(amount, text, there):
    assert mailreceipts.printed(amount, text) is there


@pytest.mark.parametrize("a,b,alike", [("Zara Valletta", "ZARA", True), ("Bolt", "Bolt Food", True),
                                       ("Corner Shop", "Coffee Shop", False), ("Lidl", "Aldi", False), ("", "", False)])
def test_shops_are_known_by_name(a, b, alike):
    assert mailreceipts._alike(a, b) is alike
