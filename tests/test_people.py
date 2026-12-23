"""People: birthdays in notes and on the calendar, what was said about someone, and who you are seeing today."""

import asyncio
from datetime import date, datetime

import pytest

from black_box import brief, people
from black_box.mcp_server import build
from black_box.schedule import Schedule
from black_box.store import FilingError, Store, read_front_matter

TODAY = date(2026, 12, 15)  # a Tuesday
NOW = datetime(2026, 12, 15, 8, 0)


@pytest.fixture
def sched(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return Schedule(store, ran_path=tmp_path / "tick.json")


def event(title, day="2026-12-15", start="18:00", end="20:00", description="", all_day=False):
    if all_day:
        return {"start": day, "end": day, "all_day": True, "title": title, "where": "", "description": description}
    return {"start": f"{day}T{start}", "end": f"{day}T{end}", "all_day": False, "title": title, "where": "",
            "description": description}


def morning(sched, events, monkeypatch, now=NOW):
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: events)
    return brief.morning(sched.store, sched, now)


def test_set_birthday_makes_the_note_and_one_yearly_reminder(sched):
    store = sched.store
    sched.remind("2027-03-03", "Luke's birthday", repeat="yearly", now=NOW)  # set the old way, before
    got = people.set_birthday(store, sched, "Luke", "03-04", now=NOW)
    assert got == {"person": "Luke", "path": "people/luke.md", "birthday": "03-04", "next": "2027-03-04"}
    fields, body = read_front_matter((store.root / "people/luke.md").read_text())
    assert fields["birthday"] == "03-04" and fields["title"] == "Luke" and body.startswith("# Luke")
    people.set_birthday(store, sched, "luke", "1994-03-05", now=NOW)  # a correction, with the year
    open_ = sched.reminders()
    assert [(r["when"], r["text"], r["repeat"]) for r in open_] == [
        ("2027-03-05T09:00", "🎂 Luke's birthday today", "yearly")]
    assert read_front_matter((store.root / "people/luke.md").read_text())[0]["birthday"] == "1994-03-05"
    assert len(list((store.root / "people").glob("luke*.md"))) == 1


def test_a_changed_birthday_leaves_the_reminder_of_someone_with_a_longer_name(sched):
    store = sched.store
    for name, day in (("Sam", "09-09"), ("Sam Vella", "05-04"), ("Anna Sam", "03-02")):
        people.set_birthday(store, sched, name, day, now=NOW)
    people.set_birthday(store, sched, "Sam", "09-10", now=NOW)
    assert sorted((r["text"], r["when"][5:10]) for r in sched.reminders()) == [
        ("🎂 Anna Sam's birthday today", "03-02"), ("🎂 Sam Vella's birthday today", "05-04"),
        ("🎂 Sam's birthday today", "09-10")]


def test_older_birthday_reminders_without_a_person_go_by_the_whole_name(sched):
    store = sched.store
    kept = ("Sam Vella's birthday", "Anna Sam's birthday", "Order a cake for Sam's birthday")
    for text in ("🎂 Sam's birthday today", "sam’s birthday!", "Sam's birthday", *kept):
        sched.remind("2027-09-09", text, repeat="yearly", now=NOW)
    people.set_birthday(store, sched, "Sam", "09-10", now=NOW)
    assert sorted(r["text"] for r in sched.reminders()) == sorted([*kept, "🎂 Sam's birthday today"])


def test_a_birthday_reminder_whose_note_was_renamed_is_replaced(sched):
    store = sched.store
    people.set_birthday(store, sched, "Sam", "09-09", now=NOW)
    (store.root / "people/sam.md").rename(store.root / "people/sam-the-baker.md")
    people.set_birthday(store, sched, "Sam", "09-10", now=NOW)
    assert [(r["when"][:10], r["person"]) for r in sched.reminders()] == [("2027-09-10", "people/sam-the-baker.md")]


def test_set_birthday_keeps_what_the_note_had_and_refuses_bad_dates(sched):
    store = sched.store
    store.file_note("people", "Sarah", "Her mum is ill.", when="2026-12-01")
    people.set_birthday(store, sched, "Sarah", "2-29", now=NOW)
    text = (store.root / "people/sarah.md").read_text()
    assert "Her mum is ill." in text and 'birthday: "02-29"' in text
    assert sched.reminders()[0]["when"] == "2027-02-28T09:00"  # no 29 February in 2027
    for bad in ("13-01", "tomorrow", "02-30", "2030-01-01"):
        with pytest.raises(FilingError):
            people.set_birthday(store, sched, "Sarah", bad, now=NOW)
    with pytest.raises(FilingError):
        people.set_birthday(store, sched, "  ", "01-01", now=NOW)


def test_person_finds_by_name_aka_and_part_of_a_name(sched):
    store = sched.store
    store.file_note("people", "Luke Borg", "Luke started a new job at the bank.", when="2026-12-03")
    store.file_note("people", "Luke Borg", "- Moving flat in January\n- Has a new dog", when="2026-12-10")
    store._set_fields(store.root / "people/luke-borg.md", {"aka": ["Lukey"], "birthday": "1990-12-20"})
    for name in ("Luke Borg", "lukey", "luke", "luke-borg"):
        assert people.find(store, name).title == "Luke Borg"
    got = people.about(store, "Luke", today=TODAY)
    assert got["birthday"] == "1990-12-20" and got["next_birthday"] == "2026-12-20" and got["turns"] == 36
    assert got["last_mentioned"] == "2026-12-10"
    assert [r["text"] for r in got["recent"]] == ["Has a new dog", "Moving flat in January",
                                                 "Luke started a new job at the bank."]
    assert "# Luke Borg" in got["note"]
    store.file_note("people", "Luke Camilleri", "Plays football.")
    assert people.find(store, "luke") is None  # two Lukes: ambiguous
    with pytest.raises(FilingError, match="no note"):
        people.about(store, "Nobody")


def test_calendar_birthdays_are_recognised():
    titles = ["Luke's birthday", "James' birthday", "Birthday: Anna", "Luke Borg's birthday", "Happy birthday Mia!",
              "Elena’s 30th birthday", "Birthday party", "Luke's birthday dinner", "Team lunch"]
    got = people.calendar_birthdays([event(t, all_day=True) for t in titles])
    assert [name for _, name in got] == ["Luke", "James", "Anna", "Luke Borg", "Mia", "Elena"]


def test_the_brief_says_birthdays_today_and_a_week_ahead_once(sched, monkeypatch):
    store = sched.store
    people.set_birthday(store, sched, "Luke", "12-15", now=datetime(2026, 12, 1))
    people.set_birthday(store, sched, "Sarah", "1988-12-22", now=datetime(2026, 12, 1))
    week = [event("Luke's birthday", all_day=True),  # the same as the note: said once
            event("Birthday: Anna", day="2026-12-22", all_day=True),
            event("Mia's birthday", day="2026-12-18", all_day=True)]  # three days off: not mentioned
    text = morning(sched, week, monkeypatch)
    assert text.count("Luke's birthday") == 1 and text.startswith("Good morning. Luke's birthday.")
    assert "⏰" not in text  # the birthday reminder is said by the birthday line
    assert "🎂 Anna's birthday is next Tuesday (22 Dec)" in text
    assert "🎂 Sarah's birthday is next Tuesday (22 Dec)" in text
    assert "Mia" not in text


def test_the_brief_says_who_you_are_seeing_and_what_you_said(sched, monkeypatch):
    store = sched.store
    store.file_note("people", "Luke", "Luke started a new job.", when="2026-12-03")
    store.file_note("people", "Luke", "Moving flat in January.", when="2026-12-10")
    store.file_note("people", "Sarah", "Her mum is ill.", when="2026-11-20")
    store._set_fields(store.root / "people/sarah.md", {"aka": "Sal, Sarah V", "birthday": "12-07"})
    store.file_note("people", "Al", "Likes jazz.")
    week = [event("Dinner with luke"), event("Coffee", start="10:00", end="11:00", description="with Sal"),
            event("Algebra lecture", start="12:00", end="13:00"),  # "Al" only as part of a word
            event("Lunch with Luke", day="2026-12-17")]  # not today
    text = morning(sched, week, monkeypatch)
    assert "You're seeing Luke today: Moving flat in January (10 Dec); started a new job (3 Dec)." in text
    assert "You're seeing Sarah today: Her mum is ill (20 Nov); birthday was last week." in text
    assert "Al today" not in text
    assert text.count("You're seeing") == 2
    assert text.startswith("Good morning. Coffee 10:00 · Algebra lecture 12:00 · Dinner with luke")


def test_a_person_with_nothing_said_and_no_birthday_is_not_mentioned(sched, monkeypatch):
    (sched.store.root / "people/zoe.md").write_text("---\ntitle: Zoe\n---\n# Zoe\n")
    text = morning(sched, [event("Drinks with Zoe")], monkeypatch)
    assert "You're seeing" not in text and "Drinks with Zoe" in text


def test_the_brief_without_people_or_a_calendar_is_as_before(sched, monkeypatch):
    text = morning(sched, [], monkeypatch)
    assert "**People**" not in text and "Nothing on today" in text


def test_the_mcp_tools_set_a_birthday_and_read_a_person(sched):
    async def go():
        server = build(sched.store.root)
        await server.call_tool("file_note", {"kind": "people", "title": "Luke", "body": "Started a new job.",
                                             "date": "2026-12-03"})
        content, _ = await server.call_tool("set_birthday", {"person": "Luke", "date": "1990-06-01"})
        assert "Luke's birthday is 1 Jun 1990" in content[0].text
        _, got = await server.call_tool("person", {"name": "luke"})
        assert got["birthday"] == "1990-06-01" and got["recent"][0]["text"] == "Started a new job."

    asyncio.run(go())
    assert [r["text"] for r in Schedule(sched.store, ran_path=sched.ran_path).reminders()] == [
        "🎂 Luke's birthday today"]


def test_an_ical_event_brings_its_description(monkeypatch):
    from black_box import calendar
    from black_box.config import Config

    ics = (b"BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:1\nDTSTART:20261215T180000\nDTEND:20261215T200000\n"
           b"SUMMARY:Dinner\nDESCRIPTION:with Luke and Sarah\nEND:VEVENT\nEND:VCALENDAR\n")
    monkeypatch.setattr(calendar, "_fetch", lambda url, wait=30: ics)
    got = calendar.events(Config(calendar_ics=["x"]), TODAY, TODAY)
    assert got[0]["description"] == "with Luke and Sarah"


def test_a_birthday_set_while_away_is_at_nine_where_the_owner_is(sched, monkeypatch):
    from zoneinfo import ZoneInfo

    from black_box import travel

    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Malta"))
    travel.set_location(sched.store, "New York", now=datetime(2026, 12, 10, 12, 0))
    # 14:00 in Malta is 08:00 in New York: today's birthday is still to come there, at nine their time
    people.set_birthday(sched.store, sched, "Luke", "12-15", now=datetime(2026, 12, 15, 14, 0))
    item = sched.reminders()[0]
    assert (item["when"], item["tz"]) == ("2026-12-15T09:00", "America/New_York")
