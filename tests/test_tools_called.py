"""Every tool, called the way the chat calls it. The MCP library checks what a tool returns against its declared type,
after the tool has done its work: turning a job off once worked and reported an error, which no test of the function saw.

A new tool needs a line in CALLS, with data that fills what it returns: yes or no values, lists and empty ones."""

import asyncio
import json
from datetime import date, datetime, timedelta

import pytest

from black_box import mail
from black_box.errand_runner import chat
from black_box.mcp_server import build
from black_box.store import Store

TODAY = date.today()
SOON = TODAY + timedelta(days=3)
WHEN = f"{SOON}T10:00"
MIXED = {"name": "Umi", "running": True, "choices": ["19:00"], "question": None, "n": 1}

# in this order; {photo}, {reminder}... are filled in as they come to be known
CALLS = [
    ("keep", {"paths": ["{photo}"], "text": "hello"}), ("file_note", {"kind": "people", "title": "Luke", "body": "New job"}),
    ("file_note", {"kind": "lists", "title": "shopping", "body": "- milk"}), ("list_items", {"name": "shopping", "done": ["milk"]}),
    ("list_items", {}), ("file_receipt", {"image": "{photo}", "merchant": "Lidl", "date": str(TODAY), "total": 4.5, "vat": 0.2,
                                          "warranty_until": str(SOON)}),
    ("file_receipt", {"merchant": "Barber", "date": str(TODAY), "total": 12.5, "category": "care"}),
    ("file_doc", {"path": "{photo}", "kind": "bills", "title": "Water", "due": str(SOON)}),
    ("remember", {"fact": "The key is in the blue box", "about": "things/key"}), ("search", {"query": "Luke"}),
    ("find_file", {"name": "thesis"}), ("send_files", {"asked": "send me the page", "paths": ["timeline.html"]}), ("write_journal", {"date": str(TODAY - timedelta(days=1))}), ("day", {"date": str(TODAY)}),
    ("spend", {}), ("mail_receipts", {"everything": True}), ("file_mail_receipt", {"key": "none"}), ("due_soon", {}),
    ("calendar_events", {"start": str(TODAY)}), ("refile", {"path": "things/key.md", "kind": "notes"}),
    ("recategorise", {"path": "{receipt}", "category": "fun"}), ("add_rule", {"rule": "Bolt is work"}), ("drop_rule", {"words": "Bolt"}),
    ("pass_on", {"wish": "A shorter brief"}), ("correct_profile", {"correction": "I'm vegetarian"}), ("recent_mail", {}),
    ("search_gmail", {"query": "water"}), ("read_email", {"mail_id": "m1"}), ("draft_reply", {"mail_id": "m1"}),
    ("send_email", {"mail_id": "m1", "text": "Tuesday works"}),
    ("suggestions", {}), ("answer_suggestion", {"id": "", "yes": True}), ("add_mail_rule", {"rule": "The gym never matters"}),
    ("skip_event", {"title": "Resit", "day": str(SOON)}), ("plan", {"title": "Nina", "start": WHEN}),
    ("set_hours", {"name": "Clinic", "start": str(TODAY - timedelta(days=9)), "end": str(TODAY + timedelta(days=90)), "total": 200, "share": "20-80"}),
    ("log_hours", {"hours": 6, "what": "interviews", "assignment": 2}), ("log_hours", {"hours": 0, "what": "sick", "day": "yesterday"}),
    ("hours_done", {}), ("hours_done", {"sheet": True}),
    ("plan", {"change": "nina", "off": True}), ("parcels", {}), ("bills", {"everything": True}),
    ("mark_bill", {"bill": "Voltix"}), ("leave_out", {"what": "Lidl"}), ("message_person", {"to": "Luke", "text": "Running late"}), ("messages_with", {"person": "Luke"}), ("subscriptions", {}),
    ("fixed_payment", {"name": "rent", "amount": 700, "day": "1"}), ("money_leaving", {}), ("fixed_payment", {"name": "rent", "drop": True}),
    ("forget_subscription", {"merchant": "Streamly"}),
    ("add_debt", {"people": ["Nina", "Sam"], "receipt": "{receipt}", "what": "food"}), ("add_debt", {"people": ["Luke"], "amount": 20, "i_owe": True}),
    ("who_owes", {}), ("debt_paid", {"person": "Nina"}), ("fix_debt", {"person": "Nina", "undo": True}),
    ("gift", {"person": "Nina", "what": "she'd love a pasta machine"}), ("gift", {"person": "Nina", "what": "a scarf", "given": True}),
    ("wait_for", {"who": "Example Shop", "what": "the kettle", "kind": "refund", "amount": 18.40}), ("loose_ends", {"everything": True}),
    ("mark_loose_end", {"which": "kettle"}),
    ("run_errand", {"request": "a table at Umi"}), ("errand_status", {}), ("stop_errand", {}), ("tell_errand", {"message": "at 8"}),
    ("follow_up_errand", {"message": "book it"}), ("errand_answer", {"answer": "19:00"}),
    ("watching", {}), ("repeat_checks", {}), ("keep_checking", {"what": "a table for two at Umi", "until": f"{SOON}T20:00", "name": "Umi"}),
    ("change_check", {"what": "a table for two at Umi, any time after 19:00"}), ("repeat_checks", {}),
    ("watching", {}), ("stop_checking", {"check": "umi"}), ("repeat_checks", {}),
    ("remind", {"when": WHEN, "text": "Call the bank"}), ("remind", {"when": WHEN, "text": "Pills", "repeat": "daily"}),
    ("set_birthday", {"person": "Luke", "date": "1990-03-14"}), ("person", {"name": "Luke"}), ("reminders", {}),
    ("change_reminder", {"id": "{reminder}", "when": f"{SOON}T11:00"}), ("finish_reminder", {"id": "{reminder}", "said": "called the bank"}),
    ("reopen_reminder", {"id": "{reminder}"}), ("cancel_reminder", {"id": "{reminder}", "said": "called the bank"}),
    ("schedule_job", {"job": "checkin", "off": True}), ("skip_job", {"job": "brief", "date": str(SOON)}),
    ("schedule_job", {"job": "brief", "at": "10:00"}), ("schedules", {}), ("set_brief_voice", {"on": True}),
    ("set_location", {"place_or_timezone": "Rome", "until": str(SOON)}), ("location", {}), ("forget", {"path": "people/luke.md"}),
]
REFUSED = {"file_mail_receipt", "message_person", "send_email", "messages_with"}  # there is nothing here for it to do, so it says no: any other error is a bug


@pytest.fixture
def box(tmp_path, monkeypatch):
    store = Store(tmp_path / "box")
    store.init()
    (tmp_path / "photo.jpg").write_bytes(b"x")
    for name in ("start", "follow_up", "status"):
        monkeypatch.setattr(chat, name, lambda *a, **k: MIXED)
    for name in ("stop", "tell", "answer"):
        monkeypatch.setattr(chat, name, lambda *a, **k: "Passed on")
    letter = {"id": "m1", "text": "hello", "attachments": ["a.pdf"], "bulk": False}
    monkeypatch.setattr(mail, "search_gmail", lambda *a: {"emails": [letter], "not_searched": []})
    monkeypatch.setattr(mail, "read_full", lambda *a: letter)
    monkeypatch.setattr(mail, "for_reply", lambda *a: letter)
    now = datetime.now().isoformat(timespec="seconds")
    month = store.root / "mail" / f"{TODAY:%Y}" / f"{TODAY:%m}"
    month.mkdir(parents=True)
    (month / f"{TODAY:%d}.jsonl").write_text(json.dumps({
        "id": "m1", "time": now, "to": "info", "from": "a@voltix.example", "from_name": "Voltix", "subject": "Bill", "bulk": False,
        "important": True, "summary": "A bill", "facts": [{"type": "deadline", "due": str(SOON)}]}) + "\n")
    (store.root / "bills.json").write_text(json.dumps({"bills": [{
        "id": "b1", "company": "Voltix", "via": "", "what": "power", "amount": 45.0, "currency": "EUR", "refs": ["1"], "due": "",
        "retry": "", "failed": True, "last_warning": True, "state": "open", "closed": "", "by": "", "first": now, "last": now,
        "reminders": 2, "known": False, "told": [], "tell": {}}], "seen": {}}))
    from black_box import errands, suggestions

    (store.root / "subscriptions.json").write_text(json.dumps({"subscriptions": [{
        "merchant": "Streamly", "amount": 9.99, "currency": "EUR", "period": "monthly", "last": str(TODAY)}], "forgotten": {}, "seen": {}}))
    monkeypatch.setattr(errands, "forget_subscription", lambda store, merchant: merchant)
    suggestions.add(store, "add_calendar_event", "Add it? (yes / no)", {"title": "Fair", "start": WHEN}, "k")
    return store


def test_every_tool_answers_through_the_mcp_call(box, tmp_path):
    mcp = build(box.root)
    known = {"{photo}": str(tmp_path / "photo.jpg")}

    async def go():
        missing = {t.name for t in await mcp.list_tools()} - {name for name, _ in CALLS}
        assert not missing, f"add a line to CALLS for {missing}"
        failed = {}
        for name, args in CALLS:
            args = json.loads(json.dumps(args).replace("{photo}", known["{photo}"]).replace(
                "{receipt}", known.get("{receipt}", "")).replace("{reminder}", known.get("{reminder}", "")))
            try:
                text = str(await mcp.call_tool(name, args))
            except Exception as exc:  # noqa: BLE001 - all of them at once
                if name not in REFUSED or "validation error" in str(exc):
                    failed[f"{name} {args}"] = str(exc)[:300]
                continue
            known["{receipt}"] = known.get("{receipt}") or next(
                (p.relative_to(box.root).as_posix() for p in (box.root / "receipts").rglob("*lidl*.md")), "")
            if name == "remind" and "{reminder}" not in known:
                known["{reminder}"] = text.split("[")[-1].split("]")[0] if "[" in text else ""
                known["{reminder}"] = json.loads((box.root / "reminders.json").read_text())[0]["id"]
        assert failed == {}
    asyncio.run(go())


def call(box, name, **args):
    out = asyncio.run(build(box.root).call_tool(name, args))
    return out[1]["result"] if isinstance(out, tuple) else str(out)


def test_turning_the_checkin_off_takes_the_nudge_along_and_says_so(box):
    assert call(box, "schedule_job", job="checkin", off=True) \
        == "The evening check-in is off, and it won't ask again later in the evening"
    jobs = json.loads((box.root / "schedule.json").read_text())
    assert jobs["checkin"]["off"] and jobs["nudge"]["off"]
    call(box, "schedule_job", job="checkin")
    jobs = json.loads((box.root / "schedule.json").read_text())
    assert "off" not in jobs["checkin"] and "off" not in jobs["nudge"]
    call(box, "schedule_job", job="nudge", off=True)  # by itself: it stays off
    call(box, "schedule_job", job="checkin", off=True)
    call(box, "schedule_job", job="checkin")
    assert json.loads((box.root / "schedule.json").read_text())["nudge"]["off"]


def test_forget_says_the_message_is_still_kept_and_takes_the_facts_along(box):
    call(box, "remember", fact="Luke starts on Monday", about="people/Luke")
    call(box, "remember", fact="The key is in the box")
    call(box, "file_note", kind="people", title="Luke", body="Likes chess\nMoved to Gozo")
    text = call(box, "forget", path="people/luke.md", words="likes chess")
    assert "still kept" in text and "!forget 5 minutes" in text
    note = (box.root / "people/luke.md").read_text()
    assert "chess" not in note and "Gozo" in note and "Monday" in note
    call(box, "forget", path="people/luke.md")
    facts = (box.root / "facts.md").read_text()
    assert "Monday" not in facts and "The key" in facts
    call(box, "forget", path="facts.md", words="the key is")
    assert "The key" not in (box.root / "facts.md").read_text()


def test_money_spent_without_a_receipt_counts_and_can_be_corrected(box):
    call(box, "file_receipt", merchant="Barber", date=str(TODAY), total=12.5, category="care")
    [row] = box.ledger()
    assert row["total"] == "12.50" and row["file"].endswith(".md")
    call(box, "recategorise", path=row["file"], category="health")
    assert box.ledger()[0]["category"] == "health"
    assert "that is all" in call(box, "forget", path=row["file"])
    assert box.ledger() == []


def test_the_tools_are_there_from_the_start(box, capsys):
    from black_box import posted
    from black_box.cli import main

    file = box.root / ".mcp.json"
    assert posted.loads_tools(box.root)  # a new folder
    data = json.loads(file.read_text())
    del data["mcpServers"]["black-box"]["alwaysLoad"]
    data["mcpServers"]["mine"] = {"command": "x"}
    file.write_text(json.dumps(data))
    assert not posted.loads_tools(box.root)
    assert main(["--data", str(box.root), "posted", "--install"]) == 0
    after = json.loads(file.read_text())["mcpServers"]
    assert after["black-box"]["alwaysLoad"] is True and after["black-box"]["args"] and after["mine"] == {"command": "x"}
    assert "Already there" not in capsys.readouterr().out
    main(["--data", str(box.root), "posted", "--install"])
    assert "Already there" in capsys.readouterr().out


def test_a_mistake_in_the_settings_stops_only_the_tools_that_need_one(box, tmp_path):
    path = tmp_path / "config" / "config.toml"
    path.write_text('drive_dir = "~/x\n', encoding="utf-8")
    assert "Reminder set for" in call(box, "remind", when=WHEN, text="Call the bank")
    assert "Barber" in str(call(box, "file_receipt", merchant="Barber", date=str(TODAY), total=12.5) and box.ledger())
    call(box, "file_note", kind="people", title="Luke", body="New job at the bakery")
    hits = call(box, "search", query="bakery")
    assert "people/luke.md" in [h["path"] for h in hits] and "config.toml can't be read" in hits[-1]["snippet"]
    assert "people/luke.md" in [h["path"] for h in call(box, "search", query="bakery", kinds=["people"])]
    server = build(box.root)
    for name, args in (("find_file", {"name": "thesis"}), ("search", {"query": "thesis", "kinds": ["drive"]})):
        with pytest.raises(Exception, match="config.toml can't be read"):
            asyncio.run(server.call_tool(name, args))
    path.write_text(f'drive_dir = "{tmp_path}/x"\n', encoding="utf-8")
    asyncio.run(server.call_tool("find_file", {"name": "thesis"}))  # put right: no restart needed


def test_a_repeating_reminder_that_is_done_says_when_it_is_next_and_is_never_cancelled(box):
    from black_box import posted
    from black_box.schedule import Schedule

    call(box, "remind", when=WHEN, text="Take the bins out", repeat="weekly")
    posted.hook(json.dumps({"session_id": "s", "prompt": "took the bins out"}))
    [item] = Schedule(box).reminders()
    said = call(box, "finish_reminder", id=item["id"], said="took the bins out")
    assert f"next {SOON:%a} {SOON.day} {SOON:%b} 10:00, weekly" in said and "Don't cancel" in said
    assert len(Schedule(box).reminders()) == 1


def test_done_said_twice_is_no_error(box):
    from black_box import posted
    from black_box.schedule import Schedule

    call(box, "remind", when=WHEN, text="Call the bank")
    posted.hook(json.dumps({"session_id": "s", "prompt": "called the bank"}))
    [item] = Schedule(box).reminders()
    assert call(box, "finish_reminder", id=item["id"], said="called the bank").startswith("Done: Call the bank")
    for tool in ("finish_reminder", "cancel_reminder"):
        assert call(box, tool, id=item["id"], said="done").startswith("Ticked off already: Call the bank")


def test_a_document_sent_twice_is_filed_once_and_its_date_can_be_put_right(box, tmp_path):
    photo = str(tmp_path / "photo.jpg")
    wrong = call(box, "file_doc", path=photo, kind="bills", title="Water", due=str(SOON))
    assert wrong.startswith(f"Filed: Water, due {SOON:%a} {SOON.day} {SOON:%b} [docs/bills/")
    again = call(box, "file_doc", path=photo, kind="bills", title="Water bill")
    assert again.startswith("Filed already on ") and f"Water, due {SOON:%a}" in again
    assert len(list((box.root / "docs").rglob("*.md"))) == 1
    call(box, "file_doc", path=photo, kind="bills", title="Water", due=str(SOON + timedelta(days=1)), again=True)
    call(box, "forget", path=wrong.split("[")[1].rstrip("]"))
    [note] = (box.root / "docs").rglob("*.md")
    assert str(SOON + timedelta(days=1)) in note.read_text() and list(note.parent.glob("*.jpg"))


def test_a_receipt_says_its_date_when_it_isnt_todays_and_the_one_it_looks_like(box):
    old = TODAY - timedelta(days=9)
    assert call(box, "file_receipt", merchant="Lidl", date=str(TODAY), total=4.5).startswith("Filed: Lidl, EUR 4.50 [")
    assert f"Aldi, EUR 7.00, {old:%a} {old.day} {old:%b}" in call(box, "file_receipt", merchant="Aldi", date=str(old), total=7)
    twice = call(box, "file_receipt", merchant="Aldi", date=str(old), total=7)
    assert twice.startswith("Not filed") and str(old) not in twice.split("[")[0]


def test_regular_jobs_are_told_in_the_owners_words(box):
    assert call(box, "schedule_job", job="brief", at="8:00", days="mon,wed").startswith("The morning brief: 08:00 on Mon and Wed, ")
    assert "every day" in call(box, "schedule_job", job="mail", at="19:00", days="daily")
    assert call(box, "skip_job", job="checkin", date=str(SOON)) == f"The evening check-in is skipped on {SOON:%a} {SOON.day} {SOON:%b}"
    both = call(box, "skip_job", job="checkin", date=str(SOON + timedelta(days=1)))
    assert both.endswith(f"Also skipped: {SOON:%a} {SOON.day} {SOON:%b}")


def test_the_journal_page_is_given_when_it_is_written(box, monkeypatch):
    from black_box import diarist

    page = box.root / "journal" / "page.md"
    monkeypatch.setattr(diarist, "write_day", lambda store, day: page)
    page.write_text("---\nkind: \"journal\"\n---\n# Monday\n\nYou went swimming.\n")
    text = call(box, "write_journal", date=str(TODAY - timedelta(days=1)))
    assert "You went swimming." in text and "kind:" not in text


def test_something_deleted_by_mistake_is_brought_back(box):
    call(box, "file_note", kind="things", title="Bike", body="Serviced in May")
    call(box, "forget", path="things/bike.md")
    assert call(box, "forget", path="things/bike.md", undo=True).startswith("It's back")
    assert "May" in (box.root / "things/bike.md").read_text()
