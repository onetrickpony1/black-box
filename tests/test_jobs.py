"""The minute tick, wired to the real jobs: the brief goes out, the diary writes a page, and every tool exists."""

import asyncio
from datetime import datetime

from black_box import diarist, jobs
from black_box.mcp_server import build
from black_box.schedule import Schedule
from black_box.store import Store


def test_the_tick_sends_the_brief_and_writes_the_diary(tmp_path, monkeypatch):
    store = Store(tmp_path / "box")
    store.init()
    Schedule(store).remind("2026-12-14T15:00", "Dentist", now=datetime(2026, 12, 13))
    monkeypatch.setattr(diarist, "ask_claude", lambda prompt, model, timeout=0: "You rested.")
    sent = []
    send = lambda t: sent.append(t) or True
    # The first tick also catches up on yesterday's diary and nudge, less than 12 hours late, but not on the night's backup (the
    # nudge has nothing to say: no check-in went out that day)
    assert jobs.tick(store.root, now=datetime(2026, 12, 14, 9, 0), send=send) == ["brief", "diary", "nudge",
                                                                                       "reading the calendar", "a look at your trips"]
    assert sent[0] == "Good morning. Dentist 15:00." and len(sent) == 1  # backups are off: nothing to say
    assert (store.root / "journal/2026/12/2026-12-13.md").exists()
    assert "diary" in jobs.tick(store.root, now=datetime(2026, 12, 14, 23, 45), send=send)
    page = store.root / "journal/2026/12/2026-12-14.md"
    assert "Nothing you did was recorded on this day." in page.read_text()
    assert (store.root / "timeline.html").exists()  # an empty home: no Claude call for an empty day


def test_every_tool_is_there(tmp_path):
    store = Store(tmp_path / "box")
    store.init()

    async def names():
        return {t.name for t in await build(store.root).list_tools()}

    assert asyncio.run(names()) == {
        "keep", "file_note", "list_items", "pass_on", "file_receipt", "file_doc", "remember", "search", "find_file", "day", "write_journal",
        "spend", "remind", "reminders", "change_reminder", "finish_reminder", "reopen_reminder", "cancel_reminder", "due_soon", "drop_rule",
        "correct_profile", "schedule_job", "skip_job", "schedules", "calendar_events", "refile",
        "recategorise", "forget", "add_rule", "send_files", "recent_mail", "add_mail_rule", "search_gmail", "read_email", "draft_reply", "send_email", "suggestions",
        "answer_suggestion",
        "skip_event", "plan", "set_hours", "log_hours", "hours_done", "leave_out", "parcels", "bills", "mark_bill", "subscriptions", "forget_subscription", "mail_receipts", "file_mail_receipt",
        "set_birthday", "person",
        "set_location", "location",
        "set_brief_voice",
        "run_errand", "errand_status", "stop_errand", "errand_answer", "tell_errand",
        "follow_up_errand", "keep_checking", "repeat_checks", "change_check", "stop_checking", "watching",
        "message_person", "messages_with", "money_leaving", "fixed_payment",
        "wait_for", "loose_ends", "mark_loose_end", "gift", "add_debt", "who_owes", "debt_paid", "fix_debt"}


def test_the_chats_instructions_name_only_real_tools(tmp_path):
    """Every tool name or argument the template AGENTS.md gives in backticks exists. The tools' own descriptions, which
    the chat always has, say the rest."""
    import re
    from importlib import resources

    store = Store(tmp_path / "box")
    store.init()
    tools = asyncio.run(build(store.root).list_tools())
    known = {t.name for t in tools} | {a for t in tools for a in (t.inputSchema.get("properties") or {})}
    text = (resources.files("black_box") / "template" / "AGENTS.md").read_text(encoding="utf-8")
    assert {n for n in re.findall(r"`([a-z]+_[a-z_]+)`", text)} - known == set()
    assert len(text) < 7500  # it was cut down once: what a tool's description says doesn't belong in it


def _store(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return store


def test_a_reply_after_midnight_reaches_the_day_it_is_about(tmp_path, monkeypatch):
    from datetime import date

    store = _store(tmp_path)
    day = date(2026, 12, 14)
    store.keep(text="Beach, then thesis work.", when=datetime(2026, 12, 15, 0, 30))
    store.keep(text="Up early for the bus.", when=datetime(2026, 12, 15, 7, 0))  # the next day's own
    messages = diarist._messages(store, day)
    assert messages == ["00:30 (after midnight) Beach, then thesis work."]
    assert diarist.yours({}, messages, day) == []  # it doesn't make the day start at 00:30
    prompts = []
    monkeypatch.setattr(diarist, "ask_claude", lambda prompt, model, timeout=0: prompts.append(prompt) or "A day.")
    text = diarist.write_day(store, day, home=tmp_path / "home").read_text()
    assert "Beach, then thesis work." in prompts[0] and "Up early" not in prompts[0] and "A day." in text


def test_last_nights_page_is_written_again_at_four_only_when_a_reply_came_late(tmp_path, monkeypatch):
    import os

    store = _store(tmp_path)
    monkeypatch.setattr(diarist, "ask_claude", lambda prompt, model, timeout=0: "You rested.")
    sent = []
    send = lambda t: sent.append(t) or True
    for job in ("brief", "backup", "checkin", "nudge"):
        Schedule(store).set_job(job, off=True)
    jobs.tick(store.root, now=datetime(2026, 12, 14, 23, 45), send=send)
    page = store.root / "journal/2026/12/2026-12-14.md"
    os.utime(page, (datetime(2026, 12, 14, 23, 45, 30).timestamp(),) * 2)
    assert "late replies" not in jobs.tick(store.root, now=datetime(2026, 12, 15, 4, 0), send=send)  # none came

    store.keep(text="Beach, then thesis work.", when=datetime(2026, 12, 15, 23, 50))
    jobs.tick(store.root, now=datetime(2026, 12, 15, 23, 45), send=send)
    page = store.root / "journal/2026/12/2026-12-15.md"
    os.utime(page, (datetime(2026, 12, 15, 23, 45, 30).timestamp(),) * 2)
    store.keep(text="And a late swim.", when=datetime(2026, 12, 16, 0, 40))
    seen = []
    monkeypatch.setattr(diarist, "ask_claude", lambda prompt, model, timeout=0: seen.append(prompt) or "You swam.")
    assert "late replies" in jobs.tick(store.root, now=datetime(2026, 12, 16, 4, 0), send=send)
    assert "Beach" in seen[0] and "(after midnight) And a late swim." in seen[0] and "You swam." in page.read_text()
    assert "late replies" not in jobs.tick(store.root, now=datetime(2026, 12, 16, 4, 1), send=send)  # once a day
    assert sent == []  # quiet


def test_the_brief_goes_as_a_voice_note_only_when_asked(tmp_path, monkeypatch):
    from black_box import brief

    store = _store(tmp_path)
    monkeypatch.setattr(diarist, "ask_claude", lambda prompt, model, timeout=0: "A day.")
    monkeypatch.setattr(brief, "morning", lambda *a, **k: "Good morning")
    calls = []

    def send(text, voice=False):
        calls.append((text, voice))
        return True

    jobs.tick(store.root, now=datetime(2026, 12, 14, 9, 0), send=send)
    assert ("Good morning", False) in calls  # off by default
    Schedule(store).set_brief_voice(True)
    calls.clear()
    jobs.tick(store.root, now=datetime(2026, 12, 15, 9, 0), send=send)
    assert ("Good morning", True) in calls
    assert all(not voice for text, voice in calls if text != "Good morning")  # only the brief is spoken


def test_brief_voice_comes_from_the_config_until_the_chat_sets_it(tmp_path):
    from black_box.config import config_dir

    store = _store(tmp_path)
    config_dir().mkdir(parents=True, exist_ok=True)
    (config_dir() / "config.toml").write_text("brief_voice = true\n", encoding="utf-8")
    from black_box.config import load_config

    schedule = Schedule(store)
    assert schedule.brief_voice(load_config().brief_voice) is True
    schedule.set_brief_voice(False)
    assert schedule.brief_voice(load_config().brief_voice) is False
    assert schedule.jobs()["brief"]["at"] == "09:00"  # the rest of the brief's settings stay


def test_an_older_wrong_number_still_gets_the_text(tmp_path):
    from black_box.schedule import wrong_number_sender

    log = tmp_path / "args"
    fake = tmp_path / "wrong-number"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$@" >> "%s"\n'
        'for a in "$@"; do [ "$a" = --voice ] && { echo "error: unrecognized arguments: --voice" >&2; exit 2; }; done\n'
        "exit 0\n" % log, encoding="utf-8")
    fake.chmod(0o755)
    send = wrong_number_sender(command=str(fake))
    assert send("Good morning", voice=True) is True
    assert log.read_text().splitlines() == ["notify --chat black-box --voice Good morning",
                                            "notify --chat black-box Good morning"]


def test_days_missed_while_the_computer_was_off_get_their_journal_pages(tmp_path):
    store = _store(tmp_path)
    Schedule(store).mark_ran("diary", datetime(2026, 12, 10, 23, 45))  # then off from Friday to Monday morning
    jobs.tick(store.root, now=datetime(2026, 12, 14, 9, 0), send=lambda t: True)
    pages = sorted(p.stem for p in (store.root / "journal").rglob("*.md"))
    assert pages == ["2026-12-11", "2026-12-12", "2026-12-13"]


def test_reminders_say_when_on_the_owners_clock(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    Schedule(store).remind("2030-01-02T10:00", "Call the bank")

    async def go():
        _, got = await build(store.root).call_tool("reminders", {})
        return got["result"]

    got = asyncio.run(go())
    assert got[0]["local"] == "2030-01-02T10:00" and got[0]["text"] == "Call the bank"
