"""The drive is read in sessions that carry on, documents' text becomes searchable, and changes are picked up."""

import os
import subprocess
import time
import unicodedata
import zipfile
from pathlib import Path

from black_box import drive as module
from black_box.drive import Drive, extract


def make_drive(tmp_path):
    drive = tmp_path / "iCloud"
    (drive / "Obsidian/Notes").mkdir(parents=True)
    (drive / "Obsidian/Notes/ideas.md").write_text("# Ideas\nA map of the harbour gardens")
    (drive / "Movies").mkdir()
    (drive / "Movies/film.mkv").write_bytes(b"\0" * 100)
    (drive / ".hidden").mkdir()
    (drive / ".hidden/secret.txt").write_text("nope")
    with zipfile.ZipFile(drive / "Thesis.docx", "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:t>Beekeeping law in Malta</w:t></w:p></w:document>")
    (drive / "notes.txt").write_text("export TOKEN=Hunter2Hunter2Hunter2 for the router")
    return drive


def test_reading_lists_everything_reads_documents_and_redacts(tmp_path):
    box = tmp_path / "box"
    box.mkdir()
    drive = Drive(box, make_drive(tmp_path), remote="")
    assert drive.run(60) == {"listed": 4, "read": 3}
    stats = drive.stats()
    assert stats["files"] == 4 and stats["documents_read"] == 3 and stats["folders_waiting"] == 0
    assert drive.search("gardens")[0]["path"] == "iCloud/Obsidian/Notes/ideas.md"
    assert drive.search("beekeeping")[0]["path"] == "iCloud/Thesis.docx"
    assert "Hunter2" not in drive.search("router")[0]["snippet"]
    assert [h["path"] for h in drive.find("film")] == ["iCloud/Movies/film.mkv"]
    assert drive.find("secret") == []


def test_a_file_is_found_whatever_its_capitals_and_accents(tmp_path):
    box = tmp_path / "box"
    box.mkdir()
    drive = Drive(box, tmp_path / "iCloud", remote="x:")
    names = ["Ħamrun/Ċertifikat.pdf", "ÉCOLE.txt", unicodedata.normalize("NFD", "Crème Brûlée.txt"), "Łódź.txt",
             "İzmir.txt", "STRAẞE.txt", "Отчёт.txt", "50%_off.txt"]
    drive.sync([{"Path": p, "Size": 10, "ModTime": "2026-12-01T10:00:00Z"} for p in names])

    def found(name):
        return [h["path"].removeprefix("iCloud/") for h in drive.find(name)]

    for asked, name in (("Ħamrun", 0), ("ħamrun", 0), ("HAMRUN", 0), ("Ċertifikat", 0), ("certifikat ħamrun", 0),
                        ("école", 1), ("ÉCOLE", 1), ("ecole", 1), ("crème brûlée", 2), ("CREME", 2), ("łódź", 3), ("lodz", 3),
                        ("izmir", 4), ("İZMİR", 4), ("straße", 5), ("strasse", 5), ("ОТЧЁТ", 6), ("50%_off", 7)):
        for way in ("NFC", "NFD"):
            assert found(unicodedata.normalize(way, asked)) == [names[name]], (asked, way)
    assert found("ħamrun école") == [] and found("0__off") == [] and found("%") == []


def test_a_second_session_carries_on_and_a_changed_file_is_read_again(tmp_path):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    drive = Drive(box, root, remote="")
    drive.list_some(deadline=0)  # out of time at once: one folder at most
    drive.run(60)
    assert drive.stats()["documents_read"] == 3
    note = root / "Obsidian/Notes/ideas.md"
    note.write_text("# Ideas\nA sailing trip to Gozo")
    os.utime(note, (1, 2_000_000_000))
    drive.db.execute("UPDATE dirs SET listed = 1")  # pretend a week has passed
    drive.run(60)
    assert drive.search("gozo") and not drive.search("gardens")


def test_a_full_rclone_listing_syncs_the_catalogue(tmp_path):
    box = tmp_path / "box"
    box.mkdir()
    drive = Drive(box, tmp_path / "iCloud", remote="x:")
    drive.sync([{"Path": "Thesis/essay.pdf", "Size": 1000, "ModTime": "2026-12-01T10:00:00Z"},
                {"Path": "Movies/big.mkv", "Size": 5_000_000_000, "ModTime": "2026-12-01T10:00:00Z"},
                {"Path": ".Trash/x.txt", "Size": 5, "ModTime": "2026-12-01T10:00:00Z"}])
    states = dict(drive.db.execute("SELECT path, state FROM files"))
    assert states == {"Thesis/essay.pdf": "", "Movies/big.mkv": "skip"}
    drive.sync([{"Path": "Thesis/essay.pdf", "Size": 1000, "ModTime": "2026-12-01T10:00:00Z"}])
    assert dict(drive.db.execute("SELECT path, state FROM files")) == {"Thesis/essay.pdf": ""}


def test_extract_handles_markup_and_broken_files(tmp_path):
    page = tmp_path / "p.html"
    page.write_text("<html><style>x{}</style><body><p>Hello &amp; welcome</p></body></html>")
    assert extract(page, ".html") == "Hello & welcome"
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a zip")
    box = tmp_path / "box"
    box.mkdir()
    drive = tmp_path / "d"
    drive.mkdir()
    (drive / "bad.docx").write_bytes(b"not a zip")
    d = Drive(box, drive, remote="")
    d.run(30)
    assert d.stats()["failed"] == 1


def test_only_one_session_reads_at_a_time(tmp_path):
    from black_box.drive import _lock

    box = tmp_path / "box"
    box.mkdir()
    held = _lock(box / ".drive.lock")
    assert Drive(box, make_drive(tmp_path), remote="").run(5) == {"listed": 0, "read": 0, "busy": 1}
    held.close()
    assert Drive(box, tmp_path / "iCloud", remote="").run(5)["read"] == 3


def test_drive_documents_are_found_by_meaning_and_old_ones_are_backfilled(tmp_path):
    from test_store_and_index import FakeEmbedder

    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    (root / "funding.txt").write_text("The scholarship pays tuition for two years.")
    Drive(box, root, remote="").run(30)  # read without embeddings first
    drive = Drive(box, root, remote="", embedder=FakeEmbedder())
    assert drive.search("grant money") == []  # no vectors yet
    drive.run(30)  # nothing new to read: the old documents get their vectors
    assert drive.search("grant money")[0]["path"] == "iCloud/funding.txt"


def test_a_folder_that_cant_be_listed_keeps_its_files(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    drive = Drive(box, make_drive(tmp_path), remote="")
    drive.run(30)
    before = drive.stats()["files"]
    drive.db.execute("UPDATE dirs SET listed = 1")

    def broken(path):
        raise OSError("transport endpoint is not connected")

    monkeypatch.setattr("black_box.drive.os.scandir", broken)
    drive.list_some(deadline=__import__("time").monotonic() + 5)
    assert drive.stats()["files"] == before


def test_a_read_error_is_tried_again_and_a_broken_file_is_not(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    drive = Drive(box, root, remote="")
    real = __import__("black_box.drive", fromlist=["extract"]).extract
    flaky = {"n": 0}

    def sometimes(path, ext):
        if path.name == "notes.txt" and flaky["n"] < 1:
            flaky["n"] += 1
            raise OSError(22, "Invalid argument")
        return real(path, ext)

    monkeypatch.setattr("black_box.drive.extract", sometimes)
    drive.run(30)
    assert dict(drive.db.execute("SELECT path, state FROM files"))["notes.txt"] == "retry"
    drive.run(30)
    assert dict(drive.db.execute("SELECT path, state FROM files"))["notes.txt"] == "done"


def states(drive):
    return dict(drive.db.execute("SELECT path, state FROM files"))


def with_a_pdf(root, monkeypatch, text="Kiln rental agreement"):
    """A PDF on the drive and a stand-in for pdftotext, which prints nothing for a file it can't open."""
    (root / "kiln.pdf").write_text(text)
    tool = root.parent / "shims" / "pdftotext"
    tool.write_text('#!/bin/sh\ncat "$4" 2>/dev/null\n')
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tool.parent), "/usr/bin", "/bin"]))
    return tool


def test_documents_wait_while_the_drive_is_away(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    with_a_pdf(root, monkeypatch)
    drive = Drive(box, root, remote="")
    drive.list_some(deadline=time.monotonic() + 30)
    for why in ("empty", "missing"):
        root.rename(tmp_path / "elsewhere")
        if why == "empty":
            root.mkdir()
            (root / ".mounted").touch()  # a placeholder isn't the drive
        for _ in range(4):
            assert drive.run(30) == {"listed": 0, "read": 0, "error": 1}
        assert drive.stats()["documents_waiting"] == 4 and drive.stats()["failed"] == 0 and drive.away == why
        if why == "empty":
            (root / ".mounted").unlink()
            root.rmdir()
        (tmp_path / "elsewhere").rename(root)
    assert drive.run(30)["read"] == 4 and drive.away == ""
    assert drive.search("gardens") and drive.search("kiln")


def test_a_drive_that_goes_away_during_a_session_costs_no_document_a_try(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    with_a_pdf(root, monkeypatch)
    drive = Drive(box, root, remote="")
    deadline = time.monotonic() + 30
    drive.list_some(deadline)
    root.rename(tmp_path / "elsewhere")
    root.mkdir()
    for only in ("%.md", "%.pdf"):  # one that gives an error, and one pdftotext says nothing about
        drive.db.execute("UPDATE files SET state = 'later' WHERE state = '' AND path NOT LIKE ?", (only,))
        assert drive.read_some(deadline) == 0 and drive.stats()["documents_waiting"] == 1
        drive.db.execute("UPDATE files SET state = '' WHERE state = 'later'")
    assert drive.away == "empty"


def test_an_unmounted_drive_with_a_placeholder_in_it_forgets_nothing(tmp_path):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    drive = Drive(box, root, remote="")
    drive.run(30)
    root.rename(tmp_path / "elsewhere")
    root.mkdir()
    (root / ".mounted").touch()
    drive.db.execute("UPDATE dirs SET listed = 1")
    drive.list_some(time.monotonic() + 30)  # it went away as the session began
    assert drive.stats()["files"] == 4


def test_a_drive_that_hangs_is_away_and_holds_nothing_up(tmp_path, monkeypatch):
    root = make_drive(tmp_path)
    monkeypatch.setattr(module, "LOOK", "import time\ntime.sleep(60)")
    start = time.monotonic()
    assert module.away(root, 0.3) == "silent" and time.monotonic() - start < 10


def test_an_rclone_mount_is_known_without_touching_it(tmp_path, monkeypatch):
    root = tmp_path / "My drive"
    root.mkdir()
    (tmp_path / "link").symlink_to(root)
    line = f"cloud: {tmp_path}/My\\040drive fuse.rclone rw 0 0\n"
    monkeypatch.setattr(Path, "read_text", lambda self, **kw: line)
    assert module.rclone_remote(tmp_path / "link") == "cloud:"
    assert module.rclone_remote(tmp_path) == ""

    def hangs(*args, **kwargs):
        raise AssertionError("the mount was asked something")

    for name in ("lstat", "stat"):
        monkeypatch.setattr(module.os, name, hangs)
    try:
        found = module.rclone_remote(root)
    finally:
        monkeypatch.undo()
    assert found == "cloud:"


def test_documents_given_up_on_get_another_chance(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    with_a_pdf(root, monkeypatch)
    (root / "bad.docx").write_bytes(b"not a zip")
    drive = Drive(box, root, remote="")
    drive.run(30)
    # as days without the drive left them before
    drive.db.execute("DELETE FROM meta WHERE key = 'tried_again'")
    drive.db.execute("DELETE FROM text")
    drive.db.execute("UPDATE files SET state = 'fail', note = '3: No such file or directory' WHERE path = 'notes.txt'")
    drive.db.execute("UPDATE files SET state = 'empty' WHERE path = 'kiln.pdf'")
    drive.db.execute("UPDATE files SET note = 'left alone' WHERE path = 'bad.docx'")
    drive.db.commit()
    drive.run(30)
    assert drive.search("router") and drive.search("kiln")
    assert drive.db.execute("SELECT state, note FROM files WHERE path = 'bad.docx'").fetchone() == ("fail", "left alone")

    drive.db.execute("UPDATE files SET state = 'fail', note = '3: Input/output error' WHERE path = 'notes.txt'")
    drive.run(30)
    assert states(drive)["notes.txt"] == "fail"  # not every hour
    drive.db.execute("UPDATE meta SET value = '1000' WHERE key = 'tried_again'")
    drive.run(30)
    assert states(drive)["notes.txt"] == "done"  # but in a week


def test_pdfs_wait_for_pdftotext(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    with_a_pdf(root, monkeypatch)
    there = os.environ["PATH"]
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    drive = Drive(box, root, remote="")
    for _ in range(4):
        drive.run(30)
    assert states(drive)["kiln.pdf"] == "" and drive.stats()["documents_read"] == 3
    monkeypatch.setenv("PATH", there)
    drive.run(30)
    assert drive.search("kiln")


def test_a_scan_is_read_once_and_a_slow_pdf_is_tried_again(tmp_path, monkeypatch):
    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    with_a_pdf(root, monkeypatch, text="")
    drive = Drive(box, root, remote="")
    drive.run(30)
    assert states(drive)["kiln.pdf"] == "empty" and drive.run(30)["read"] == 0

    def slow(path, ext):
        raise subprocess.TimeoutExpired(["pdftotext", str(path)], 90)

    monkeypatch.setattr(module, "extract", slow)
    drive.db.execute("UPDATE files SET state = '' WHERE path = 'kiln.pdf'")
    drive.run(30)
    assert states(drive)["kiln.pdf"] == "retry"


def test_a_deleted_folder_leaves_search_and_the_catalogue(tmp_path):
    import shutil

    from test_store_and_index import FakeEmbedder

    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    (root / "Old").mkdir()
    (root / "Old/letter.txt").write_text("A letter to the landlord about the key deposit.")
    drive = Drive(box, root, remote="", embedder=FakeEmbedder())
    drive.run(30)
    assert drive.search("landlord")
    shutil.rmtree(root / "Old")
    drive.db.execute("UPDATE dirs SET listed = 1")  # a week later
    drive.run(30)
    assert all("Old/" not in h["path"] for h in drive.search("landlord")) and drive.find("letter") == []
    assert drive.db.execute("SELECT count(*) FROM vectors WHERE path LIKE 'Old/%'").fetchone()[0] == 0
    assert drive.db.execute("SELECT count(*) FROM dirs WHERE path LIKE 'Old%'").fetchone()[0] == 0


def test_an_unmounted_drive_forgets_nothing(tmp_path):
    import shutil

    from test_store_and_index import FakeEmbedder

    box = tmp_path / "box"
    box.mkdir()
    root = make_drive(tmp_path)
    drive = Drive(box, root, remote="", embedder=FakeEmbedder())
    drive.run(30)
    before = drive.db.execute("SELECT count(*) FROM files").fetchone()[0]
    for child in root.iterdir():  # the mount drops: the mount point is left as an empty folder
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    drive.db.execute("UPDATE dirs SET listed = 1")
    drive.run(30)
    assert drive.db.execute("SELECT count(*) FROM files").fetchone()[0] == before > 0
