"""me.md is written from what black-box knows, updated in place, and the owner's corrections always survive."""

from black_box import profile
from black_box.config import Config
from black_box.store import Store


def test_the_profile_is_written_and_corrections_survive_an_update(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Apps/site").mkdir(parents=True)
    (home / "Apps/site/README.md").write_text("# site\n\nThe shop's website, in Astro.\n")
    (home / "user-profile.md").write_text("I study law. token=abcdefghijk123")
    store = Store(tmp_path / "box")
    store.init()
    store.remember("Elena's birthday is 3 March", about="people/elena")
    prompts = []

    def fake(prompt, model, timeout=0):
        prompts.append(prompt)
        return "# About you\n\nYou study law.\n\n## Corrections\n\n- (rewritten by the model)"

    monkeypatch.setattr(profile, "ask_claude", fake)
    profile.write_profile(store, Config(), home=home)
    text = (store.root / "me.md").read_text()
    assert "You study law." in text and "## Corrections" in text
    assert "The shop's website, in Astro." in prompts[0] and "elena" in prompts[0]
    assert "abcdefghijk123" not in prompts[0]
    # the owner writes a correction; the next update keeps it word for word
    (store.root / "me.md").write_text(text.split("## Corrections")[0] + "## Corrections\n\n- I finished law in 2025.\n")
    profile.write_profile(store, Config(), home=home)
    text = (store.root / "me.md").read_text()
    assert "- I finished law in 2025." in text and "rewritten by the model" not in text
    assert "The current me.md" in prompts[1]


def test_no_answer_leaves_the_profile_alone(tmp_path, monkeypatch):
    store = Store(tmp_path / "box")
    store.init()
    monkeypatch.setattr(profile, "ask_claude", lambda p, m, timeout=0: "")
    assert "unchanged" in profile.write_profile(store, Config(), home=tmp_path)
    assert not (store.root / "me.md").exists()


def test_a_correction_written_while_claude_works_is_kept(tmp_path, monkeypatch):
    store = Store(tmp_path / "box")
    store.init()
    me = store.root / "me.md"
    me.write_text("# About you\n\nOld.\n\n## Corrections\n\n- first\n")

    def slow(prompt, model, timeout=0):
        me.write_text("# About you\n\nOld.\n\n## Corrections\n\n- first\n- added meanwhile\n")
        return "# About you\n\nNew."

    monkeypatch.setattr(profile, "ask_claude", slow)
    profile.write_profile(store, Config(), home=tmp_path)
    text = me.read_text()
    assert "New." in text and "- added meanwhile" in text and text.count("## Corrections") == 1


def test_the_profile_is_told_where_the_owner_is_away(tmp_path, monkeypatch):
    from black_box import trips

    monkeypatch.setattr(trips, "coming", lambda root, now: [
        {"place": "Rome", "from": "2026-12-11T15:20", "leaves": "not known", "home_from": "not known", "known_from": "said"}])
    store = Store(tmp_path / "box")
    store.init()
    assert any("Away: Rome from 2026-12-11 to not known." in p for p in profile._own_words(store, tmp_path))
