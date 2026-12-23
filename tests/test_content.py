"""What the owner reads on the phone: each fact said once, in the right words, and Markdown that renders as meant."""

import json
from datetime import datetime, timedelta

import pytest

from black_box import brief, mail
from black_box.schedule import Schedule
from black_box.store import Store

NOW = datetime(2026, 12, 21, 9, 0)  # a Monday


@pytest.fixture
def sched(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return Schedule(store, ran_path=tmp_path / "tick.json")


_n = [0]


def record(store, at, sender, subject, **extra):
    """Files a mail record as the mail poll would have."""
    _n[0] += 1
    r = {"id": f"c{_n[0]:04d}", "time": at.isoformat(timespec="seconds"), "account": "me@example.com",
         "to": "me", "from": "x@example.com", "from_name": sender, "subject": subject, "bulk": False,
         "seen": at.isoformat(timespec="seconds"), **extra}
    path = store.root / "mail" / f"{at:%Y}" / f"{at:%m}" / f"{at:%d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(r) + "\n")
    return r


def _sections_start_after_a_blank_line(text):
    lines = text.split("\n")
    return all(lines[i - 1] == "" for i, line in enumerate(lines) if i and line.startswith("**"))


def test_each_part_of_the_brief_starts_its_own_block_so_headings_dont_join_the_list_above(sched, tmp_path):
    store = sched.store
    pdf = tmp_path / "bill.pdf"
    pdf.write_bytes(b"%PDF")
    store.file_doc(str(pdf), "bills", "Water bill", due="2026-12-30")
    sched.remind("2026-12-21T15:00", "Call the bank", now=NOW - timedelta(days=1))
    text = brief.morning(store, sched, NOW, mail="- Bob: Photos.", waiting="- Jane: Interview (asked Sat)")
    assert "**Coming up**" in text and "**Mail**" in text
    assert _sections_start_after_a_blank_line(text)


def test_the_newsletter_count_is_a_list_item_of_its_own(sched):
    store = sched.store
    record(store, NOW - timedelta(hours=2), "Bob", "Photos", summary="Bob sent photos.")
    record(store, NOW - timedelta(hours=1), "Medium", "Weekly", bulk=True)
    lines, _ = mail.digest(store, NOW)
    assert lines.split("\n")[-1] == "- and 1 newsletter or update (from Medium)"


def _luke(store, birthday="12-21"):
    (store.root / "people").mkdir(exist_ok=True)
    (store.root / "people" / "luke.md").write_text(
        f'---\ntitle: Luke\nbirthday: "{birthday}"\n---\n# Luke\n\n## 2026-12-03\n\nLuke started a new job.\n')


def test_seeing_someone_on_their_birthday_says_the_birthday_once(sched, monkeypatch):
    _luke(sched.store)
    dinner = {"start": "2026-12-21T19:30", "end": "2026-12-21T22:00", "all_day": False, "title": "Dinner with Luke",
              "where": "", "description": ""}
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: [dinner])
    text = brief.morning(sched.store, sched, NOW)
    assert text.count("birthday") == 1, text
    assert "You're seeing Luke today: started a new job (3 Dec)." in text


def test_a_birthday_reminder_isnt_sent_beside_a_brief_that_says_it(sched):
    from black_box import people

    _luke(sched.store)
    people.set_birthday(sched.store, sched, "Luke", "12-21", now=datetime(2026, 12, 1, 10))
    sent = []
    send = lambda text, voice=False: sent.append(text) or True
    sched.tick(send, {"brief": lambda at: brief.morning(sched.store, sched, NOW)}, now=NOW)
    sched.tick(send, {}, now=NOW + timedelta(minutes=1))  # once the brief has gone out, the reminder moves on
    assert sum("Luke's birthday" in t for t in sent) == 1, sent
    assert [r for r in sched.reminders() if r.get("person")][0]["when"].startswith("2027-12-21")


def test_the_birthday_reminder_still_goes_when_there_is_no_brief_that_day(sched):
    from black_box import people

    _luke(sched.store)
    people.set_birthday(sched.store, sched, "Luke", "12-21", now=datetime(2026, 12, 1, 10))
    sched.set_job("brief", off=True)
    sent = []
    sched.tick(lambda text, voice=False: sent.append(text) or True, {}, now=NOW)
    assert sent == ["⏰ 🎂 Luke's birthday today"]


def test_a_birthday_reminder_waits_for_a_later_brief_rather_than_going_first(sched):
    from black_box import people

    _luke(sched.store)
    people.set_birthday(sched.store, sched, "Luke", "12-21", now=datetime(2026, 12, 1, 10))
    sched.set_job("brief", at="10:00")
    sent = []
    send = lambda text, voice=False: sent.append(text) or True
    jobs = {"brief": lambda at: brief.morning(sched.store, sched, at)}
    sched.tick(send, jobs, now=NOW)
    assert sent == []
    sched.tick(send, jobs, now=NOW.replace(hour=10))
    assert sent == ["Good morning. Luke's birthday."]


def test_mail_in_the_brief_isnt_listed_again_as_waiting_for_an_answer(sched):
    from black_box import jobs

    store = sched.store
    record(store, NOW - timedelta(hours=12), "Mark Borg", "Flat viewing", summary="Mark asks if Saturday suits.",
           thread="222", facts=[{"kind": "reply_needed", "by": ""}])
    record(store, NOW - timedelta(days=3), "Prof Camilleri", "Thesis draft", thread="333",
           facts=[{"kind": "reply_needed", "by": ""}])
    mail.mark_reported(["c%04d" % _n[0]], NOW - timedelta(days=3))  # the professor's was in an earlier digest
    sent = []
    jobs.tick(store.root, now=NOW, send=lambda text, voice=False: sent.append(text) or True)
    text = next(t for t in sent if t.startswith("Good morning"))
    assert text.count("Mark Borg") == 1, text
    assert "**Waiting for your answer**\n- Prof Camilleri: Thesis draft" in text


def test_the_brief_puts_what_is_most_pressing_first_and_what_is_due_today_under_today(sched, tmp_path, monkeypatch):
    from black_box import travel

    store = sched.store
    pdf = tmp_path / "bill.pdf"
    pdf.write_bytes(b"%PDF")
    store.file_doc(str(pdf), "bills", "Electricity bill", due="2026-12-21")
    store.file_doc(str(pdf), "bills", "Water bill", due="2026-12-30")
    sched.remind("2026-12-21T15:00", "Call the bank", now=NOW - timedelta(days=1))
    monkeypatch.setattr(travel, "travel_day", lambda root, today, now: (["✈️ FR1234 MLA to STN, departs 18:30"], []))
    text = brief.morning(store, sched, NOW, mail="- Bob: Photos.", waiting="- Jane: Interview (asked Sat)")
    assert text.startswith("Good morning. FR1234 MLA to STN 18:30 · Electricity bill due · Call the bank 15:00.\n")
    order = [text.index(h) for h in ("**Travel**", "**Coming up**", "**Waiting for your answer**", "**Mail**")]
    assert order == sorted(order), text
    assert text.count("Electricity") == text.count("Call the bank") == 1  # said in the first line: not again below


def test_a_deadline_in_mail_reads_as_a_day_not_an_iso_date(sched):
    r = record(sched.store, NOW - timedelta(hours=1), "Jane Doe", "Interview", summary="Jane asks you to confirm.",
               important=True, deadline="2026-12-23")
    assert mail.push_text(r).endswith("Jane Doe asks you to confirm (by Wed 23 Dec).")
    lines, _ = mail.digest(sched.store, NOW)
    assert "(by Wed 23 Dec)" in lines and "2026-12-23" not in lines
    assert mail.push_text({**r, "deadline": "2026-12-23T17:00"}).endswith("(by Wed 23 Dec 17:00).")
    assert mail.push_text({**r, "deadline": "end of the month"}).endswith("(end of the month).")


def test_asked_and_answer_by_days_cant_be_mistaken_for_each_other(sched):
    asked = record(sched.store, NOW - timedelta(days=3), "Prof", "Thesis draft", thread="333",
                   facts=[{"kind": "reply_needed", "by": "2026-12-25"}])
    # asked on Friday 18th, wanted by Friday 25th: both used to read "Fri"
    assert mail.followup_text({**asked, "reply_by": "2026-12-25"}, NOW) == \
        "📧 Prof is still waiting for your answer: Thesis draft (asked Fri 18 Dec, by Fri)"
    assert mail.waiting_lines(sched.store, NOW) == "- Prof: Thesis draft (asked Fri 18 Dec, by Fri)"
    late = {**asked, "time": (NOW - timedelta(days=1)).isoformat(), "reply_by": "2026-12-21"}
    assert mail.followup_text(late, NOW) == \
        "📧 Prof is still waiting for your answer: Thesis draft (asked yesterday, by today)"


def test_days_of_the_month_have_no_leading_zero(sched, tmp_path):
    pdf = tmp_path / "bill.pdf"
    pdf.write_bytes(b"%PDF")
    sched.store.file_doc(str(pdf), "bills", "Gas bill", due="2027-01-05")
    text = brief.morning(sched.store, sched, datetime(2027, 1, 1, 9, 0))
    assert text.startswith("Good morning. Nothing on today.") and "- Tue 5 Jan: Gas bill due" in text
    digest = brief.digest(sched.store, datetime(2027, 1, 3, 18, 0))
    assert digest.startswith("Your week: nothing spent that I know of.") and "- Tue 5 Jan: Gas bill due" in digest


def test_away_the_brief_gives_calendar_times_where_the_owner_is(sched, monkeypatch):
    from zoneinfo import ZoneInfo

    from black_box import travel

    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Malta"))
    travel.set_location(sched.store, "Tokyo", now=datetime(2026, 12, 20, 12, 0))
    # the calendar gives times on the computer's clock: 02:00 in Malta is 10:00 in Tokyo, and 17:00 the day before
    # in Malta is 01:00 today in Tokyo, which is over by now
    events = [{"start": "2026-12-21T02:00", "end": "2026-12-21T03:00", "all_day": False, "title": "Meeting",
               "where": "", "description": ""},
              {"start": "2026-12-20T17:00", "end": "2026-12-20T17:30", "all_day": False, "title": "Late call",
               "where": "", "description": ""}]
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: [
        e for e in events if brief.calendar._overlaps(e, day, end or day)])
    text = brief.morning(sched.store, sched, datetime(2026, 12, 21, 1, 0))  # 09:00 in Tokyo
    assert text == "Good morning (Tokyo time). Meeting 10:00."


def test_the_house_report_and_the_digest_count_in_words(sched, healthy_computer, monkeypatch):
    from black_box import caretaker, errands

    monkeypatch.setattr(healthy_computer, "uptime", lambda: 86400 + 2 * 3600)
    report = caretaker.house_report(sched.store, sched, datetime(2026, 12, 27, 18, 0))
    assert "- The computer has been on for 1 day\n" in report
    errands._save(sched.store.root / errands.SUBSCRIPTIONS, {"subscriptions": [
        {"merchant": "Netflix", "key": "netflix", "amount": 12.99, "currency": "EUR", "period": "monthly",
         "last_charged": "2026-12-10", "renews": "", "trial_ends": "", "since": "2026-10-10", "told": [], "tell": {}}]})
    assert "- Subscriptions: EUR 12.99 a month (1 subscription)" in brief.digest(sched.store, datetime(2026, 12, 27, 18))


def test_an_offer_about_today_or_tomorrow_says_so(sched):
    from black_box import suggestions

    mail_record = {"id": "x1", "from_name": "Ta' Kris"}
    event = {"kind": "event", "title": "Table for two", "start": "2026-12-21T20:00", "end": "", "where": "",
             "mail": mail_record}
    deadline = {"kind": "deadline", "what": "Pay the deposit", "due": "2026-12-22", "mail": mail_record}
    made = [suggestions._event(sched.store, event, "Ta' Kris", NOW),
            suggestions._deadline(sched.store, deadline, "Ta' Kris", NOW)]
    assert made[0]["text"] == "📅 Table for two confirmed for today 20:00. Add it to your calendar? (yes / no)"
    assert made[1]["text"] == ("📌 Pay the deposit: due tomorrow (Ta' Kris). Remind you today 18:00? (yes / no)")


def test_the_digest_counts_receipts_per_currency(sched, tmp_path):
    img = tmp_path / "r.jpg"
    img.write_bytes(b"x")
    store = sched.store
    store.file_receipt(str(img), "Lidl", "2026-12-21", 20, category="groceries")
    store.file_receipt(str(img), "Tesco", "2026-12-22", 12.5, currency="GBP", category="groceries")
    store.file_receipt(str(img), "Pret", "2026-12-23", 7.5, currency="GBP", category="eating out")
    text = brief.digest(store, datetime(2026, 12, 27, 18, 0))
    assert text == ("Your week: EUR 20.00 and GBP 20.00 spent.\n\n- EUR: groceries 20.00 (1 receipt)\n"
                    "- GBP: groceries 12.50, eating out 7.50 (2 receipts)")
