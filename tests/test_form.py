"""Whether a page came back as it was (errand_runner/form.py): nothing lost in silence, and no false alarm."""

import pytest

from black_box.errand_runner.form import lost, same_date

URL = "http://x.test/book"


def box(label="", value="", kind="text", checked=False, **more):
    return {"type": kind, "label": label, "value": value, "checked": checked, **more}


def before(*boxes, lines=()):
    return {"url": URL, "boxes": list(boxes), "lines": list(lines)}


def after(*boxes, runs=(), url=URL):
    return {"url": url, "boxes": list(boxes), "runs": list(runs), "cut": False}


def test_a_form_that_came_back_is_fine():
    assert lost(before(box("Name", "Sam"), box("I agree", kind="checkbox", checked=True), lines=["Book a table"]),
                after(box("Name *", "Sam"), box("I agree", kind="checkbox", checked=True), runs=["Book a ", "table"])) == []


def test_what_is_empty_unticked_or_missing_is_named():
    was = before(box("Name", "Sam"), box("Phone", "99"), box("I agree", kind="checkbox", checked=True))
    assert lost(was, after(box("Name", "Sam"), box("Phone"), box("I agree", kind="checkbox"))) == ["Phone", "I agree"]
    assert lost(was, after(url="http://x.test/login"))[-1] == "the page itself (it opened at x.test/login instead)"
    assert lost(None, after()) and lost(was, None)


def test_a_value_in_another_box_isnt_the_same():
    assert lost(before(box("Adults", "2"), box("Children")), after(box("Adults"), box("Children", "2"))) == \
        ["Adults", "Children (was empty)"]


def test_yes_and_no_of_two_questions():
    def ask(kids, pets):
        return [box("Yes", kind="radio", checked=kids, group="Kids"), box("No", kind="radio", checked=not kids, group="Kids"),
                box("Yes", kind="radio", checked=pets, group="Pets"), box("No", kind="radio", checked=not pets, group="Pets")]
    assert lost(before(*ask(True, False)), after(*ask(True, False))) == []
    assert lost(before(*ask(True, False)), after(*ask(False, True))) == ["Yes (Kids)", "No (Pets)"]


def test_an_offer_that_ticks_itself_again():
    assert lost(before(box("Send me offers", kind="checkbox")), after(box("Send me offers", kind="checkbox", checked=True))) == \
        ["Send me offers (was not ticked)"]


def test_boxes_without_a_name_go_by_their_order():
    was = before(box(id="a", kind="checkbox"), box(id="b", kind="checkbox", checked=True))
    assert lost(was, after(box(kind="checkbox"), box(kind="checkbox", checked=True))) == []
    assert lost(was, after(box(kind="checkbox", checked=True), box(kind="checkbox"))) == ["a (was not ticked)", "b"]


def test_a_password_is_only_said_to_be_gone():
    said = lost(before(box("Password", kind="password", checked=True)), after(box("Password", kind="password")))
    assert said == ["Password (a password: only the owner types it)"]


@pytest.mark.parametrize("value, shown, same", [
    ("2027-03-14", "03 14 2027 ", True), ("2027-03-14", "14 03 2027 ", True), ("2027-03-14", "mm dd yyyy ", False),
    ("19:30", "07 30 PM ", True), ("19:30", "19 30 ", True), ("19:30", "07 30 AM ", False), ("00:05", "12 05 AM ", True),
    ("2027-03-14T09:15", "03 14 2027 09 15 AM ", True), ("2027-03-14T09:15", "03 14 2027 -- -- -- ", False)])
def test_dates_and_times(value, shown, same):
    assert same_date(value, shown) is same


def test_text_the_page_draws_itself():
    was = before(lines=["Haircut", "Beard trim", "Beard trim", "3", "Step 3 of 3"])
    assert lost(was, after(runs=["Haircut", "Beard trim", "Beard trim", "3", "Step 3 of 3"])) == []
    assert lost(was, after(runs=["Haircut", "Beard trim", "Pick one", "1", "Step 3 of 3"])) == \
        ['the text "Beard trim"', 'the text "3"']
    assert lost(before(lines=[f"Line number {i}" for i in range(20)]), after(runs=["Sign in"])) == \
        ["most of the page's text (it looks like another page or an earlier step now)"]
