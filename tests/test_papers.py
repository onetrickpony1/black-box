"""The right paper at the right moment: one that fits, checked, on time; else a line of text; never a wrong one."""

import json
import shutil
import subprocess
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import pytest
from test_mail import OWNER, World
from test_people import event
from tests_mail import mail as record

from black_box import brief, jobs, mail, mailreceipts, mentions, papers, suggestions, travel
from black_box.papers import file_sender  # before conftest.py puts a stand-in there
from black_box.schedule import Schedule

DAY = datetime(2027, 2, 6)
TICKET = "Example Band\nE-ticket, admit one\nSaturday 6 February 2027 20:30\nExample Hall\nOrder 7731"
SHOW = {"kind": "event", "title": "Example Band", "start": "2027-02-06T20:30", "end": "", "where": "Example Hall",
        "booking_ref": "7731"}
FLIGHT = {"kind": "flight", "flight": "KM100", "from": "MLA", "to": "FCO", "departs": "2027-02-06T11:00",
          "arrives": "2027-02-06T12:30", "from_tz": "Europe/Malta", "to_tz": "Europe/Rome", "booking_ref": "ABC123"}
STAY = {"kind": "stay", "place": "Example Inn", "city": "Rome", "tz": "Europe/Rome", "from": "2027-02-06",
        "to": "2027-02-09", "booking_ref": "HX55"}


def pdf(text, extra=b""):
    return b"%PDF-1.4\n" + extra + b"\nTEXT:" + text.encode() + b"\n%%EOF\n"


class Desk(World):
    """A mailbox with attachments, and a chat that takes files."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.files, self.down = [], False

    def email(self, facts, *attached, at=datetime(2027, 1, 3, 10), subject="Your tickets", sender="tickets@example.com",
              name="Example Hall", there=True, **extra):
        m = EmailMessage()
        mid = f"<m{len(self.boxes[OWNER].messages)}-{at:%m%d%H%M}@example.com>"
        m["From"], m["To"], m["Subject"], m["Message-ID"] = sender, OWNER, subject, mid
        m.set_content("Thank you.")
        for filename, data in attached:
            m.add_attachment(data, maintype="application", subtype="pdf", filename=filename)
        if there:
            self.boxes[OWNER].add(m.as_bytes(), when=at)
        return record(self.store, facts, at, sender=name, account=OWNER, message_id=mid, subject=subject,
                      **{"from": sender, **extra})

    def send_file(self, path, caption):
        if self.down:
            return False
        self.files.append((path.name, caption, path.read_bytes()))
        self.path = path
        return True

    def connect(self, account):
        if self.down:
            raise OSError("no network")
        return super().connect(account)

    def tick(self, now):
        return papers.tick(self.store, now, self.send, self.send_file, self.connect)

    def day(self, first, last, step=5):
        """Ticks through a stretch of time; returns when each thing went out."""
        out = []
        while first <= last:
            before = len(self.files) + len(self.sent)
            self.tick(first)
            if len(self.files) + len(self.sent) > before:
                out.append(first)
            first += timedelta(minutes=step)
        return out


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Malta"))
    monkeypatch.setattr(mailreceipts, "pdf_text", lambda data: data.partition(b"TEXT:")[2].rpartition(b"\n%%EOF")[0].decode())
    return Desk(tmp_path, monkeypatch)


def at(hour, minute=0, day=6):
    return datetime(2027, 2, day, hour, minute)


# the normal case

def test_a_ticket_arrives_two_hours_before_once_and_is_not_kept(desk):
    desk.email([SHOW], ("tickets_7731.pdf", pdf(TICKET)))
    assert desk.day(at(8), at(23)) == [at(18, 20)]
    [(name, caption, data)] = desk.files
    assert (name, caption) == ("ticket.pdf", "🎫 Example Band tonight 20:30, Example Hall. Your ticket.")
    assert data == pdf(TICKET) and not desk.path.exists() and desk.sent == []
    assert not any(verb in ("SELECT", "UID STORE") for verb, _ in desk.log)
    assert "Example" not in (papers.config_dir() / papers.STATE).read_text()


def test_the_evening_before_when_it_begins_early(desk):
    desk.email([{**SHOW, "title": "Example Museum", "start": "2027-02-06T08:30"}],
               ("ticket.pdf", pdf(TICKET.replace("Example Band", "Example Museum"))))
    assert desk.day(at(15, day=5), at(9)) == [at(19, 50, day=5)]
    assert desk.files[0][1].startswith("🎫 Example Museum tomorrow 08:30, Example Hall.")


def test_right_after_the_owners_own_reminder(desk):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    Schedule(desk.store).remind("2027-02-06T17:00", "Example Band at 20:30, Example Hall", now=at(9))
    assert desk.day(at(8), at(23)) == [at(17)]
    assert desk.files[0][1] == "🎫 Your ticket."


def test_on_the_owners_clock(desk, monkeypatch):
    monkeypatch.setattr(travel, "owner_zone", lambda root, now=None: ZoneInfo("America/New_York"))
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    assert desk.day(at(12), at(3, day=7)) == [at(0, 20, day=7)]  # 18:20 in New York
    assert "tonight 20:30" in desk.files[0][1]


# never a wrong one

def test_several_that_fit_are_never_chosen_between(desk):
    desk.email([SHOW], ("a.pdf", pdf(TICKET + "\nseat 1")), ("b.pdf", pdf(TICKET + "\nseat 2")))
    assert desk.day(at(8), at(23)) == [at(18, 30)]
    assert desk.files == [] and desk.sent == [
        "🎫 Example Band tonight 20:30, Example Hall. Reference 7731. There's more than one ticket, so look in the email "
        "from Example Hall of 3 Jan."]


def test_the_same_ticket_mailed_twice_is_one(desk):
    desk.email([SHOW], ("a.pdf", pdf(TICKET)))
    desk.email([SHOW], ("b.pdf", pdf(TICKET, b"made again")), at=datetime(2027, 2, 1, 9))
    desk.day(at(18), at(19))
    assert len(desk.files) == 1


@pytest.mark.parametrize("name, data", [
    ("ticket.pdf", pdf(TICKET.replace("6 February", "7 February"))),
    ("ticket.pdf", pdf(TICKET.replace("2027", "2026"))),
    ("ticket.pdf", pdf(TICKET.replace("7731", "9999").replace("Example Band", "Other Act"))),
    ("invoice.pdf", pdf("Invoice\n" + TICKET)), ("terms.pdf", pdf("Terms and conditions " + TICKET)),
    ("map.pdf", pdf("Example Band, Example Hall, Saturday 6 February 2027. How to get there."))])
def test_a_file_that_isnt_it_is_never_sent(desk, name, data):
    desk.email([SHOW], (name, data))
    assert desk.day(at(18), at(20)) == [] and desk.files == []


@pytest.mark.parametrize("data", [b"MZ\x90 not a pdf", pdf(TICKET)[:-8], pdf(TICKET, b"/JavaScript (x)"), pdf("")])
def test_a_ticket_that_cant_be_checked_is_only_pointed_at(desk, data):
    desk.email([SHOW], ("ticket.pdf", data))
    desk.day(at(18), at(19))
    assert desk.files == [] and desk.sent == [
        "🎫 Example Band tonight 20:30, Example Hall. Reference 7731. I couldn't get the ticket itself: it's in the email "
        "from Example Hall of 3 Jan."]


def test_nothing_from_a_forged_or_junk_email(desk):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)), forged=True)
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)), labels=["\\Spam"], there=True)
    assert desk.day(at(18), at(20)) == []


@pytest.mark.parametrize("subject", ["Example Band is cancelled", "Refund for order 7731"])
def test_nothing_for_what_is_off(desk, subject):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    desk.email([], at=datetime(2027, 2, 1, 9), subject=subject)
    assert desk.day(at(18), at(20)) == []


@pytest.mark.parametrize("subject", [
    "Example Inn confirmed: free cancellation until 4 February", "Your non-refundable booking at Example Inn",
    "Example Inn: cancel for free until 4 February", "Example Inn: gratis annuleren tot 4 februari",
    "Example Inn confirmed, fully refundable", "Example Inn, cancellation policy and your booking",
    "Example Inn confirmed: cancel before 4 February"])  # nothing to know that one by but the summary
def test_the_terms_of_a_booking_call_nothing_off(desk, subject):
    desk.email([STAY], ("booking.pdf", pdf("Booking confirmation HX55 Example Inn 6 February 2027")), subject=subject,
               summary="Example Inn confirms your stay, with free cancellation until 4 February.")
    assert desk.day(at(13, 30), at(16)) == [at(13, 50)] and len(desk.files) == 1


def test_a_later_reminder_of_the_terms_calls_nothing_off(desk):
    desk.email([STAY], ("booking.pdf", pdf("Booking confirmation HX55 Example Inn 6 February 2027")))
    desk.email([], at=datetime(2027, 2, 1, 9), subject="HX55: free cancellation ends tomorrow")
    assert desk.day(at(13, 30), at(16)) == [at(13, 50)]


@pytest.mark.parametrize("subject, more", [
    ("Your booking at Example Inn is cancelled", {"summary": "Example Inn has cancelled your stay."}),
    ("Example Inn cancelled", {}), ("Your free cancellation is confirmed: Example Inn", {}),
    ("Example Inn: booking cancelled free of charge", {"summary": "Your stay was cancelled for free."})])
@pytest.mark.parametrize("alone", [True, False])
def test_a_stay_that_is_cancelled_sends_nothing(desk, subject, more, alone):
    if not alone:
        desk.email([STAY], ("booking.pdf", pdf("Booking confirmation HX55 Example Inn 6 February 2027")))
    desk.email([STAY] if alone else [], ("booking.pdf", pdf("Booking confirmation HX55 Example Inn 6 February 2027")),
               at=datetime(2027, 2, 1, 9), subject=subject, **more)
    assert desk.day(at(13, 30), at(16)) == []


def test_moved_to_another_day(desk):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    desk.email([{**SHOW, "start": "2027-02-08T20:30"}], ("ticket.pdf", pdf(TICKET.replace("Saturday 6", "Monday 8"))),
               at=datetime(2027, 2, 1, 9), subject="Your tickets")
    assert desk.day(at(8), at(23, day=8), step=10) == [at(18, 20, day=8)]


def test_no_file_and_no_ticket_word_stays_quiet(desk):
    desk.email([{**SHOW, "title": "Dentist", "booking_ref": ""}], subject="Your appointment")
    assert desk.day(at(8), at(23)) == [] and desk.sent == []


# when it can't be fetched

def test_a_failed_fetch_is_tried_again_and_then_the_reference_goes_out_on_time(desk):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    desk.connect = lambda account: (_ for _ in ()).throw(OSError("no network"))
    assert desk.day(at(18), at(20), step=1) == [at(18, 30)]
    assert desk.sent[0].startswith("🎫 Example Band tonight 20:30, Example Hall. Reference 7731. I couldn't get the ticket "
                                   "itself: it's in the email from Example Hall of 3 Jan.")


def test_a_connection_that_comes_back_in_time_still_sends_the_file(desk):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    desk.down = True
    assert desk.day(at(18), at(18, 25), step=1) == []
    desk.down = False
    desk.tick(at(18, 26))
    assert len(desk.files) == 1 and desk.sent == []


def test_a_ticket_that_comes_by_mail_later_is_still_sent(desk):
    desk.email([SHOW], subject="Your order")
    assert desk.day(at(18), at(19)) == []
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)), at=at(19, 1))
    desk.tick(at(19, 2))
    assert len(desk.files) == 1


# flights and stays

BOOKING = "Booking confirmation\nABC123\nFlight KM 100\n06FEB 2027 11:00 Malta - Rome"
PASS = "Boarding pass\nKM100 6 Feb 2027 seat 12A\nABC123"


def test_a_flight_booking_after_the_check_in_message_and_the_pass_before_it(desk):
    desk.email([FLIGHT], ("booking.pdf", pdf(BOOKING)), subject="Booking ABC123", name="Example Air")
    (papers.config_dir() / "travel.json").write_text(
        json.dumps({"done": {"KM100 2027-02-06": {"checkin": "2027-02-05T11:00"}}}))
    assert desk.day(at(10, day=5), at(13, day=5)) == [at(11, day=5)]
    assert desk.files[0][:2] == ("booking.pdf", "✈️ Your booking for KM100.")
    desk.email([], ("pass.pdf", pdf(PASS)), at=at(12, day=5), subject="Boarding pass KM100", name="Example Air")
    assert desk.day(at(20, day=5), at(11)) == [at(7, 50)]
    assert desk.files[1][:2] == ("boarding-pass.pdf", "✈️ KM100 departs 11:00. Your boarding pass.")
    assert desk.sent == []


def test_an_early_flights_pass_the_evening_before(desk):
    early = {**FLIGHT, "departs": "2027-02-06T06:30", "arrives": "2027-02-06T08:00"}
    desk.email([early], ("pass.pdf", pdf(PASS)), subject="Boarding pass KM100")
    assert desk.day(at(15, day=5), at(6)) == [at(19, 50, day=5)]
    assert desk.files[0][1] == "✈️ KM100 departs Sat 06:30. Your boarding pass."


def test_a_stay_at_two_or_on_landing(desk):
    text = "Example Inn\nBooking confirmation HX55\nCheck-in 6 February 2027, check-out 9 February 2027"
    desk.email([STAY], ("booking.pdf", pdf(text)), subject="Your stay", name="Example Inn")
    assert desk.day(at(9), at(23)) == [at(13, 50)]
    assert desk.files[0][1] == "🏨 Example Inn, from today. Booking HX55. Your booking."


def test_nothing_on_the_old_day_of_a_flight_or_stay_that_was_moved(desk):
    old = pdf("Example Inn\nBooking HX55\nArrival Saturday 6 February 2027")
    desk.email([STAY, FLIGHT], ("booking.pdf", old), subject="Your booking")
    assert [p.key for p in papers.due(desk.store, at(14))] == ["example inn 2027-02-06"]
    desk.email([{**STAY, "from": "2027-02-08", "to": "2027-02-11"},
                {**FLIGHT, "departs": "2027-02-08T11:00", "arrives": "2027-02-08T12:30"}],
               at=datetime(2027, 1, 9, 10), subject="Your booking was changed")
    assert desk.day(at(4), at(23)) == []
    assert [p.key for p in papers.due(desk.store, at(14, day=8))] == ["example inn 2027-02-08"]


def test_a_stay_waits_for_a_later_landing(desk):
    text = "Example Inn\nBooking confirmation HX55\nCheck-in 6 February 2027"
    desk.email([STAY], ("booking.pdf", pdf(text)), subject="Your stay", name="Example Inn")
    desk.email([{**FLIGHT, "departs": "2027-02-06T17:00", "arrives": "2027-02-06T18:30"}], subject="Flight")
    assert desk.day(at(9), at(23)) == [at(18, 20)]


def test_a_document_the_owner_filed_themselves(desk):
    source = desk.store.root.parent / "scan.pdf"
    source.write_bytes(pdf(""))
    desk.store.file_doc(str(source), "other", "Example Band ticket", note="Concert on 6 Feb 2027.")
    desk.email([SHOW], subject="Your order")
    desk.day(at(18), at(19))
    assert len(desk.files) == 1


# tables, reminders and the brief

def test_a_table_gets_its_reference_in_the_brief_and_no_message(desk, monkeypatch):
    table = {**SHOW, "title": "Table for two at Example Bistro", "start": "2027-02-06T19:30", "where": "",
             "booking_ref": "T-481"}
    desk.email([table], ("booking.pdf", pdf(TICKET)), subject="Table booked")
    assert desk.day(at(8), at(23)) == []
    monkeypatch.setattr(brief, "_calendar", lambda day, end=None: [
        event("Table for two at Example Bistro", "2027-02-06T19:30")])
    assert "Example Bistro, reference T-481" in brief.morning(desk.store, Schedule(desk.store), at(9))


def test_a_reminder_and_a_calendar_event_carry_the_reference():
    data = {"title": "Example Band", "start": "2027-02-06T20:30", "end": "", "where": "", "from": "Example Hall", "ref": "7731"}
    assert "Reference: 7731" in suggestions.calendar_event(data)["description"]
    assert suggestions._event_reminder(data, at(9))["text"] == "Example Band at 20:30, reference 7731"


def test_an_older_record_without_a_reference_works(desk):
    old = {k: v for k, v in SHOW.items() if k != "booking_ref"}
    desk.email([old], ("ticket.pdf", pdf(TICKET)))
    desk.day(at(18), at(19))
    assert len(desk.files) == 1


# the switch, the tick and the sender

def test_stop_sending_me_tickets(desk):
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    mentions.leave_out(desk.store, "tickets and boarding passes", now=at(9))
    assert desk.day(at(18), at(20)) == []


def test_a_broken_state_file_and_an_empty_folder(desk):
    papers.config_dir().mkdir(parents=True, exist_ok=True)
    (papers.config_dir() / papers.STATE).write_text("[broken")
    assert desk.tick(at(18, 30)) == []


def test_the_minute_tick_never_sends_a_real_file_with_a_send_of_its_own(desk, monkeypatch):
    monkeypatch.setattr(papers, "file_sender", lambda chat="": pytest.fail("no real sender here"))
    desk.email([SHOW], ("ticket.pdf", pdf(TICKET)))
    sent = []
    jobs.tick(desk.store.root, at(18, 30), send=lambda text, **kw: sent.append(text) or True, connect=desk.connect)
    assert any("Reference 7731" in s for s in sent)


def test_the_file_goes_through_wrong_number(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(papers.subprocess, "run", lambda args, **kw: seen.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    assert file_sender()(tmp_path / "ticket.pdf", "🎫 Yours.")
    assert seen[0][1:] == ["send", str(tmp_path / "ticket.pdf"), "--chat", "black-box", "--caption", "🎫 Yours."]


@pytest.mark.parametrize("text", ["2027-02-06", "06/02/2027", "6-2-27", "Sat 6 Feb", "6 February 2027", "February 6th, 2027",
                                  "06FEB27", "06 FEB", "zaterdag 6 februari 2027", "6 febbraio 2027", "le 6 février 2027",
                                  "6. Februar 2027"])
def test_the_day_is_found_however_it_is_written(text):
    assert papers.dated(date(2027, 2, 6), f"Valid on {text} only")


@pytest.mark.parametrize("text", ["16 February 2027", "6 February 2026", "2026-02-06", "6 March 2027", "26/02/2027",
                                  "February 16", "20:06 February"])
def test_another_day_is_not_it(text):
    assert not papers.dated(date(2027, 2, 6), f"Valid on {text} only")


def test_a_reference_is_a_word_of_its_own():
    assert papers._has("KM100", "Flight KM 100 to Rome") and papers._has("KM100", "KM0100")
    assert not papers._has("KM100", "KM1002") and not papers._has("7731", "order 877310") and not papers._has("12", "12")
    assert mail.clean_facts([SHOW])[0]["booking_ref"] == "7731"


@pytest.mark.skipif(not shutil.which("pdftotext"), reason="pdftotext isn't on this computer")
def test_a_real_pdf_is_read_and_sent(tmp_path, monkeypatch):
    monkeypatch.setattr(travel, "pc_zone", lambda: ZoneInfo("Europe/Malta"))
    desk = Desk(tmp_path, monkeypatch)  # with the real pdf_text
    words = " T* ".join(f"({line}) Tj" for line in TICKET.splitlines()).encode()
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 400]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             b"<</Length %d>>\nstream\nBT /F1 12 Tf 14 TL 20 300 Td %s ET\n/JS \nendstream" % (len(words) + 42, words),
             b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    data, places = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        places.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (n, part)
    start = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in places)
    data += b"trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % start
    desk.email([SHOW], ("ticket.pdf", data))
    desk.day(at(18), at(19))
    assert [f[0] for f in desk.files] == ["ticket.pdf"]
