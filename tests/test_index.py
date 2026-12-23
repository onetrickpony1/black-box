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
