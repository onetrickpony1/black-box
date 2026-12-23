"""Search finds a note by the words that matter, and the index survives damage and a busy neighbour."""


def test_a_question_finds_the_note_by_the_words_that_matter_and_other_endings(tmp_path):
    from black_box.index import Index

    for name, text in {"things/spare-key.md": "# Spare key\n\nIn the blue box.", "things/kettle.md": "# Kettle\n\nBroke.",
                       "notes/parcel.md": "# Parcel\n\nTwo deliveries came.",
                       "notes/talk.md": "# Talk\n\nWhere did I put what you put where."}.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    index = Index(tmp_path)
    index.update()

    def first(query):
        return [h["path"] for h in index.search(query)][:1]

    assert first("where did I put the spare key?") == ["things/spare-key.md"]
    assert first("kettles") == ["things/kettle.md"] and first("delivery") == ["notes/parcel.md"]
    assert first("where") == ["notes/talk.md"] and index.search("?!") == []
    index.close()


SECRET = "# Router\n\nThe admin page is at 192.168.1.1\nadmin password: blue-Goat-77\n"


def sent(root, name, data):
    path = root / "inbox/2026/12/23" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def test_a_password_in_a_file_that_was_sent_is_not_in_the_index(tmp_path):
    from black_box.index import Index

    kept = sent(tmp_path, "101500-router.txt", SECRET)
    sent(tmp_path, "101501-windows.txt", SECRET.replace("Router", "Modem").replace("\n", "\r\n").encode("utf-16"))
    sent(tmp_path, "101502-password=red-Goat-78.md", "hello")
    sent(tmp_path, "101503-noted.md", '---\ntitle: "Shed, pin: 4821"\ndate: 2026-12-23\n---\nThe green one')
    index = Index(tmp_path)
    index.update()
    assert "192.168.1.1" in index.search("router")[0]["snippet"]
    found = [index.search(q) for q in ("router", "admin password", "modem", "hello", "green shed")] + [index.on_day("2026-12-23")]
    assert all(found) and not any(w in str([{**h, "path": ""} for hits in found for h in hits])
                                  for w in ("Goat", "G\\x00", "4821"))
    assert index.search("goat 77") == [] and "blue-Goat-77" in kept.read_text()
    index.close()


def test_an_index_from_before_that_is_made_again_once(tmp_path):
    from black_box.index import Index

    sent(tmp_path, "101500-router.txt", SECRET)
    (tmp_path / "senses/shell").mkdir(parents=True)
    (tmp_path / "senses/shell/2026-12-23.jsonl").write_text('{"time": "2026-12-23T10:00", "text": "ls"}\n')
    index = Index(tmp_path)
    index.update()
    index.db.execute("UPDATE docs SET body = 'admin password: blue-Goat-77' WHERE path LIKE 'inbox/%'")  # as it was
    index.db.execute("DELETE FROM meta")
    index.db.commit()
    index.close()
    index = Index(tmp_path)
    assert index.search("goat") == []  # also before it is brought up to date
    assert index.update() == 1 and index.search("router") and index.search("goat") == []
    index.close()
    index = Index(tmp_path)
    assert index.update() == 0
    index.close()


def test_a_damaged_index_is_made_again(tmp_path):
    from black_box.index import DB_NAME, Index

    (tmp_path / "notes").mkdir()
    (tmp_path / "notes/a.md").write_text("# Boiler\n\nServiced.")
    (tmp_path / DB_NAME).write_bytes(b"half a database" * 400)
    index = Index(tmp_path)
    index.update()
    assert [h["path"] for h in index.search("boiler")] == ["notes/a.md"]
    index.close()


def test_an_index_another_process_is_writing_is_searched_as_it_is(tmp_path):
    import sqlite3

    from black_box.index import DB_NAME, Index

    (tmp_path / "notes").mkdir()
    (tmp_path / "notes/a.md").write_text("# Boiler\n\nServiced.")
    index = Index(tmp_path)
    index.update()
    (tmp_path / "notes/b.md").write_text("# Ferry\n\nAt nine.")
    index.db.execute("PRAGMA busy_timeout = 50")
    other = sqlite3.connect(tmp_path / DB_NAME)
    other.execute("BEGIN IMMEDIATE")
    index.update()
    assert index.search("boiler") and not index.search("ferry")
    other.rollback()
    index.update()
    assert index.search("ferry")
    index.close()
