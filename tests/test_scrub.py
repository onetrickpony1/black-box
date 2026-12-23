"""scrub re-redacts stored day records, keeps them valid JSON, and leaves the inbox alone."""

import json

from black_box.scrub import scrub
from black_box.store import Store


def test_scrub_redacts_stored_records_and_counts_the_inbox(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    day = store.root / "senses/browser/2026-12-01.jsonl"
    day.parent.mkdir(parents=True)
    old = {"time": "2026-12-01T10:00", "data": {"url": "https://a.com/?x=1&session=abc123"}}
    day.write_text(json.dumps(old) + "\n" + json.dumps({"time": "t", "data": {"url": "https://b.com"}}) + "\n")
    (store.root / "inbox/2026/12/01").mkdir(parents=True)
    (store.root / "inbox/2026/12/01/m.md").write_text("PASSWORD=hunter2\n")
    assert scrub(store) == (1, 1, 1)
    rows = [json.loads(line) for line in day.read_text().splitlines()]
    assert "abc123" not in rows[0]["data"]["url"] and rows[1]["data"]["url"] == "https://b.com"
    assert "hunter2" in (store.root / "inbox/2026/12/01/m.md").read_text()
    assert scrub(store)[:2] == (0, 0)


def test_scrub_keeps_records_with_unicode_line_separators_whole(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    day = store.root / "senses/browser/2026-12-01.jsonl"
    day.parent.mkdir(parents=True)
    rows = [{"data": {"title": "a b", "url": "https://a.com/?session=abc123"}}, {"data": {"title": "ok"}}]
    day.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
    scrub(store)
    back = [json.loads(line) for line in day.read_text().rstrip("\n").split("\n")]
    assert len(back) == 2 and back[0]["data"]["title"] == "a b" and "abc123" not in back[0]["data"]["url"]


def test_scrub_takes_out_a_password_that_an_older_redactor_kept_after_a_bold_label(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    day = store.root / "senses/chat/2026-12-01.jsonl"
    day.parent.mkdir(parents=True)
    texts = ["**Password:[redacted] hunter2x9", "**Password**: hunter2x9", "**Room:** 12"]
    day.write_text("".join(json.dumps({"text": t}) + "\n" for t in texts))
    assert scrub(store) == (1, 2, 0)
    assert [json.loads(line)["text"] for line in day.read_text().splitlines()] == [
        "**Password:** [redacted]", "**Password**: [redacted]", "**Room:** 12"]
    assert scrub(store) == (0, 0, 0)
