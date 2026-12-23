"""The list `!help` shows in the chat fits a phone."""

from pathlib import Path

import black_box


def test_the_help_is_short_and_says_what_only_a_command_does():
    text = (Path(black_box.__file__).parent / "help.md").read_text(encoding="utf-8")
    # short enough to scan on a phone
    assert len(text) < 2000 and max(map(len, text.splitlines())) < 200
    assert "`!forget 10 minutes`" in text and "`!fresh`" not in text  # wrong-number's own list, right below, has that
