"""Filing puts things where they belong, never overwrites, commits every change, and search finds it."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import pytest

from black_box.cli import main
from black_box.index import Index
from black_box.mcp_server import build
from black_box.store import FilingError, Store, read_front_matter, slug


@pytest.fixture
def box(tmp_path):
    store = Store(tmp_path / "BlackBox")
    store.init()
    return store


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "IMG_0001.JPG"
    path.write_bytes(b"\xff\xd8 not really a jpeg")
    return path


def log(store):
    out = subprocess.run(["git", "log", "--format=%s"], cwd=store.root, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def test_init_makes_the_skeleton_once_and_never_touches_your_edits(box):
    for name in ("inbox", "journal", "receipts", "docs", "people", "things", "lists", "notes"):
        assert (box.root / name).is_dir()
    assert "keep" in (box.root / "AGENTS.md").read_text()
    server = json.loads((box.root / ".mcp.json").read_text())["mcpServers"]["black-box"]
    assert server["args"][-1] == "mcp" and str(box.root) in server["args"]
    assert log(box) == ["Set up black-box"]
    (box.root / "AGENTS.md").write_text("mine")
    assert box.init() == []
    assert (box.root / "AGENTS.md").read_text() == "mine"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such modes")
def test_a_folder_that_was_there_and_the_files_kept_in_it_are_yours_only(tmp_path, photo, capsys):
    root = tmp_path / "restored"
    root.mkdir()
    root.chmod(0o755)
    photo.chmod(0o444)
    assert main(["--data", str(root), "init"]) == 0
    assert root.stat().st_mode & 0o777 == 0o700
    os.umask(0o022)  # as a new command starts
    assert main(["--data", str(root), "search", "x"]) == 0
    box = Store(root)
    kept = [box.keep([str(photo)])[0].path, box.file_doc(str(photo), "other", "Plan").path]
    kept += [box.file_receipt(str(photo), "Corner Cafe", "2026-12-12", 4.5).path, "receipts/receipts.csv", ".index.db"]
    kept += [k.replace(".md", ".jpg") for k in kept[1:3]]
    (tmp_path / "invoice.pdf").write_text("%PDF")
    (tmp_path / "invoice.pdf").chmod(0o644)
    box.attach(kept[2], str(tmp_path / "invoice.pdf"))
    for path in (*kept, kept[2].replace(".md", ".pdf")):
        assert (root / path).stat().st_mode & 0o777 == 0o600, path


def test_your_own_git_settings_dont_reach_the_data_folder(tmp_path, photo):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
    (hooks / "pre-commit").chmod(0o755)
    (tmp_path / "home/ignored").write_text("*.jpg\n")
    (tmp_path / "home/.gitconfig").write_text(
        f"[core]\n\texcludesFile = {tmp_path}/home/ignored\n\thooksPath = {hooks}\n\tautocrlf = input\n"
        "\tsafecrlf = true\n[commit]\n\tgpgsign = true\n[user]\n\tsigningkey = nobody\n[color]\n\tui = always\n")
    box = Store(tmp_path / "box")
    box.init()
    path = box.file_receipt(str(photo), "Corner Cafe", "2026-12-12", 4.5).path
    (box.root / "notes/windows.md").write_bytes(b"one\r\ntwo\r\n")
    box.commit("by hand")
    assert path.replace(".md", ".jpg") in box._git("ls-files").stdout
    assert box._git("log", "-1", "--format=%s").stdout == "by hand\n"
    box.forget(path)
    box.unforget(path)
    assert (box.root / path).with_suffix(".jpg").read_bytes() == photo.read_bytes()


def test_keep_copies_into_the_inbox_by_date_and_never_overwrites(box, photo):
    when = datetime(2026, 12, 12, 21, 15, 3)
    first = box.keep([str(photo)], "save this receipt", when=when)
    again = box.keep([str(photo)], when=when)
    assert [k.path for k in first] == ["inbox/2026/12/12/211503-message.md", "inbox/2026/12/12/211503-IMG_0001.JPG"]
    assert again[0].path == "inbox/2026/12/12/211503-IMG_0001-2.JPG"
    assert (box.root / first[1].path).read_bytes() == photo.read_bytes()
    assert "save this receipt" in (box.root / first[0].path).read_text()
    with pytest.raises(FilingError):
        box.keep([], "  ")


@pytest.mark.skipif(sys.platform == "darwin", reason="a Mac takes only names that are UTF-8")
def test_a_name_that_isnt_utf8_is_kept_under_one_that_is(box, tmp_path):
    odd = tmp_path / os.fsdecode(b"r\xe9sum\xe9.pdf")
    odd.write_bytes(b"%PDF")
    kept = box.keep([str(odd)])[0]
    assert kept.path.endswith("-r_sum_.pdf") and kept.summary == "r_sum_.pdf" and (box.root / kept.path).is_file()
    assert box.keep_once([str(odd)]) == [kept]


@pytest.mark.parametrize("name, kept", [
    ("书" * 83 + ".pdf", "书" * 65 + ".pdf"),
    ("a" * 230 + ".tar.gz", "a" * 197 + ".gz"),
    ("1. " + "ż" * 120, "1. " + "ż" * 98),
    ("Invoice 12.pdf", "Invoice 12.pdf")], ids=["chinese", "two dots", "no extension", "short"])
def test_a_long_name_is_shortened_and_keeps_its_extension(box, tmp_path, name, kept):
    when = datetime(2026, 12, 12, 21, 15, 3)
    (tmp_path / name).write_text("one")
    assert box.keep([str(tmp_path / name)], when=when)[0].path.endswith(f"/211503-{kept}")
    assert box.keep_once([str(tmp_path / name)], when=when)[0].path.endswith(f"/211503-{kept}")
    (tmp_path / name).write_text("another")
    assert "-2" in Path(box.keep_once([str(tmp_path / name)], when=when)[0].path).name


def test_a_long_name_kept_before_isnt_kept_twice(box, tmp_path):
    name = "书" * 80 + ".pdf"
    when = datetime(2026, 12, 12, 21, 15, 3)
    (tmp_path / name).write_text("one")
    folder = box.root / "inbox/2026/12/12"
    folder.mkdir(parents=True)
    (folder / f"201503-{name}").write_text("one")
    assert box.keep_once([str(tmp_path / name)], when=when)[0].path == f"inbox/2026/12/12/201503-{name}"


@pytest.mark.skipif(sys.platform == "darwin", reason="a Mac takes only names that are UTF-8")
def test_search_works_with_such_a_name_from_before(box):
    (box.root / "inbox" / os.fsdecode(b"caf\xe9.txt")).write_text("a menu")
    box.file_note("notes", "Boiler", "The engineer comes yearly")
    index = Index(box.root)
    index.update()
    assert index.search("engineer")[0]["path"] == "notes/boiler.md"


def test_a_receipt_is_filed_with_a_note_beside_it_and_a_ledger_row(box, photo):
    filed = box.file_receipt(str(photo), "Lidl Birkirkara", "2026-12-12", "23,40", category="Groceries", vat=1.2)
    assert filed.path == "receipts/2026/12/2026-12-12-lidl-birkirkara-23.40.md"
    assert (box.root / "receipts/2026/12/2026-12-12-lidl-birkirkara-23.40.jpg").exists()
    fields, body = read_front_matter((box.root / filed.path).read_text())
    assert fields["total"] == 23.4 and fields["category"] == "groceries" and "![[" in body
    row = box.ledger()[0]
    assert row["merchant"] == "Lidl Birkirkara" and row["total"] == "23.40" and row["vat"] == "1.20"
    assert filed.summary == "Lidl Birkirkara, EUR 23.40, groceries"
    assert log(box)[0] == "Filed receipt: Lidl Birkirkara, EUR 23.40, groceries"
    with pytest.raises(FilingError, match="total must be a number"):
        box.file_receipt(str(photo), "Lidl", "2026-12-12", "lots")
    with pytest.raises(FilingError, match="YYYY-MM-DD"):
        box.file_receipt(str(photo), "Lidl", "12/12/2026", 3)


def test_notes_grow_by_day_and_facts_can_go_in_a_note_too(box):
    box.file_note("people", "Elena", "Wants the harbour photos.", when="2026-12-10")
    box.remember("Her birthday is 3 March.", about="people/elena", when="2026-12-12")
    text = (box.root / "people/elena.md").read_text()
    assert text.index("## 2026-12-10") < text.index("## 2026-12-12") and "3 March" in text
    assert "- 2026-12-12: Her birthday is 3 March. ([[people/elena]])" in (box.root / "facts.md").read_text()
    with pytest.raises(FilingError):
        box.file_note("secrets", "x", "y")
    with pytest.raises(FilingError):
        box.remember("x", about="nowhere")
    assert "Her birthday" not in (box.root / "facts.md").read_text().split("3 March.")[-1]


def test_a_password_in_a_title_is_not_written(box):
    made = box.file_note("notes", "Shed, pin: 4821", "The green one.")
    box.file_note("things", "Router", "In the hall.")
    moved = box.refile("things/router.md", "notes", "Router password: blue-Goat-77")
    box.remember("It has two aerials.", about="notes/Modem password: blue-Goat-77")
    assert made.path == "notes/shed-pin-redacted.md" and moved.path == "notes/router-password-redacted.md"
    everything = "".join(p.name + p.read_text() for p in box.root.rglob("*.md")) + "\n".join(log(box))
    assert "goat" not in everything.casefold() and "4821" not in everything
    assert "It has two aerials" in (box.root / "notes/modem-password-redacted.md").read_text()


def test_slugs_keep_maltese_letters():
    assert slug("Ħal Qormi – il-Ħobż") == "ħal-qormi-il-ħobż"
    assert slug("!!!") == "untitled"


def test_slugs_keep_accents_and_vowel_signs_that_are_their_own_character():
    assert slug("E\u0301lodie") == slug("\u00c9lodie") == "\u00e9lodie"
    assert slug("Z\u0307ebbug\u0307") == slug("Żebbuġ") == "żebbuġ"
    assert slug("हिन्दी की किताब") == "हिन्दी-की-किताब"
    assert slug("❤️ gifts, 1️⃣ first") == "gifts-1-first"  # what styles an emoji is no letter


def test_a_name_is_one_note_however_its_accents_are_written(box):
    from black_box import people
    one = box.file_note("people", "\u00c9lodie Camilleri", "Plays the harp").path
    assert box.file_note("people", "E\u0301lodie Camilleri", "Likes tea").path == one
    assert people.find(box, "E\u0301lodie").title == "\u00c9lodie Camilleri"
    assert len(list((box.root / "people").glob("*.md"))) == 1


def test_a_note_whose_name_was_cut_up_before_is_still_found(box):
    from black_box import lists, people
    def old(kind, stem, title, text):
        path = box.root / kind / f"{stem}.md"
        path.write_text(f'---\ntitle: "{title}"\nkind: "{kind}"\n---\n# {title}\n\n{text}\n')
        return path
    elodie = old("people", "e-lodie", "E\u0301lodie", "## 2026-12-01\n\nPlays the harp")
    hindi = old("notes", "ह-न-द", "हिन्दी", "## 2026-12-01\n\nLessons on Monday")
    epicerie = old("lists", "e-picerie", "E\u0301picerie", "- [ ] milk")
    assert box.file_note("people", "\u00c9lodie", "Likes tea").path == "people/e-lodie.md"
    box.remember("Moved to Gozo", about="people/\u00c9lodie")
    box.remember("Has a cat", about="people/e-lodie")
    assert people.find(box, "\u00c9lodie").path == elodie and "Has a cat" in elodie.read_text()
    assert box.file_note("notes", "हिन्दी", "And on Friday").path == box.rel(hindi)
    assert box.file_note("notes", "हिन्दू", "Another word").path == "notes/हिन्दू.md"  # it had the same name before
    box.forget("facts.md", "has a cat")
    assert "Has a cat" not in elodie.read_text() and "Gozo" in elodie.read_text()
    box.forget("people/e-lodie.md")
    assert "Gozo" not in (box.root / "facts.md").read_text()
    box.unforget("people/e-lodie.md")
    lists.change(box, "\u00c9picerie", add=["eggs"])
    assert "eggs" in epicerie.read_text() and len(list((box.root / "lists").glob("*.md"))) == 1
    assert len(list((box.root / "people").glob("*.md"))) == 1


def test_search_finds_filings_by_word_date_and_folder(box, photo):
    box.file_receipt(str(photo), "Ikea", "2026-11-02", 149, category="home", note="Kallax shelf")
    box.remember("The spare key is in the blue box in the garage.", about="things/spare-key")
    index = Index(box.root)
    index.update()
    hits = index.search("spare key")
    assert hits and hits[0]["path"] in ("things/spare-key.md", "facts.md")
    assert index.search("kallax", kinds=["receipts"])[0]["path"].endswith("ikea-149.00.md")
    assert index.search("kallax", since="2026-12-01") == []
    assert index.search("kallax garage")  # no file has both: any word counts
    assert index.search("***") == []
    assert [i["path"] for i in index.on_day("2026-11-02")] == ["receipts/2026/11/2026-11-02-ikea-149.00.md"]
    (box.root / "things/spare-key.md").unlink()
    index.update()
    assert all(h["path"] != "things/spare-key.md" for h in index.search("spare"))


def test_the_mcp_tools_file_and_find(box, photo):
    async def go():
        server = build(box.root)
        tools = {t.name: t for t in await server.list_tools()}
        assert {"keep", "file_note", "file_receipt", "file_doc", "remember", "search", "day", "spend"} <= tools.keys()
        assert "people" in tools["file_note"].description and "bills" in tools["file_doc"].description
        await server.call_tool("file_receipt", {"image": str(photo), "merchant": "Lidl", "date": "2026-12-12",
                                                "total": 23.4, "category": "groceries"})
        await server.call_tool("file_receipt", {"image": str(photo), "merchant": "Shell", "date": "2026-12-11",
                                                "total": 40, "category": "fuel"})
        _, spent = await server.call_tool("spend", {"since": "2026-12-01", "until": "2026-12-31"})
        assert spent["totals"]["EUR"] == {"fuel": 40.0, "groceries": 23.4}
        _, day = await server.call_tool("day", {"date": "2026-12-12"})
        assert day["receipts"][0]["merchant"] == "Lidl"

    asyncio.run(go())


def test_the_cli_sets_up_and_searches(tmp_path, capsys):
    root = tmp_path / "box"
    assert main(["--data", str(root), "search", "x"]) == 1
    assert main(["--data", str(root), "init"]) == 0
    Store(root).file_note("notes", "Router", "The admin page is at 192.168.1.1")
    assert main(["--data", str(root), "search", "router"]) == 0
    assert "notes/router.md" in capsys.readouterr().out


def test_a_password_in_a_message_is_not_stored(box):
    kept = box.keep(text="wifi password=Hunter2Hunter2 for the flat")
    assert "Hunter2" not in (box.root / kept[0].path).read_text()
    box.remember("router admin password: Hunter2Hunter2")
    assert "Hunter2" not in (box.root / "facts.md").read_text()


class FakeEmbedder:
    """Meaning by shared topics: good enough to check the plumbing without a model."""

    model_name = "fake"
    TOPICS: ClassVar = [("key", "keys", "lock", "ċavetta"), ("money", "scholarship", "grant", "funding"),
              ("car", "garage", "mechanic")]

    def embed(self, texts):
        import numpy as np

        from black_box.embed import normalise

        rows = [[sum(w in t.casefold() for w in topic) for topic in self.TOPICS] + [0.01] for t in texts]
        return normalise(np.array(rows, dtype=np.float32))


def test_search_finds_by_meaning_too(box):
    box.file_note("notes", "Funding", "The scholarship application is due in March.")
    box.file_note("notes", "Car", "Book the mechanic for the brakes.")
    index = Index(box.root, FakeEmbedder())
    index.update()
    hits = index.search("grant money")  # neither word is in any note
    assert hits and hits[0]["path"] == "notes/funding.md"
    assert index.search("grant money", kinds=["people"]) == []
    assert Index(box.root).search("grant money") == []  # words only: nothing


def test_a_new_model_rebuilds_the_index(box):
    box.file_note("notes", "Funding", "The scholarship application is due in March.")
    index = Index(box.root, FakeEmbedder())
    index.update()
    index.close()

    class Other(FakeEmbedder):
        model_name = "other"

    again = Index(box.root, Other())
    assert again.update() >= 1  # every file indexed again with the new model


def test_corrections_move_recategorise_and_forget(box, photo, tmp_path):
    box.file_note("notes", "Drill", "Bosch PSB 1800, serial 3603")
    moved = box.refile("notes/drill.md", "things", "Bosch drill")
    assert moved.path == "things/bosch-drill.md" and not (box.root / "notes/drill.md").exists()
    assert read_front_matter((box.root / moved.path).read_text())[0]["kind"] == "things"
    receipt = box.file_receipt(str(photo), "Bolt", "2026-12-10", 8.5, category="transport")
    box.recategorise(receipt.path, "work")
    assert box.ledger()[0]["category"] == "work"
    assert read_front_matter((box.root / receipt.path).read_text())[0]["category"] == "work"
    pdf = tmp_path / "policy.pdf"
    pdf.write_bytes(b"%PDF")
    doc = box.file_doc(str(pdf), "other", "Car insurance")
    again = box.refile(doc.path, "insurance")
    assert again.path.startswith("docs/insurance/") and (box.root / again.path).with_suffix(".pdf").exists()
    assert "![[" + (box.root / again.path).with_suffix(".pdf").name + "]]" in (box.root / again.path).read_text()
    box.forget(receipt.path)
    assert box.ledger() == [] and not list((box.root / "receipts").rglob("*bolt*"))
    box.add_rule("Bolt receipts are work")
    assert "- Bolt receipts are work (" in (box.root / "rules.md").read_text()


def test_the_inbox_and_setup_files_cant_be_changed(box):
    kept = box.keep(text="hello")
    for path in (kept[0].path, "AGENTS.md", "../outside.md", "facts.md"):
        with pytest.raises(FilingError):
            box.forget(path)
    with pytest.raises(FilingError):
        box.refile(kept[0].path, "notes")


def test_filings_from_several_processes_at_once_all_commit(box):
    import concurrent.futures

    def file(n):
        Store(box.root).file_note("notes", f"Note {n}", f"Body {n}")

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(file, range(16)))
    assert sum(1 for line in log(box) if line.startswith("Started notes/")) == 16


def test_two_receipts_with_the_same_name_keep_their_own_notes(box, tmp_path):
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF")
    jpg = tmp_path / "r.jpg"
    jpg.write_bytes(b"jpg")
    bare = tmp_path / "scan"
    bare.write_bytes(b"x")
    a = box.file_receipt(str(pdf), "Lidl", "2026-12-12", 12.5, note="first")
    b = box.file_receipt(str(jpg), "Lidl", "2026-12-12", 12.5, note="second")
    c = box.file_receipt(str(bare), "Shop", "2026-12-12", 12.5)
    d = box.file_receipt(str(bare), "Shop", "2026-12-12", 12.99)
    assert len({a.path, b.path, c.path, d.path}) == 4
    assert "first" in (box.root / a.path).read_text() and "second" in (box.root / b.path).read_text()
    assert c.path.endswith("shop-12.50.md") and (box.root / c.path).with_suffix(".file").exists()
    box.forget(a.path)
    assert [r["note"] for r in box.ledger()] == ["second", "", ""]


def test_a_relative_data_folder_works_and_the_ledger_cant_be_forgotten(tmp_path, monkeypatch, photo):
    monkeypatch.chdir(tmp_path)
    store = Store("rel-box")
    store.init()
    assert store.root.is_absolute()
    assert str(store.root) in (store.root / ".mcp.json").read_text()
    filed = store.file_note("notes", "X", "y")
    store.forget(filed.path)
    store.file_receipt(str(photo), "Lidl", "2026-12-12", 3)
    with pytest.raises(FilingError, match="own record"):
        store.forget("receipts/receipts.csv")


def test_the_raw_daily_records_are_searchable(box):
    folder = box.root / "senses/browser"
    folder.mkdir(parents=True)
    folder.joinpath("2026-12-08.jsonl").write_text(json.dumps(
        {"time": "2026-12-08T20:14:00", "source": "browser", "kind": "visit", "text": "Dell 27 Monitor S2725DS",
         "data": {"url": "https://www.atoz.com.mt/dell-27"}}) + "\n")
    index = Index(box.root)
    index.update()
    hit = index.search("dell monitor")[0]
    assert hit["path"] == "senses/browser/2026-12-08.jsonl" and hit["day"] == "2026-12-08"
    assert "20:14" in hit["snippet"]


def test_a_record_with_a_line_separator_in_it_is_searchable(box):
    for path, record in (("senses/browser/2026-12-08.jsonl", {"text": "Garden sheds\u2028and how to build them"}),
                         ("mail/2026/12/08.jsonl", {"id": "m1", "subject": "Greenhouse\u2028offer"})):
        (box.root / path).parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"time": "2026-12-08T20:14:00", **record}, ensure_ascii=False)
        (box.root / path).write_text(line + "\n", encoding="utf-8")
    index = Index(box.root)
    index.update()
    assert index.search("sheds") and index.search("greenhouse")


def test_a_receipt_called_by_its_picture_is_its_note_and_a_stray_file_or_the_ledger_is_not(box, photo):
    filed = box.file_receipt(str(photo), "Lidl", "2026-12-12", 3)
    picture = filed.path.replace(".md", ".jpg")
    assert box.recategorise(picture, "food").path == filed.path and box.ledger()[0]["category"] == "food"
    assert box.forget(picture).path == filed.path and box.ledger() == []
    assert not (box.root / filed.path).exists() and not (box.root / picture).exists()
    (box.root / picture).write_bytes(b"stray")
    box.forget(picture)
    assert not (box.root / picture).exists()
    for path in ("receipts/receipts.csv",):
        with pytest.raises(FilingError):
            box.forget(path)


def test_refiling_a_note_keeps_its_link_and_refiling_in_place_does_nothing(box, photo):
    box.file_note("notes", "Drill", "Bosch")
    (box.root / "notes/drill.jpg").write_bytes(b"x")
    (box.root / "notes/drill.md").write_text((box.root / "notes/drill.md").read_text() + "\n![[drill.jpg]]\n")
    moved = box.refile("notes/drill.md", "things", "Bosch drill")
    text = (box.root / moved.path).read_text()
    assert "![[bosch-drill.jpg]]" in text and (box.root / "things/bosch-drill.jpg").exists()
    assert box.refile(moved.path, "things").summary.startswith("Already in")


def test_links_follow_a_note_that_moves_and_its_fact_goes_with_it(box):
    box.remember("Likes jazz", about="people/sam")
    box.remember("Plays chess", about="people/samira")
    box.file_note("notes", "Concert", "Sunday", links=["people/sam", "people/samira"])
    concert = box.root / "notes/concert.md"
    concert.write_text(concert.read_text() + "With [[people/sam|him]] and [[people/Sam]].\r\n", newline="")
    before = len(log(box))
    box.refile("people/sam.md", "projects", "Sam's band")
    assert len(log(box)) == before + 1 and box._git("status", "--porcelain").stdout == ""
    facts = (box.root / "facts.md").read_text()
    assert "Likes jazz ([[projects/sam-s-band]])" in facts and "Plays chess ([[people/samira]])" in facts
    assert "[[projects/sam-s-band]] · [[people/samira]]" in concert.read_text()
    assert b"With [[projects/sam-s-band|him]] and [[projects/sam-s-band]].\r\n" in concert.read_bytes()
    box.forget("projects/sam-s-band.md")
    assert "jazz" not in (box.root / "facts.md").read_text() and "chess" in (box.root / "facts.md").read_text()


def test_links_to_a_document_that_moves_follow_it(box, photo):
    note = box.file_doc(str(photo), "other", "Boiler plan").path
    box.file_note("things", "Boiler", "Made in Turin", links=[note, note.replace(".md", ".jpg")])
    new = box.refile(note, "contracts").path
    assert f"[[{new[:-3]}]] · [[{new[:-3]}.jpg]]" in (box.root / "things/boiler.md").read_text()


def test_a_fact_of_a_note_moved_before_links_followed_goes_too(box):
    box.remember("Likes jazz", about="people/sam")
    (box.root / "people/sam.md").rename(box.root / "projects/sam.md")
    box.commit("Refiled people/sam.md as projects/sam.md")
    box.forget("projects/sam.md")
    assert "jazz" not in (box.root / "facts.md").read_text()
    box.remember("Likes jazz", about="people/kim")
    (box.root / "people/kim.md").rename(box.root / "projects/kim.md")
    box.commit("Refiled people/kim.md as projects/kim.md")
    box.remember("Another Kim, a dentist", about="people/kim")  # the old place is somebody else's now
    box.forget("projects/kim.md")
    assert "a dentist" in (box.root / "facts.md").read_text()


def test_a_rule_is_dropped_by_its_words(box):
    box.add_rule("Bolt receipts are work")
    box.add_rule("Wolt receipts are eating-out")
    with pytest.raises(FilingError, match="more than one"):
        box.drop_rule("receipts are")
    with pytest.raises(FilingError, match="The rules: .*Bolt receipts are work"):
        box.drop_rule("uber")
    assert box.drop_rule("BOLT").startswith("Bolt receipts are work")
    rules = (box.root / "rules.md").read_text()
    assert "Bolt" not in rules and "Wolt receipts are eating-out" in rules
    (box.root / "mail_rules.md").write_text("# Mail rules\n\n- mail from the gym is never important (2026-12-01)\n")
    box.drop_rule("gym", "mail_rules.md")
    assert "gym" not in (box.root / "mail_rules.md").read_text()


def test_a_profile_correction_goes_under_corrections(box):
    box.correct_profile("I don't work at Lidl any more")
    me = (box.root / "me.md").read_text()
    assert me.startswith("# About you") and "## Corrections\n- I don't work at Lidl any more (" in me
    box.correct_profile("Vegetarian since December")
    from black_box.profile import _corrections

    assert _corrections(box.root / "me.md").count("\n- ") == 2


def test_due_soon_lists_expiries(box, photo):
    soon = datetime.now().date().isoformat()
    box.file_doc(str(photo), "id", "Passport", expires=soon)

    async def go():
        _, got = await build(box.root).call_tool("due_soon", {"days": 10})
        return got

    got = asyncio.run(go())
    assert {"date": soon, "what": "Passport expires"} in got["result"]


def test_doctor_says_when_agents_md_is_older_than_the_tools(box):
    from black_box.doctor import _instructions

    assert _instructions(box.root)[0] is True
    agents = box.root / "AGENTS.md"
    agents.write_text(agents.read_text().replace("`find_file`", "find it"))
    ok, line = _instructions(box.root)
    assert not ok and "find_file" in line


def test_what_was_deleted_by_mistake_comes_back(box, photo):
    filed = box.file_receipt(str(photo), "Lidl", "2026-12-12", 3)
    box.remember("Luke starts on Monday", about="people/Luke")
    box.forget(filed.path)
    box.forget("people/luke.md")
    box.file_receipt("", "Barber", "2026-12-13", 12)
    box.unforget("people/luke.md")
    assert "Monday" in (box.root / "people/luke.md").read_text() and "Monday" in (box.root / "facts.md").read_text()
    with pytest.raises(FilingError, match="back already"):
        box.unforget("people/luke.md")
    with pytest.raises(FilingError, match="nothing was deleted"):
        box.unforget("people/nina.md")
    assert box._git("status", "--porcelain").stdout == ""


def test_a_deleted_receipt_comes_back_with_its_picture_and_ledger_row(box, photo):
    filed = box.file_receipt(str(photo), "Lidl", "2026-12-12", 3)
    picture = filed.path.replace(".md", ".jpg")
    box.forget(picture)
    box.unforget(picture)
    assert (box.root / picture).exists() and [r["merchant"] for r in box.ledger()] == ["Lidl"]
    assert (box.root / picture).stat().st_mode & 0o077 == 0


def test_a_fact_that_is_in_a_note_too_goes_from_both(box):
    box.remember("Luke starts on Monday", about="people/Luke")
    box.remember("Luke likes chess", about="people/Luke")
    box.forget("facts.md", "starts on monday")
    assert "Monday" not in (box.root / "people/luke.md").read_text()
    box.forget("people/luke.md", "chess")
    facts, note = (box.root / "facts.md").read_text(), (box.root / "people/luke.md").read_text()
    assert "chess" not in facts + note and note.startswith("---\n")


def test_a_rule_is_found_whichever_kind_it_is_and_by_words_apart(box):
    box.add_rule("Bolt receipts are work")
    (box.root / "mail_rules.md").write_text("# Mail rules\n\n- Mail from the gym is never important\n")
    assert box.drop_rule("bolt work").startswith("Bolt receipts")
    assert "gym" in box.drop_rule("the gym")
    with pytest.raises(FilingError, match="The rules: none"):
        box.drop_rule("gym")
