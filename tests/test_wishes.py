"""A wish about black-box itself is answered once, in one line of a morning brief."""

import asyncio
from datetime import datetime, timedelta

import pytest

from black_box import brief, cli, wishes
from black_box.mcp_server import build
from black_box.schedule import Schedule
from black_box.store import FilingError, Store

NOW = datetime(2026, 12, 23, 9, 0)
OLD = """---
title: wishes for black-box
kind: notes
created: 2026-12-19
---

# wishes for black-box

## 2026-12-19

- a chart of what I spend

## 2026-12-20

- less about parcels in the brief
"""


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "box")
    s.init()
    (s.root / "notes" / "wishes-for-black-box.md").write_text(OLD)
    return s


def morning(store, now=NOW, ok=True):
    notes = []
    text = brief.morning(store, Schedule(store), now, sent=notes)
    for note in notes if ok else []:
        note()
    return text


def test_an_untouched_file_says_nothing(store):
    assert "You asked" not in morning(store)
    assert [w["done"] for w in wishes.listed(store)] == [False, False]


def test_a_ticked_wish_is_said_once_the_brief_went_out(store):
    line = wishes.tick(store, 2, "for the brief to say less about parcels. It does now.")
    assert line == "You asked on 20 Dec for the brief to say less about parcels. It does now."
    assert "- [x] less about parcels in the brief => for the brief to say" in wishes.path(store).read_text()
    assert morning(store, ok=False).endswith("\n\n" + line)
    assert morning(store).endswith("\n\n" + line)
    assert "You asked" not in morning(store, NOW + timedelta(days=1))
    assert store._git("status", "--porcelain").stdout == ""


def test_one_a_brief_oldest_first(store):
    wishes.tick(store, 2)
    wishes.tick(store, 1, "It comes on the first of the month")
    assert morning(store).endswith('You asked on 19 Dec: "a chart of what I spend". It comes on the first of the month.')
    assert morning(store, NOW + timedelta(days=1)).endswith(
        'You asked on 20 Dec: "less about parcels in the brief". That is done now.')
    assert "You asked" not in morning(store, NOW + timedelta(days=2))


def test_ticked_by_hand_and_long_ago(store):
    file = wishes.path(store)
    file.write_text(OLD.replace("- a chart", "* [X] a chart").replace("- less", "- [ ] less"))
    assert "a chart of what I spend" in morning(store)
    file.write_text(OLD.replace("2026-12-20", "2026-01-02").replace("- less", "- [x] less"))
    assert "less about" not in morning(store, NOW + timedelta(days=1))
    file.write_bytes(b"\xff\xfe## 2026-99-99\n- [x] =>\n")
    morning(store)


def test_the_chats_pass_on_and_the_command(store, capsys):
    asyncio.run(build(store.root).call_tool("pass_on", {"wish": "shorter alerts"}))
    assert cli.main(["--data", str(store.root), "wishes"]) == 0
    assert "3. open  " in capsys.readouterr().out
    cli.main(["--data", str(store.root), "wishes", "3", "for shorter alerts.", "They are now."])
    assert capsys.readouterr().out.rstrip().endswith("for shorter alerts. They are now.")
    with pytest.raises(FilingError):
        wishes.tick(store, 9)
