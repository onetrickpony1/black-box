"""A list has one line for each thing, however it was written before."""

import pytest

from black_box import lists
from black_box.store import FilingError, Store

OLD = """---
title: "shopping"
kind: "lists"
---
# shopping

## 2026-12-20

- milk
- eggs
- that nice cheese

## 2026-12-21

- ~~milk~~ (got it)
- [ ] Fix bike
bread, olive oil

## 2026-12-22

- [x] Fix bike: done at the shop
- Eggs
Ask at the counter for the good cheese.
"""


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    return store


def test_adding_ticking_off_and_showing(box):
    assert lists.change(box, "shopping", add=["milk", "eggs", "Milk"]) == "shopping: milk; eggs"
    assert lists.change(box, "Shopping list", done=["the milk"]) == "shopping: eggs"
    assert lists.change(box, "shopping", done=["milk"]) == "shopping: eggs"  # said twice
    assert lists.change(box, "shopping", add=["milk"]) == "shopping: eggs; milk"  # needed again
    assert (box.root / "lists/shopping.md").read_text().count("milk") == 1
    lists.change(box, "to do", add=["call bank"])
    assert lists.show(box) == "shopping: eggs; milk\nto do: call bank" and lists.show(box, "todo") == "to do: call bank"
    assert lists.change(box, "shopping", done=["everything"]) == "shopping: nothing left on it"


def test_an_emoji_on_its_own_is_an_item(box):
    lists.change(box, "shopping", add=["milk"])
    assert lists.change(box, "shopping", add=["🍕", "❤️", "🍕"]) == "shopping: milk; 🍕; ❤️"
    assert lists.change(box, "shopping", add=["???"]) == "shopping: milk; 🍕; ❤️; ???"
    assert lists.show(box, "shopping") == "shopping: milk; 🍕; ❤️; ???"
    assert lists.change(box, "shopping", done=["❤"]) == "shopping: milk; 🍕; ???"  # as another phone writes it
    assert lists.change(box, "shopping", done=["🍕"], remove=["???"]) == "shopping: milk"
    with pytest.raises(FilingError, match="isn't on shopping, which has: milk"):
        lists.change(box, "shopping", done=["🧀"])  # it doesn't tick off the only thing there is


def test_an_item_with_a_link_in_it_stays_on_the_list(box):
    lists.change(box, "to do", add=["ask about [[Sam]]"])
    assert lists.change(box, "to do", add=["call bank"]) == "to do: ask about [[Sam]]; call bank"
    assert lists.show(box) == "to do: ask about [[Sam]]; call bank"
    assert lists.change(box, "to do", done=["ask about Sam"]) == "to do: call bank"
    assert "- [x] ask about [[Sam]]" in (box.root / "lists/to-do.md").read_text()


def test_one_that_had_slipped_below_the_list_is_back_on_it_and_a_line_of_links_is_not(box):
    path = box.root / "lists" / "to-do.md"
    path.write_text("# to do\n\n- [ ] call bank\n- [ ]\n\n---\n\n- [ ] ask about [[Sam]]\n[[people/sam]] · [[things/bike]]\n")
    assert lists.show(box, "to do") == "to do: call bank; ask about [[Sam]]"
    lists.change(box, "to do", done=["call bank"])
    assert path.read_text().endswith("- [ ] ask about [[Sam]]\n- [x] call bank\n\n[[people/sam]] · [[things/bike]]\n")
    assert lists.note(box, "to do", "- book the ferry with [[Zoe]]", links=["people/sam"]) \
        == "to do: ask about [[Sam]]; book the ferry with [[Zoe]]"


def test_a_list_from_before_is_read_and_written_once_for_each_thing(box):
    path = box.root / "lists" / "shopping.md"
    path.write_text(OLD)
    assert lists.show(box, "shopping") == "shopping: eggs; that nice cheese; bread; olive oil"
    assert path.read_text() == OLD  # looking changes nothing
    lists.change(box, "shopping", done=["cheese"])
    text = path.read_text()
    assert text.count("milk") == 1 and text.casefold().count("eggs") == 1 and "- [x] that nice cheese" in text
    assert "- [x] Fix bike: done at the shop" in text and "Ask at the counter for the good cheese." in text


def test_a_doubtful_or_unknown_thing_is_asked_about_and_the_rest_is_done(box):
    lists.change(box, "shopping", add=["oat milk", "goat milk", "tea"])
    said = lists.change(box, "shopping", done=["milk", "tea", "bread"])
    assert said.startswith("shopping: oat milk; goat milk. Not done: ") and "ask which: oat milk; goat milk" in said
    assert "\"bread\" isn't on shopping" in said and "which has" not in said
    with pytest.raises(FilingError, match="oat milk; goat milk"):
        lists.change(box, "shopping", done=["milk"])
    with pytest.raises(FilingError, match="which has: oat milk"):
        lists.change(box, "shopping", done=["bread"])
    with pytest.raises(FilingError, match="There is: shopping"):
        lists.change(box, "films", done=["Alien"])
    assert "eggs" not in lists.show(box)


def test_a_note_for_a_list_lands_on_it(box):
    lists.change(box, "to do", add=["Book dentist"])
    assert lists.note(box, "todo", "- [x] Book dentist: Fri 15 Jan\n- call bank") == "to do: call bank"
    assert len(list((box.root / "lists").glob("*.md"))) == 1


def test_a_list_is_found_by_another_name_or_by_what_is_on_it(box):
    with pytest.raises(FilingError, match="there is none yet"):
        lists.change(box, "", done=["milk"])
    lists.change(box, "groceries", add=["milk", "eggs"])
    assert lists.change(box, "shopping list", add=["tea"]) == "groceries: milk; eggs; tea"
    lists.change(box, "films", add=["Alien"])
    assert lists.change(box, "movies to see", add=["Heat"]) == "films: Alien; Heat"
    assert lists.change(box, "", done=["the milk"]) == "groceries: eggs; tea"
    assert lists.change(box, "food", done=["eggs"]) == "groceries: tea"
    with pytest.raises(FilingError, match="say which list. There is: films, groceries"):
        lists.change(box, "", add=["soap"])
    with pytest.raises(FilingError, match="say which list"):
        lists.change(box, "", done=["everything"])
