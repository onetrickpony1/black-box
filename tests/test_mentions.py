"""The brief says a thing when it is new and when it is close, starts with what matters, and leaves out what it is told
to; other people's calendars and repeats don't count."""

import asyncio
import json
from datetime import date, datetime, timedelta

import pytest

from black_box import bills, brief, calendar, errands, jobs, mentions, said, suggestions
from black_box.config import Config
from black_box.mcp_server import build
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 14, 9, 0)


@pytest.fixture
def box(tmp_path):
    class Box:
        store = Store(tmp_path / "box")
        week: list = []

        def __init__(self):
            self.store.init()
            self.sched = Schedule(self.store, ran_path=tmp_path / "tick.json")
            self.img = tmp_path / "r.jpg"
            self.img.write_bytes(b"x")

        def brief(self, now=NOW, out=True, **kw):
            """The morning's brief; out: it was sent."""
            notes = []
            text = brief.morning(self.store, self.sched, now, sent=notes, **kw)
            for note in notes if out else []:
                note()
            return text

        def days(self, words, start=NOW, count=30):
            return [n for n in range(count) if words in self.brief(start + timedelta(days=n))]

        def receipt(self, shop, day, **kw):
            return self.store.file_receipt(str(self.img), shop, day, 20, category="home", **kw)

        def bill(self, ident="b1", company="FitClub", amount=45.0, **kw):
            state = bills._state(self.store)
            state["bills"].append({
                "id": ident, "company": company, "via": "", "what": "gym", "amount": amount, "currency": "EUR",
                "refs": [ident], "due": "2026-12-20", "retry": "", "failed": False, "last_warning": False,
                "state": "open", "closed": "", "by": "", "first": "2026-12-10T10:00", "last": "2026-12-10T10:00",
                "reminders": 1, "known": True, "told": [], "tell": {}, **kw})
            bills._save(self.store.root / bills.FILE, state)

    return Box()


def on(monkeypatch, *events):
    """The calendar holds these: (title, start, extra)."""
    rows = []
    for title, start, extra in events:
        rows.append({"start": start, "end": start, "all_day": "T" not in start, "title": title, "where": "",
                     "description": "", "calendar": "", **extra})
    monkeypatch.setattr(calendar, "_events", lambda cfg, a, b, strict, wait=30: [
        r for r in rows if calendar._overlaps(r, a, b)])


# dates

def test_a_coming_date_is_said_when_new_when_close_and_on_the_day(box):
    box.store.file_doc(str(box.img), "bills", "Water bill", due="2026-12-29")
    assert box.days("Water bill due") == [0, 12, 15]


def test_what_a_brief_that_never_went_out_said_is_said_again(box):
    box.store.file_doc(str(box.img), "bills", "Water bill", due="2026-12-29")
    assert "Water bill" in box.brief(out=False) and "Water bill" in box.brief()
    assert "Water bill" not in box.brief()


def test_the_tick_notes_what_the_brief_said_only_when_it_was_sent(box):
    box.store.file_doc(str(box.img), "bills", "Water bill", due="2026-12-29")
    jobs.tick(box.store.root, now=NOW, send=lambda t: False)
    assert mentions.read(box.store)["said"] == {}
    jobs.tick(box.store.root, now=NOW + timedelta(minutes=1), send=lambda t: True)
    assert mentions.read(box.store)["said"]


def test_a_return_window_is_said_two_days_before_and_on_the_last_day_and_isnt_a_warranty(box):
    box.receipt("Homeware", "2026-12-14", return_by="2026-12-24")
    box.receipt("Oldshop", "2026-12-14", warranty_until="2026-12-28", note="Returns within 14 days with this receipt")
    box.receipt("Laptops", "2024-12-26", warranty_until="2026-12-26", note="2 year guarantee")
    assert box.days("take things back to Homeware") == [8, 10]
    assert [what for _, what in brief.upcoming(box.store, NOW.date())] == [
        "last day to take things back to Homeware (EUR 20.00)", "warranty from Laptops (2024-12-26) ends",
        "last day to take things back to Oldshop (EUR 20.00)"]


def test_a_short_real_warranty_stays_one(box):
    assert brief.return_day({"date": "2026-12-01", "warranty_until": "2027-01-30", "note": "60 days warranty"}) is None
    assert brief.return_day({"date": "2026-12-01", "warranty_until": "2027-01-30", "note": ""}) == date(2027, 1, 30)
    assert brief.return_day({"date": "2026-12-01", "warranty_until": "2028-12-01", "note": "returns 30 days"}) is None


def test_a_ledger_from_before_returns_were_kept_takes_one(box):
    ledger = box.store.root / "receipts/receipts.csv"
    ledger.write_text("date,merchant,total,currency,vat,category,warranty_until,file,note\n"
                      "2026-12-01,\"Shop, old\",5.00,EUR,,food,,receipts/a.jpg,a note\n")
    box.receipt("New", "2026-12-14", return_by="2026-12-24")
    rows = box.store.ledger()
    assert [(r["merchant"], r["return_by"], r["file"][:9]) for r in rows] == [("Shop, old", "", "receipts/"),
                                                                             ("New", "2026-12-24", "receipts/")]


# the first line

def test_the_first_line_has_the_day_and_what_presses_and_nothing_is_said_twice(box, monkeypatch):
    on(monkeypatch, ("Dentist", "2026-12-14T15:00", {}), ("Statistics exam", "2026-12-16T09:00", {}))
    box.sched.remind("2026-12-14T18:00", "Collect the order from Flora (order 12345, paid): vase and tray. Ask for Sam.",
                     now=NOW)
    text = box.brief()
    assert text.splitlines()[0] == ("Good morning. Dentist 15:00 · Collect the order from Flora 18:00 · Statistics exam "
                                    "on Wednesday.")
    assert text.count("Dentist") == text.count("Flora") == 1 and "12345" not in text


def test_reminders_that_ask_every_day_by_themselves_are_named_without_their_times(box):
    for what in ("Call the bank", "Buy a lamp"):
        box.sched.remind("2026-12-13T11:00", what, now=NOW - timedelta(days=1), until_done=True)
    box.sched.tick(lambda t: True, {}, NOW.replace(day=13, hour=11))
    assert box.brief() == ("Good morning. 2 things still to do.\n\n**Still to do**\n- ⏰ Call the bank\n"
                           "- ⏰ Buy a lamp")


# the calendar

def test_an_event_in_several_calendars_shows_once(box, monkeypatch):
    on(monkeypatch, ("Christmas Day", "2026-12-14", {"calendar": "Holidays in Malta"}),
       ("Christmas Day", "2026-12-14", {"calendar": "Holidays in Spain", "description": "Public holiday"}),
       ("Lunch", "2026-12-14T12:00", {}), ("Lunch", "2026-12-14T13:00", {}))
    found = calendar.events(Config(), NOW.date(), NOW.date())
    assert [e["title"] for e in found] == ["Christmas Day", "Lunch", "Lunch"]
    assert found[0]["calendars"] == ["Holidays in Malta", "Holidays in Spain"]
    assert found[0]["description"] == "Public holiday"


def test_exams_and_hand_ins_are_seen_ahead_and_lectures_arent(box, monkeypatch):
    on(monkeypatch, ("Team Assignment: FINAL (30%) [12AB]", "2026-12-24", {"description": "Type: Canvas"}),
       ("Statistics and Methods", "2026-12-24T09:00", {"description": "Type: Computer-based resit\n\nCode: 1"}),
       ("XY101/LEC/01", "2026-12-24T10:00", {"description": "Event type: Lecture 1"}),
       ("Exam skills", "2026-12-24T11:00", {"description": "Event type: Lecture 4"}),
       ("Lecture: how to write a final paper", "2026-12-24T12:00", {}))
    assert box.days("Team Assignment", count=10) == [3, 8]
    fresh = brief._deadlines(calendar.events(Config(), NOW.date(), date(2026, 12, 30)), NOW.date())
    assert [c.what for c in fresh] == ["Team Assignment: FINAL (30%)",
                                       "Statistics and Methods (computer-based resit), 09:00"]


@pytest.mark.parametrize("title, yes", [
    ("Resit Statistics", True), ("Thesis deadline", True), ("Hertentamen recht", True), ("Midterm exam", True),
    ("World Cup final", False), ("Tutorial assignment 3", False), ("Exam review", False), ("Blood test", False),
    ("Dinner", False), ("Methodology: Analysing, Presenting, and Writing", False)])
def test_what_counts_as_a_deadline(title, yes):
    assert calendar.is_deadline({"title": title, "description": ""}) is yes


def test_a_calendar_that_is_someone_elses_counts_nowhere(box, monkeypatch):
    on(monkeypatch, ("Law exam", "2026-12-15T09:00", {"calendar": "Sam's timetable"}),
       ("Party", "2026-12-14T20:00", {"calendar": "Sam's timetable"}),
       ("Party", "2026-12-14T20:00", {"calendar": "Me"}), ("Shift", "2026-12-14T10:00", {"calendar": "Me"}))
    assert "Law exam" in box.brief(out=False)
    server = build(box.store.root)
    answer = asyncio.run(server.call_tool("leave_out", {"what": "Sams Timetable", "calendar": True}))
    assert "Sam's timetable" in str(answer) and "But I have" not in str(answer)
    text = box.brief()
    assert "Law exam" not in text and "Party" in text and "Shift" in text
    calendar.skip("Shift", NOW.date())  # leaving out one event keeps the calendar out
    assert calendar.left_out(Config()) == ["Sam's timetable"]
    calendar.leave_calendar_out("Sam's timetable", Config(), undo=True)
    assert "Law exam" in box.brief()


def test_calendars_are_matched_loosely_but_not_mixed_up(monkeypatch):
    others = ["Sam's calendar", "Course 2026"]
    assert calendar.not_mine("Sams Calendar", others) and calendar.not_mine("sam", others)
    assert not calendar.not_mine("Sam & me", others) and not calendar.not_mine("Course 2027", others)
    assert not calendar.not_mine("", others) and not calendar.not_mine(None, others)
    monkeypatch.setattr(calendar, "known_calendars", lambda: ["Sam work", "Sam law", "Me"])
    with pytest.raises(FilingError, match="ask the owner which: Sam work, Sam law"):
        calendar.leave_calendar_out("Sam", Config())
    assert "Those I know: Sam work" in calendar.leave_calendar_out("Alex", Config())


def test_the_trip_checks_leave_the_calendar_out_too(box, monkeypatch):
    from black_box import trips

    calendar.leave_calendar_out("Sam's timetable", Config())
    monkeypatch.setattr(calendar, "_ask_connector", lambda *a, **k: json.dumps(
        [{"title": "Exam", "calendar": "Sams timetable", "start": "2026-12-15T09:00"},
         {"title": "Mine", "calendar": "Me", "start": "2026-12-15T09:00"}]))
    assert [e["title"] for e in trips._ask(Config(), "{source}", NOW.date(), NOW.date(), 1)] == ["Mine"]


# leaving things out

def test_anything_in_the_brief_can_be_left_out_and_brought_back(box):
    box.receipt("Laptops", "2024-12-26", warranty_until="2026-12-26")
    box.store.file_doc(str(box.img), "bills", "Water bill", due="2026-12-29")
    errands._save(box.store.root / errands.PARCELS, {"parcels": [
        {"id": "p1", "item": "blue lamp", "merchant": "Lights", "status": "shipped", "eta": "2026-12-15",
         "updated": "2026-12-13T10:00", "first": "2026-12-13T10:00"}]})
    text = box.brief(out=False, waiting="- Jo: Lunch? (asked Sat)")
    assert all(w in text for w in ("Laptops", "Blue lamp", "Jo: Lunch"))
    box.brief(waiting="- Jo: Lunch? (asked Sat)")
    for words in ("the laptops warranty", "that lamp parcel", "Jo lunch"):
        mentions.leave_out(box.store, words, now=NOW)
    text = box.brief(NOW + timedelta(days=1), waiting="- Jo: Lunch? (asked 2 days ago)")
    assert not any(w in text for w in ("Laptops", "blue lamp", "Jo"))
    assert "Laptops" not in str(brief.due(box.store, NOW.date()))
    assert mentions.leave_out(box.store, "laptops", undo=True) == ["warranty from Laptops (2024-12-26) ends"]
    assert "Laptops" in str(brief.due(box.store, NOW.date()))


def test_leaving_out_says_what_there_is_or_asks_which(box):
    box.receipt("Laptops", "2024-12-26", warranty_until="2026-12-26")
    box.receipt("Laptops", "2024-12-28", warranty_until="2026-12-28")
    with pytest.raises(FilingError, match="more than one fits"):
        mentions.leave_out(box.store, "laptops", now=NOW)
    with pytest.raises(FilingError, match="There is: warranty from Laptops"):
        mentions.leave_out(box.store, "bicycle", now=NOW)
    assert len(mentions.leave_out(box.store, "laptops", every=True, now=NOW)) == 2


def test_a_left_out_parcel_sends_no_messages(box):
    parcel = {"id": "p1", "item": "lamp", "status": "shipped", "updated": NOW.isoformat(), "first": NOW.isoformat(),
              "told": [], "tell": {"x": {"text": "📦 Delayed: lamp.", "at": NOW.isoformat()}}}
    errands._save(box.store.root / errands.PARCELS, {"parcels": [parcel]})
    mentions.leave_out(box.store, "lamp", now=NOW)
    assert errands.check(box.store, NOW, lambda t: True) == []


def test_a_bill_or_an_event_told_to_leave_out_goes_the_way_of_its_own_tool(box, monkeypatch):
    on(monkeypatch, ("Book club", "2026-12-14T19:00", {}))
    box.bill()
    box.brief()
    mentions.leave_out(box.store, "fitclub", now=NOW)
    mentions.leave_out(box.store, "book club", now=NOW)
    assert bills.listed(box.store) == [] and calendar._skips()[0]["day"] == "2026-12-14"
    mentions.leave_out(box.store, "book club", undo=True, now=NOW)
    assert calendar._skips() == []


# bills

def test_one_line_per_company_said_when_it_changes_and_once_a_week(box):
    box.bill("b1", due="2026-11-20")
    box.bill("b2", due="2026-12-10", amount=180.0, via="Collect & Co", last_warning=True)
    text = box.brief()
    assert text.startswith("Good morning. FitClub EUR 180.00 overdue.")
    assert ("**Unpaid**\n- 💸 FitClub, EUR 180.00, was due Thu 10 Dec, Collect & Co is collecting it; and 1 more bill from "
            "them (EUR 45.00)\nPaid, not yours, or leave it?") in text
    assert box.days("FitClub", NOW + timedelta(days=1), 14) == [6, 13]
    box.bill("b3", amount=9.0)
    assert "FitClub" in box.brief(NOW + timedelta(days=16))


def test_a_bill_is_said_again_when_its_day_is_close_and_when_it_has_gone(box):
    box.bill(due="2026-12-19")
    assert box.days("FitClub", count=7) == [0, 3, 6]


def test_not_mine_drops_all_of_a_company_and_a_new_one_from_it_stays_quiet(box):
    box.bill("b1")
    box.bill("b2", amount=180.0, via="Collect & Co")
    assert bills.mark(box.store, "fitclub", "not_mine", NOW)["bill"] == "FitClub, all 2"
    state = bills._state(box.store)
    new = {"kind": "unpaid", "company": "FitClub", "via": "", "refs": ["zzz1"], "amount": 60.0, "currency": "EUR"}
    assert bills._dropped(state, new) and bills._dropped(state, {**new, "via": "Collect and Co"})
    assert not bills._dropped(state, {**new, "via": "Bailiffs Ltd"})  # that is news
    assert not bills._dropped(state, {**new, "company": "Waterworks"})
    assert bills.mark(box.store, "fitclub", "open", NOW)["bill"] == "FitClub, all 2"
    assert len(bills.listed(box.store)) == 2


def test_paid_asks_which_only_when_it_matters(box):
    box.bill("b1", due="2026-11-20")
    box.bill("b2")
    box.bill("b3", amount=180.0)
    with pytest.raises(FilingError, match="by amount, or all of them"):
        bills.mark(box.store, "FitClub", "paid", NOW)
    done = bills.mark(box.store, "FitClub", "paid", NOW, amount=45)
    assert done["still_unpaid"] == "1 more of the same amount"
    assert {b["id"] for b in bills.listed(box.store)} == {"b2", "b3"}
    bills.mark(box.store, "FitClub", "paid", NOW, every=True)
    assert bills.listed(box.store) == []


def test_whats_due_starts_with_what_is_overdue(box):
    box.store.file_doc(str(box.img), "bills", "Water bill", due="2026-12-29")
    box.bill("b1", company="Phoneco", due="2026-12-20")
    box.bill("b2", due="2026-12-01")
    rows = brief.due(box.store, NOW.date())
    assert [(r["what"].split()[0], r.get("state")) for r in rows] == [("FitClub", "overdue"), ("Phoneco", "unpaid"),
                                                                      ("Water", None)]
    out = asyncio.run(build(box.store.root).call_tool("due_soon", {}))
    assert "FitClub" in str(out)


def _offer(store, created=NOW, company="FitClub"):
    return suggestions.add(store, "add_reminder", "📌 Pay it? (yes / no)", {
        "due": "2027-01-05", "what": f"Pay the {company} gym invoice", "from": company}, f"k{created}{company}", created)


def test_closing_a_bill_takes_back_what_was_offered_about_it(box):
    box.bill()
    _offer(box.store)
    _offer(box.store, company="Waterworks")
    bills.mark(box.store, "FitClub", "paid", NOW + timedelta(hours=1))
    assert [s["data"]["from"] for s in suggestions.pending(box.store, NOW)] == ["Waterworks"]


def test_an_offer_about_a_bill_that_was_closed_before_is_taken_back_at_the_next_check_and_a_newer_one_isnt(box):
    box.bill(state="ended", closed="2026-12-14T07:00", by="an email from FitClub")
    _offer(box.store, NOW - timedelta(hours=10))
    _offer(box.store, NOW)
    bills.check(box.store, NOW, lambda t: True)
    assert len(suggestions.pending(box.store, NOW)) == 1


def test_a_yes_that_set_a_reminder_can_be_undone_straight_after(box):
    now = datetime.now()
    made = suggestions.add(box.store, "add_reminder", "Remind you? (yes / no)", {
        "when": (now + timedelta(days=2)).isoformat(timespec="minutes"), "text": "Pay the water bill"}, "k", now)
    said.heard("yes", now)
    suggestions.answer(box.store, made["id"], True)
    said.heard("actually undo that", datetime.now() + timedelta(seconds=1))
    [item] = box.sched.reminders()
    box.sched.cancel(item["id"], said="actually undo that")
    assert box.sched.reminders() == []


# the evening

def test_no_nudge_while_the_owner_is_writing(box):
    box.sched.mark_ran("checkin", datetime(2026, 12, 14, 20, 0))
    late = datetime(2026, 12, 14, 22, 0)
    assert brief.nudge(box.store, box.sched, late) == brief.NUDGE
    said.heard("where's my parcel?", datetime(2026, 12, 14, 20, 30))
    assert brief.nudge(box.store, box.sched, late) == brief.NUDGE  # an hour and a half ago, about something else
    said.heard("and the other one?", datetime(2026, 12, 14, 21, 40))
    assert brief.nudge(box.store, box.sched, late) is None


def test_newsletters_alone_are_no_message():
    assert jobs._personal("- 8 newsletters and updates (from A, B)") == ""
    assert jobs._personal("- Jo: Hi.\n- and 1 newsletter or update (from A)") == "- Jo: Hi."


def test_forgetting_a_stretch_takes_back_what_was_left_out_in_it(box):
    from black_box.forget import _since

    calendar.skip("Lunch", NOW.date(), now=NOW)
    calendar.leave_calendar_out("Sam", Config(), now=NOW + timedelta(hours=2))
    calendar.forget(NOW + timedelta(hours=1), _since)
    assert calendar.left_out(Config()) == [] and len(calendar._skips()) == 1


def test_a_bill_left_out_by_mistake_comes_back(box):
    box.bill()
    mentions.leave_out(box.store, "FitClub", now=NOW)
    assert bills.listed(box.store) == []
    assert mentions.leave_out(box.store, "fitclub", undo=True, now=NOW) == ["FitClub (unpaid)"]
    assert [b["company"] for b in bills.listed(box.store)] == ["FitClub"]
