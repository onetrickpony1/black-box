"""Gift ideas: the owner's own words come back once, about three weeks before the birthday, and never once it is given."""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from test_people import event

from black_box import ahead, brief, people
from black_box.mcp_server import build
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

BIRTHDAY = date(2027, 2, 6)
THREE_WEEKS = datetime(2027, 1, 16, 9, 0)
OCTOBER = datetime(2026, 10, 12, 12, 0)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    people.set_birthday(s, Schedule(s), "Nina", "02-06", now=OCTOBER)
    return s


def morning(store, now, monkeypatch, events=(), send=True):
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: list(events))
    sent = []
    text = brief.morning(store, Schedule(store), now, sent=sent)
    for note in sent if send else []:
        note()
    return text


def mornings(store, monkeypatch, first, last):
    out, day = [], first
    while day <= last:
        out += [(day.date(), line) for line in morning(store, day, monkeypatch).splitlines() if "You noted" in line]
        day += timedelta(days=1)
    return out


def test_a_wish_comes_back_once_three_weeks_ahead_with_its_day(store, monkeypatch):
    assert people.gift(store, "Nina", "she'd love a pasta machine", now=OCTOBER) == "Noted for Nina."
    assert people.gift(store, "Nina", "She'd love a pasta machine.", now=OCTOBER) == "Noted already for Nina."
    said = mornings(store, monkeypatch, datetime(2026, 12, 25, 9), datetime(2027, 3, 1, 9))
    assert said == [(date(2027, 1, 16), "- 🎂 Nina's birthday is in 3 weeks (Sat 6 Feb). You noted: she'd love a pasta "
                                        "machine (12 Oct).")]
    assert mornings(store, monkeypatch, datetime(2028, 1, 10, 9), datetime(2028, 2, 6, 9)) == []  # nor a year later


def test_a_morning_that_was_missed_or_didnt_go_out_is_made_up_for(store, monkeypatch):
    people.gift(store, "Nina", "she'd love a pasta machine", now=OCTOBER)
    assert "You noted" in morning(store, THREE_WEEKS, monkeypatch, send=False)
    text = morning(store, THREE_WEEKS + timedelta(days=3), monkeypatch)
    assert "Nina's birthday is in 18 days (Sat 6 Feb). You noted" in text


def test_a_given_wish_never_comes_back_and_what_was_given_can_be_asked(store, monkeypatch):
    people.gift(store, "Nina", "she'd love a pasta machine", now=OCTOBER)
    people.gift(store, "Nina", "a blue teapot, she saw one in the market", now=OCTOBER)
    row = store.file_receipt("", "Example Shop", "2026-12-01", 34.0, category="gifts")
    said = people.gift(store, "Nina", "a blue teapot", given=True, receipt=row.path, when="2026-12-24")
    assert said == "Noted: you gave Nina a blue teapot, EUR 34.00, Example Shop."
    got = people.about(store, "Nina", today=date(2027, 1, 2))
    assert got["gifts_given"] == ["a blue teapot, EUR 34.00, Example Shop (Dec 2026)"]
    assert got["would_like"] == ["she'd love a pasta machine (noted 12 Oct)"]
    text = morning(store, THREE_WEEKS, monkeypatch)
    assert "pasta machine" in text and "teapot" not in text


def test_not_given_after_all(store, monkeypatch):
    people.gift(store, "Nina", "she'd love a pasta machine", now=OCTOBER)
    people.gift(store, "Nina", "the pasta machine", given=True, now=OCTOBER)
    assert "You noted" not in morning(store, THREE_WEEKS, monkeypatch)
    assert people.gift(store, "Nina", "pasta machine", undo=True, now=OCTOBER) == "Nina hasn't had it, then."
    assert "gifts_given" not in people.about(store, "Nina")
    assert "You noted: she'd love a pasta machine (12 Oct)" in morning(store, THREE_WEEKS, monkeypatch)


def test_which_wish_was_given_is_never_guessed(store):
    people.gift(store, "Nina", "a pasta machine", now=OCTOBER)
    people.gift(store, "Nina", "a pasta bowl", now=OCTOBER)
    with pytest.raises(FilingError, match="more than one wish fits"):
        people.gift(store, "Nina", "the pasta thing", given=True, now=OCTOBER)
    people.gift(store, "Nina", "the pasta bowl", given=True, now=OCTOBER)
    assert people.about(store, "Nina")["would_like"][0].startswith("a pasta machine")


def test_a_wish_isnt_repeated_when_they_are_seen(store, monkeypatch):
    store.file_note("people", "Nina", "Started a new job.", when="2027-01-04")
    people.gift(store, "Nina", "she'd love a pasta machine", now=OCTOBER)
    text = morning(store, datetime(2027, 1, 5, 9), monkeypatch, [event("Coffee with Nina", "2027-01-05")])
    assert "You're seeing Nina today: Started a new job (4 Jan)." in text and "pasta" not in text


def test_only_marked_lines_come_back(store, monkeypatch):
    store.file_note("people", "Nina", "She'd love to come for dinner.", when="2026-12-01")
    assert "You noted" not in morning(store, THREE_WEEKS, monkeypatch)


def test_a_birthday_only_the_calendar_knows(store, monkeypatch):
    said = people.gift(store, "Sam", "he wants a new tent", now=OCTOBER)
    assert said.startswith("Noted for Sam. [Their birthday isn't known")
    monkeypatch.setattr(ahead, "at_once", lambda *a, **kw: {"events": [event("Sam's birthday", "2027-02-06", all_day=True)]})
    assert "Sam's birthday is in 3 weeks (Sat 6 Feb). You noted: he wants a new tent (12 Oct)." in morning(
        store, THREE_WEEKS, monkeypatch)


def test_the_tools(store):
    server = build(store.root)

    async def go():
        await server.call_tool("gift", {"person": "Nina", "what": "she'd love a pasta machine"})
        await server.call_tool("gift", {"person": "Nina", "what": "a scarf", "given": True})
        return (await server.call_tool("person", {"name": "Nina"}))[1]

    got = asyncio.run(go())
    assert got["would_like"] and got["gifts_given"][0].startswith("a scarf")
