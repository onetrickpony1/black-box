"""`!forget 10 minutes`: what black-box took in during that time is gone everywhere, and doesn't come back."""

import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from black_box import forget, forgotten, senses
from black_box.cli import main
from black_box.config import Config
from black_box.errand_runner import errands_root
from black_box.forget import before, cut_at, forget_period, period
from black_box.senses import Event
from black_box.store import FilingError, Store

NOW = datetime.now().replace(microsecond=0)
SECRET = "zanzibar"  # stands for what was said in the stretch


@pytest.fixture
def ago(monkeypatch):
    """Commits made inside `with ago(30):` are dated 30 minutes ago."""
    @contextmanager
    def at(minutes):
        when = (NOW - timedelta(minutes=minutes)).astimezone().isoformat()
        with monkeypatch.context() as m:
            m.setenv("GIT_COMMITTER_DATE", when)
            m.setenv("GIT_AUTHOR_DATE", when)
            yield NOW - timedelta(minutes=minutes)
    return at


@pytest.fixture
def store(tmp_path, ago):
    s = Store(tmp_path / "box")
    with ago(300):
        s.init()
        s.remember("The spare key is in the blue box")
    return s


def go(store, words="10 minutes", **kw):
    return forget_period(store, words.split(), Config(), **kw)


def everything(root: Path) -> bytes:
    """Every byte the data folder holds, git objects unpacked."""
    held = b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git/" not in p.as_posix())
    git = subprocess.run("git cat-file --batch-all-objects --batch; git log --all --format=%B; cat .git/logs/HEAD",
                         shell=True, cwd=root, capture_output=True).stdout
    return held + git


@pytest.mark.parametrize("said, minutes", [
    ("10 minutes", 10), ("10m", 10), ("10 min", 10), ("the last 10 minutes", 10), ("an hour", 60), ("the last hour", 60),
    ("half an hour", 30), ("1h30", 90), ("1h 30m", 90), ("2 hours and 5 minutes", 125), ("ten minutes", 10),
    ("1.5 hours", 90), ("3 days", 4320), ("1 week", 10080), ("90 secs", 1.5), ("minute", 1)])
def test_how_long(said, minutes):
    assert period(said.split(), NOW) == timedelta(minutes=minutes)


def test_today_is_since_midnight():
    assert NOW - period(["today"], NOW) == NOW.replace(hour=0, minute=0, second=0)


@pytest.mark.parametrize("said", ["", "10", "banana", "10 bananas", "0 minutes", "ten", "minutes 10", "-5 minutes",
                                  "10 minutes 5", "99999999999 weeks", "the spare key"])
def test_anything_unclear_forgets_nothing(store, said):
    head = store._git("rev-parse", "HEAD").stdout
    with pytest.raises(FilingError):
        go(store, said)
    assert store._git("rev-parse", "HEAD").stdout == head and not forgotten.path().exists()


def test_what_was_filed_goes_and_what_was_there_stays(store, ago):
    with ago(200):
        store.file_note("people", "Luke", "Plays the cello")
        (store.root / "lists/shopping.md").write_text("# Shopping\n- [ ] milk\n- [ ] eggs\n")
        store.commit("list")
    with ago(5):
        store.remember(f"The {SECRET} plan")
        store.file_note("notes", SECRET, "a new note")
        store.file_note("people", "Luke", f"Likes {SECRET}")
        (store.root / "lists/shopping.md").write_text(f"# Shopping\n- [x] milk\n- [ ] eggs\n- [ ] {SECRET}\n")
        store.commit(f"about {SECRET}")
    said = go(store)
    assert SECRET.encode() not in everything(store.root)
    assert "blue box" in (store.root / "facts.md").read_text()
    luke = (store.root / "people/luke.md").read_text()
    assert "cello" in luke
    assert (store.root / "lists/shopping.md").read_text() == "# Shopping\n- [ ] milk\n- [ ] eggs\n"
    assert said.startswith("Forgotten: everything from ") and "1 filing" in said and "can't be undone" in said
    assert store._git("status", "--porcelain").stdout == ""
    assert store._git("fsck", "--full").returncode == 0


def test_a_file_your_own_git_settings_ignore_goes_too(store, ago, tmp_path):
    ignore = tmp_path / "home/.config/git/ignore"  # git reads it without being told to
    ignore.parent.mkdir(parents=True)
    ignore.write_text("*.log\n")
    with ago(5):
        (tmp_path / "plan.log").write_text(SECRET)
        store.keep([str(tmp_path / "plan.log")])
        (tmp_path / "home/ignored").write_text("*.pdf\n")
        (tmp_path / "home/.gitconfig").write_text(f"[core]\n\texcludesFile = {tmp_path}/home/ignored\n")
        (tmp_path / "plan.pdf").write_text(SECRET)
        store.keep([str(tmp_path / "plan.pdf")])
    go(store)
    assert not [p for p in (store.root / "inbox").rglob("*") if p.is_file() and p.name != ".keep"]
    assert SECRET.encode() not in everything(store.root)


@pytest.mark.skipif(sys.platform == "darwin", reason="a Mac takes only names that are UTF-8")
def test_a_file_with_a_name_that_isnt_utf8_goes_too(store, ago):
    inbox = store.root / "inbox"
    with ago(200):
        (inbox / os.fsdecode(b"caf\xe9.txt")).write_text("from before")
        store.commit("old")
    with ago(5):
        (inbox / os.fsdecode(b"r\xe9sum\xe9.pdf")).write_text(SECRET)
        store.commit("new")
    go(store)
    assert os.listdir(os.fsencode(inbox)).count(b"caf\xe9.txt") == 1 and SECRET.encode() not in everything(store.root)
    assert not list(inbox.glob("*.pdf"))


def snapshot(root: Path) -> dict:
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}


def test_a_failure_halfway_leaves_everything_and_says_so(store, ago, tmp_path):
    folder = tmp_path / "home/.claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(store.root))
    folder.mkdir(parents=True)
    (folder / "one.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows((5, "p"), (4, "a"))))
    with ago(200):
        moved = store.file_note("notes", "Bike", "Red one").path
        store.file_note("notes", "Attic", "Old lamps")
        (store.root / "suggestions.json").write_text("[]")
        store.commit("suggestions")
    with ago(5):
        store.remember(f"The {SECRET} plan")
        store.refile(moved, "things")
        store.forget("notes/attic.md")
        errand = errands_root(store.root) / "new"
        errand.mkdir(parents=True)
        (errand / "run.json").write_text(json.dumps({"created": (NOW - timedelta(minutes=5)).isoformat()}))
        (store.root / "suggestions.json").write_text("not JSON")  # comes last, after what has gone back already
        (store.root / "notes/by-hand.md").write_text("not committed yet")
    was, untouched = snapshot(store.root), (store.root / "rules.md").stat().st_ctime_ns
    with pytest.raises(FilingError, match="suggestions.json.*nothing was forgotten"):
        go(store)
    assert snapshot(store.root) == was and (store.root / "rules.md").stat().st_ctime_ns == untouched
    assert SECRET in store._git("show", "HEAD:facts.md").stdout and "Forgot notes/attic.md" in store._git("log").stdout
    assert store._git("status", "--porcelain").stdout == "" and not forgotten.stretches()
    assert (folder / "one.jsonl").exists()
    store.unforget("notes/attic.md")
    (store.root / "suggestions.json").write_text("[]")
    assert "Forgotten: everything" in go(store) and SECRET.encode() not in everything(store.root)


def test_what_cant_be_put_back_still_loses_nothing(store, ago, monkeypatch):
    with ago(5):
        store.remember(f"The {SECRET} plan")
    def broken(*args):
        raise OSError("no space left")
    monkeypatch.setattr(forget, "_history", broken)
    monkeypatch.setattr(forget, "_put_back", broken)
    with pytest.raises(FilingError, match="its history still has everything") as told:
        go(store)
    store.commit("something filed before the owner sees it")
    subprocess.run(re.search(r"`(.*)`", str(told.value))[1].split(), check=True)
    assert SECRET in (store.root / "facts.md").read_text()


def test_one_thing_that_fails_after_it_doesnt_hold_up_the_rest(store, ago, monkeypatch):
    from black_box import presence
    with ago(5):
        store.remember(f"The {SECRET} plan")
    for minutes, state in ((5, "away"), (3, "active")):
        presence.record(state, NOW - timedelta(minutes=minutes))
    def broken(*args):
        raise OSError("not now")
    monkeypatch.setattr(forget, "_conversation", broken)
    said = go(store)
    assert "not all of it" in said and "Still there: what we said here (OSError: not now)" in said
    assert SECRET.encode() not in everything(store.root) and "away" not in presence.log_path().read_text()


def test_a_restored_folder_forgets_what_the_backup_brought_too(store, ago, tmp_path):
    with ago(5):
        store.file_note("notes", "Plan", f"the {SECRET} plan")
    bundle = tmp_path / "box.bundle"
    store._git("bundle", "create", "-q", str(bundle), "--all")
    subprocess.run(["git", "clone", "-q", str(bundle), str(tmp_path / "restored")], check=True)
    restored = Store(tmp_path / "restored")
    restored.remember("Something said since")
    assert "origin/main" in restored._git("branch", "-r").stdout
    go(restored)
    assert SECRET.encode() not in everything(restored.root) and "blue box" in (restored.root / "facts.md").read_text()


def test_branches_and_stashes_made_by_hand_lose_only_that_time(store, ago):
    with ago(200):
        store._git("checkout", "-q", "-b", "trial")
        store.file_note("notes", "Trial", "on a branch of its own")
        store._git("tag", "kept")
    with ago(5):
        store.file_note("notes", "Trial", f"the {SECRET} plan")
        store._git("tag", "newer")
        store._git("checkout", "-q", "main")
        store._git("branch", "-q", "new-one", "trial")
        (store.root / "facts.md").write_text(SECRET)
        store._git("-c", "user.name=x", "-c", "user.email=x@localhost", "stash")
    go(store)
    assert SECRET.encode() not in everything(store.root)
    assert "on a branch of its own" in store._git("show", "trial:notes/trial.md").stdout
    assert store._git("tag").stdout == "kept\n" and not store._git("stash", "list").stdout


def test_deleted_things_never_come_back(store, ago):
    with ago(200):
        store.file_note("notes", "Old secret", "private")
        store.add_rule("Bolt is travel")
        store.add_rule("Gym is health")
    with ago(5):
        store.forget("notes/old-secret.md")
        store.drop_rule("Bolt")
        store.file_note("notes", "Old secret too", "private as well")  # nearly the same: git would call it a rename
    go(store)
    assert not (store.root / "notes/old-secret.md").exists() and not (store.root / "notes/old-secret-too.md").exists()
    rules = (store.root / "rules.md").read_text()
    assert "Gym" in rules and "Bolt" not in rules


def test_a_deleted_fact_doesnt_come_back_for_another_in_its_place(store, ago):
    with ago(200):
        store.remember("The gate code sheet is with Maria")
    with ago(5):
        store.forget("facts.md", "gate code")
        store.remember("The gate code sheet is with Anton")  # nearly the same words, but a filing of its own
    go(store)
    facts = (store.root / "facts.md").read_text()
    assert "gate code" not in facts and "blue box" in facts


def test_a_deleted_receipt_doesnt_come_back(store, ago, tmp_path):
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"a photo")
    with ago(200):
        wrong = store.file_receipt(str(photo), "Corner Cafe", "2026-12-12", 45).path
        same = store.file_receipt("", "Barber", "2026-12-11", 12).path
        kept = store.file_receipt("", "Bakery", "2026-12-10", 3, category="food").path
        plan = store.file_doc(str(photo), "other", "Plan").path
    with ago(5):
        store.forget(wrong)
        store.file_receipt(str(photo), "Corner Cafe", "2026-12-12", 4.5)
        store.forget(same)
        store.file_receipt("", "Barber", "2026-12-11", 12)  # under the very same name
        store.forget(plan)
        store.file_doc(str(photo), "other", "Another plan")
        store.recategorise(kept, "treats")
    go(store)
    assert [(r["merchant"], r["category"]) for r in store.ledger()] == [("Bakery", "food")]
    assert [p.name for p in (store.root / "receipts").rglob("*.*") if p.name != ".keep"].count("receipts.csv") == 1
    assert sorted(store.rel(p) for p in (store.root / "receipts/2026").rglob("*.*")) == [kept]
    assert not list((store.root / "docs/other").glob("*"))


def test_what_was_deleted_and_brought_back_in_that_time_stays(store, ago, tmp_path):
    (tmp_path / "photo.jpg").write_bytes(b"a photo")
    with ago(200):
        path = store.file_receipt(str(tmp_path / "photo.jpg"), "Corner Cafe", "2026-12-12", 4.5).path
        store.remember("Likes jazz", about="people/sam")
        store.remember("Owns a bike", about="people/sam")
    was = snapshot(store.root)
    with ago(5):
        store.forget(path)
        store.unforget(path)
        store.forget("people/sam.md")
        store.unforget("people/sam.md")
        store.forget("facts.md", "blue box")
        store.unforget("facts.md")
        (store.root / "rules.md").rename(tmp_path / "rules.md")
        store.commit("by hand")
        (tmp_path / "rules.md").rename(store.root / "rules.md")
    go(store)
    assert snapshot(store.root) == was


def test_a_note_that_moved_comes_back_without_what_was_deleted_from_it(store, ago):
    with ago(200):
        note = store.file_note("notes", "Bike", "Red one\nThe lock's code is on the shelf").path
        store.remember("Has three gears", about=note[:-3])
    was = snapshot(store.root)
    with ago(5):
        there = store.refile(note, "things").path
        store.forget(there, "lock's code")
        store.file_note("things", "Bike", f"Lent for the {SECRET}")
        store.file_note("notes", "Bike", f"another {SECRET}")  # something else where it was
    go(store)
    assert (store.root / note).read_text() == was[Path(note)].decode().replace("The lock's code is on the shelf\n", "")
    assert not list((store.root / "things").glob("*.md")) and SECRET.encode() not in everything(store.root)
    assert (store.root / "facts.md").read_bytes() == was[Path("facts.md")]  # its link leads there again


def test_a_note_that_moved_comes_back_whichever_folder_it_went_to(store, ago):
    with ago(200):
        first, last = (store.file_note(kind, "Bike", "Red one").path for kind in ("lists", "things"))
    was = snapshot(store.root)
    with ago(5):
        store.refile(first, "projects")
        store.refile(last, "notes")
    go(store)
    assert snapshot(store.root) == was


def test_a_note_moved_and_edited_by_hand_isnt_lost(store, ago):
    with ago(200):
        note = store.file_note("notes", "Bike", "Red one").path
    was = snapshot(store.root)
    (store.root / note).rename(store.root / "things/bike.md")
    with (store.root / "things/bike.md").open("a") as fh:
        fh.write(f"Lent for the {SECRET}\n")
    go(store)
    assert snapshot(store.root) == was


def test_a_file_moved_by_hand_goes_back_or_stays_by_when_that_was(store, ago, monkeypatch):
    with ago(200):
        for name in ("One", "Two"):
            store.file_note("notes", name, f"note {name}")
    earlier = store.root / "projects/one.md"
    (store.root / "notes/one.md").rename(earlier)
    (store.root / "notes/two.md").rename(store.root / "projects/two.md")
    monkeypatch.setattr(forget, "changed_at", lambda p: NOW - timedelta(minutes=60 if p == earlier else 1))
    go(store)
    assert earlier.exists() and not (store.root / "notes/one.md").exists()
    assert (store.root / "notes/two.md").exists() and not (store.root / "projects/two.md").exists()


def test_a_note_moved_in_that_time_goes_back(store, ago):
    with ago(200):
        note = store.file_note("notes", "Bike", "Red one").path
    with ago(5):
        store.refile(store.refile(note, "things").path, "projects", "The red bike")
    go(store)
    assert "Red one" in (store.root / note).read_text()
    assert not list((store.root / "projects").glob("*.md")) and not list((store.root / "things").glob("*.md"))


def test_setup_and_settings_are_not_memory(store, ago):
    with ago(5):
        (store.root / "AGENTS.md").write_text("new rules")
        (store.root / "schedule.json").write_text('{"brief": {"at": "07:30"}}')
        store.commit("settings")
    go(store)
    assert (store.root / "AGENTS.md").read_text() == "new rules" and "07:30" in (store.root / "schedule.json").read_text()


def test_a_hand_edit_from_before_that_was_committed_since_stays(store, ago, monkeypatch):
    edited = store.root / "notes/mine.md"
    edited.write_text("written an hour ago")
    monkeypatch.setattr(forget, "changed_at", lambda p: NOW - timedelta(minutes=60 if p == edited else 1))
    with ago(5):
        store.remember(f"The {SECRET} plan")  # its commit sweeps the hand edit in
    go(store)
    assert edited.read_text() == "written an hour ago" and SECRET.encode() not in everything(store.root)


def test_reminders_made_then_go_and_others_keep_their_state(store, ago):
    def item(n, minutes, **more):
        return {"id": n, "text": n, "when": (NOW + timedelta(days=1)).isoformat(timespec="minutes"), "done": False,
                "created": (NOW - timedelta(minutes=minutes)).isoformat(timespec="minutes"), **more}
    file = store.root / "reminders.json"
    with ago(200):
        file.write_text(json.dumps([item("fired", 250), item("moved", 250), item("cancelled", 250)]))
        store.commit("reminders")
    with ago(5):
        moved = item("moved", 250, text=SECRET, when=(NOW + timedelta(days=9)).isoformat(timespec="minutes"))
        file.write_text(json.dumps([item("fired", 250, done=True), moved, item(SECRET, 5)]))
        store.commit("more")
    assert "1 reminder)" in go(store)
    left = {r["id"]: r for r in json.loads(file.read_text())}
    assert set(left) == {"fired", "moved"} and left["fired"]["done"]
    assert left["moved"] == item("moved", 250)


def test_mail_and_day_records_lose_only_that_time(store, ago):
    day = NOW.date()
    def row(minutes, **more):
        return json.dumps({"time": (NOW - timedelta(minutes=minutes)).isoformat(timespec="seconds"), **more}) + "\n"
    mail = store.root / "mail/2026/x.jsonl"
    shell = store.root / f"senses/shell/{day}.jsonl"
    claude = store.root / f"senses/claude/{day}.jsonl"
    with ago(5):
        for f in (mail, shell, claude):
            f.parent.mkdir(parents=True, exist_ok=True)
        mail.write_text(row(30, subject="kept") + row(5, subject=SECRET))
        shell.write_text(row(4, text=SECRET))
        times = [(NOW - timedelta(minutes=m)).isoformat(timespec="seconds") for m in (40, 30, 5)]
        claude.write_text(row(40, text="first", data={"times": times, "prompts": 3, "later": ["second", SECRET],
                                                      "until": times[2][:16]}))
        store.commit("records")
    said = go(store)
    assert SECRET.encode() not in everything(store.root) and "1 email" in said and "stay in Gmail" in said
    assert "kept" in mail.read_text() and not shell.exists()
    session = json.loads(claude.read_text())["data"]
    assert session["later"] == ["second"] and session["prompts"] == 2 and len(session["times"]) == 2


def test_a_line_separator_in_a_title_breaks_no_record(store, ago):
    def row(minutes, text):
        at = (NOW - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        return json.dumps({"time": at, "text": text}, ensure_ascii=False) + "\n"
    browser = store.root / f"senses/browser/{NOW.date()}.jsonl"
    browser.parent.mkdir(parents=True, exist_ok=True)
    with ago(200):
        browser.write_text(row(300, "Garden sheds\u2028and how to build them") + '{"time": "cut off by a power c\n')
        store.commit("records")
    kept = browser.read_text()
    with ago(5):
        browser.write_text(kept + row(100, "Roofs\u2028and felt") + row(5, f"The {SECRET}\u2028plan") + f"{{{SECRET}\n")
        store.commit("records")
    go(store)
    assert browser.read_text() == kept + row(100, "Roofs\u2028and felt") and SECRET.encode() not in everything(store.root)


def test_a_line_separator_in_a_message_doesnt_keep_it(store, tmp_path):
    folder = tmp_path / "home/.claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(store.root))
    folder.mkdir(parents=True)
    old, new = rows((30, "p"), (29, "a")), rows((5, "p"))
    old[0]["message"]["content"], new[0]["message"]["content"] = "one\u2028two", f"the {SECRET}\u2028plan"
    (folder / "one.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in old + new))
    go(store)
    assert [json.loads(x) for x in (folder / "one.jsonl").read_text().split("\n") if x] == old


def test_it_is_not_collected_again(store, monkeypatch):
    go(store)
    def events(day, home):
        return [Event(NOW - timedelta(minutes=30), "shell", "ran", "before"), Event(NOW - timedelta(minutes=5), "shell",
                                                                                  "ran", SECRET)]
    from black_box.senses import shell
    monkeypatch.setattr(shell, "collect", events)
    assert [e.text for e in senses.run_all(NOW.date())["shell"]] == ["before"]
    assert SECRET not in forgotten.path().read_text() and forgotten.path().stat().st_mode & 0o077 == 0


def test_other_chats_prompts_from_then_stay_out_of_the_diary(store, tmp_path):
    home = tmp_path / "home"
    folder = home / ".claude/projects/-work"
    folder.mkdir(parents=True)
    def prompt(minutes, text):
        at = (NOW - timedelta(minutes=minutes)).astimezone().isoformat()
        return json.dumps({"type": "user", "timestamp": at, "cwd": "/work", "message": {"content": text}}) + "\n"
    (folder / "a.jsonl").write_text(prompt(15, "before") + prompt(5, SECRET))
    go(store, home=home)
    from black_box.senses import claude
    found = claude.collect((NOW - timedelta(minutes=15)).date(), home)
    assert len(found) == 1 and found[0].data["prompts"] == 1 and SECRET not in found[0].to_json()
    assert SECRET in (folder / "a.jsonl").read_text()  # another project's conversation is never touched


def rows(*items):
    """(minutes ago, kind) → transcript lines. p: what you typed, a: Claude, t: a tool's result, q: the queue, n: a
    line without a time."""
    out = []
    for minutes, kind in items:
        at = (NOW - timedelta(minutes=minutes)).astimezone().isoformat()
        out.append({"p": {"type": "user", "timestamp": at, "message": {"content": f"said {minutes}"}},
                    "a": {"type": "assistant", "timestamp": at, "message": {"content": []}},
                    "t": {"type": "user", "timestamp": at, "message": {"content": [{"type": "tool_result"}]}},
                    "q": {"type": "queue-operation", "timestamp": at, "content": f"said {minutes}"},
                    "n": {"type": "last-prompt"}}[kind])
    return out


@pytest.mark.parametrize("items, cut", [
    ([(30, "q"), (30, "p"), (29, "a")], None),
    ([(30, "p"), (29, "a"), (28, "n"), (5, "q"), (5, "p"), (4, "a")], 3),  # a clean cut between turns
    ([(30, "p"), (29, "a"), (11, "q"), (11, "p"), (9, "t"), (8, "a"), (5, "p")], 2),  # a turn under way goes whole
    ([(5, "q"), (5, "p"), (4, "a")], 0),
    ([(11, "p"), (9, "a")], 0)])
def test_where_the_conversation_is_cut(items, cut):
    assert cut_at(rows(*items), NOW - timedelta(minutes=10)) == cut


def test_the_chats_conversation_and_files_go(store, tmp_path):
    claude, files = tmp_path / "home/.claude", tmp_path / "files"
    folder = claude / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(store.root))
    (folder / "one/tool-results").mkdir(parents=True)
    (folder / "one/tool-results/x.txt").write_text(SECRET)
    files.mkdir()
    (files / "photo.jpg").write_text(SECRET)
    os.utime(files / "photo.jpg", (1, 1))  # a photo's own date says nothing about when it was sent
    old = rows((30, "p"), (29, "a"))
    (folder / "one.jsonl").write_text("".join(json.dumps(r) + "\n" for r in old + rows((5, "q"), (5, "p"), (4, "a"))))
    (folder / "two.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows((5, "p"), (4, "a"))))
    said = go(store, chat_files=files)
    assert "what we said here" in said
    assert [json.loads(x) for x in (folder / "one.jsonl").read_text().splitlines()] == old
    assert not (folder / "two.jsonl").exists() and not list(files.iterdir())
    assert not (folder / "one/tool-results/x.txt").exists()


def test_errands_from_then_are_stopped_and_deleted(store, monkeypatch):
    monkeypatch.setattr(forget, "STOP_WAIT", 5)
    root = errands_root(store.root)
    for name, minutes in (("old", 90), ("new", 5)):
        (root / name).mkdir(parents=True)
        (root / name / "run.json").write_text(json.dumps({"created": (NOW - timedelta(minutes=minutes)).isoformat()}))
        (root / name / "status.json").write_text(json.dumps({"state": "done"}))
    runner = subprocess.Popen(["sh", "-c", f"while [ ! -e '{root}/new/stop' ]; do sleep 0.05; done"])
    (root / "new/status.json").write_text(json.dumps({"state": "running", "pid": runner.pid}))
    import threading
    threading.Thread(target=runner.wait, daemon=True).start()  # so it doesn't linger as a zombie
    assert "1 errand" in go(store)
    assert (root / "old").exists() and not (root / "new").exists() and runner.wait(5) == 0


def test_an_errand_that_wont_stop_means_nothing_is_forgotten_yet(store, monkeypatch):
    monkeypatch.setattr(forget, "STOP_WAIT", 0.1)
    folder = store.root / "errands/new"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"created": NOW.isoformat()}))
    (folder / "status.json").write_text(json.dumps({"state": "running", "pid": os.getpid()}))
    with pytest.raises(FilingError, match="nothing was forgotten yet"):
        go(store)
    assert folder.exists() and not forgotten.path().exists()


def test_presence_keeps_only_how_things_are_now(store):
    from black_box import presence
    for minutes, state in ((60, "active"), (6, "away"), (3, "active")):
        presence.record(state, NOW - timedelta(minutes=minutes))
    go(store, now=NOW)
    left = [json.loads(x) for x in presence.log_path().read_text().splitlines()]
    assert [(r["state"], r["time"]) for r in left] == [("active", (NOW - timedelta(minutes=60)).isoformat()),
                                                       ("active", NOW.isoformat())]


def test_the_search_index_holds_nothing_of_it(store, ago):
    from black_box.index import DB_NAME, Index
    with ago(5):
        store.file_note("notes", "Plan", f"the {SECRET} plan")
    index = Index(store.root)
    index.update()
    assert index.search(SECRET)
    index.close()
    go(store)
    assert not any(SECRET.encode() in p.read_bytes() for p in store.root.glob(DB_NAME + "*"))
    index = Index(store.root)
    assert index.search("blue box") and not index.search(SECRET)


def test_a_search_index_that_cant_be_cleared_goes_whole(store, ago, monkeypatch):
    from black_box.index import DB_NAME, Index
    with ago(5):
        store.file_note("notes", "Plan", f"the {SECRET} plan")
    index = Index(store.root)
    index.update()
    index.close()
    def broken(self):
        raise OSError("not now")
    with monkeypatch.context() as m:
        m.setattr(Index, "update", broken)
        assert "Forgotten: everything" in go(store)
    assert not list(store.root.glob(DB_NAME + "*"))
    index = Index(store.root)
    index.update()
    assert index.search("blue box")


def test_yesterdays_page_written_since_is_written_again_without_it(store, ago):
    """Just after midnight, with the diary already written: the page goes and is made again from what is left."""
    midnight = datetime.combine(NOW.date(), datetime.min.time())
    now = midnight + timedelta(minutes=5)
    yesterday = midnight.date() - timedelta(days=1)
    page = store.root / f"journal/{yesterday:%Y/%m}/{yesterday}.md"
    kept = store.root / "journal/2026/01/2026-01-05.md"
    minutes = (NOW - now).total_seconds() / 60
    with ago(minutes + 200):
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text("an old day")
        (store.root / "timeline.html").write_text(SECRET)
        store.commit("old page")
    with ago(minutes + 2):
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"You talked about {SECRET}")
        store.commit("journal")
    said = go(store, now=now)
    assert SECRET not in page.read_text() and kept.read_text() == "an old day"
    assert "journal again" in said and SECRET not in (store.root / "timeline.html").read_text()
    assert SECRET.encode() not in everything(store.root)


def test_a_long_time_needs_a_yes(store, ago):
    with ago(5):
        store.remember(f"The {SECRET} plan")
    said = go(store, "10 days")
    assert "!forget 10 days yes" in said and SECRET in (store.root / "facts.md").read_text()
    with pytest.raises(FilingError, match="no history from before"):
        go(store, "10 days yes")
    assert SECRET in (store.root / "facts.md").read_text()


def test_a_day_and_more_with_a_yes(tmp_path, ago):
    store = Store(tmp_path / "box")
    with ago(60 * 24 * 40):
        store.init()
    with ago(60 * 24 * 3):
        store.remember(f"The {SECRET} plan")
    assert "Forgotten" in go(store, "10 days yes") and SECRET.encode() not in everything(store.root)


def test_the_time_counts_from_when_it_was_sent(store, ago):
    with ago(12):
        store.remember(f"The {SECRET} plan")
    go(store, asked=NOW - timedelta(minutes=5))  # sent while Claude was busy, run five minutes later
    assert SECRET not in (store.root / "facts.md").read_text()


def test_twice_in_a_row(store, ago):
    with ago(200):
        store.file_note("notes", "Early", "stays")
    with ago(5):
        store.remember(f"The {SECRET} plan")
    go(store)
    store.remember("Something new")
    time.sleep(1.1)
    assert "nothing was filed then" in go(store, "1 second")
    assert "Something new" in (store.root / "facts.md").read_text() and (store.root / "notes/early.md").exists()


def test_backups_made_since_go_and_the_folder_is_left_alone_when_there_are_none(store, ago, tmp_path):
    from black_box import backup
    folder = tmp_path / "backups"
    folder.mkdir()
    old, new = (folder / f"black-box-{NOW - timedelta(minutes=m):%Y%m%d-%H%M%S}.bundle.gpg" for m in (60, 5))
    old.touch(), new.touch()
    backup._note(at=(NOW - timedelta(minutes=60)).isoformat())
    forget_period(store, ["10m"], Config(backup_dir=str(folder)))
    assert new.exists()  # by what is noted there was none since, so nothing was looked at
    backup._note(at=(NOW - timedelta(minutes=5)).isoformat())
    forget_period(store, ["10m"], Config(backup_dir=str(folder)))
    assert old.exists() and not new.exists()


def test_mail_from_then_that_arrives_late_is_not_filed(store):
    assert not forgotten.covers(NOW)
    forgotten.add(NOW - timedelta(minutes=10), NOW)
    assert forgotten.covers(NOW - timedelta(minutes=5)) and forgotten.covers((NOW - timedelta(minutes=5)).astimezone())
    assert not forgotten.covers(NOW - timedelta(minutes=11))


def test_lines_changed_go_back_and_lines_deleted_stay_deleted():
    assert before("a\nb\nc\n", "a\nc\nnew\n") == "a\nc\n"
    assert before("a\nb\nc\n", "a\nB!\nc\n") == "a\nb\nc\n"


@pytest.mark.parametrize("old, new, changed", [
    ("- [ ] milk", "- [x] milk", True),
    ("- [ ] milk", "- [ ] oat milk, two of them", True),
    ("- [ ] milk", "- [ ] batteries", False),
    ("- [ ] car", "- [ ] carpet cleaner for the hall", False),
    ("买牛奶", "买牛奶和面包", True),
    ("买牛奶", "修自行车", False),
    ("- 2026-12-01: Likes jazz ([[people/sam]])", "- 2026-12-01: Likes jazz ([[projects/the-band-of-sam]])", True),
    ("- 2026-12-01: The gate code sheet is with Maria", "- 2026-12-01: Buy a ladder", False),
    ("The plumber comes on Monday at nine", "The plumber comes on Friday at nine", True),
    ('title: "Bike"', 'title: "The one in the shed"', True),
    ("## 2026-12-01", "## 2026-12-02", False)])
def test_a_changed_line_is_told_from_another_one(old, new, changed):
    assert before(f"top\n{old}\nend\n", f"top\n{new}\nend\n") == (f"top\n{old}\nend\n" if changed else "top\nend\n")


def test_lines_are_followed_through_every_version():
    old = "- [ ] milk\n- [ ] eggs\n"
    assert before(old, "- [ ] eggs\n", "- [ ] milk chocolate\n- [ ] eggs\n") == "- [ ] eggs\n"  # deleted, then another
    assert before(old, "- [x] milk\n- [ ] eggs\n", "- [ ] eggs\n", "- [x] milk\n- [ ] eggs\n") == old  # and brought back
    assert before(old, "- [ ] eggs\n- [ ] milk\n") == old  # only in another order
    assert before(old, "") == "" and before(old) == old


def test_the_command_and_who_may_run_it(store, ago, monkeypatch, capsys):
    with ago(5):
        store.remember(f"The {SECRET} plan")
    monkeypatch.setenv("CLAUDECODE", "1")
    assert main(["--data", str(store.root), "forget", "10", "minutes"]) == 1
    assert "only the owner" in capsys.readouterr().out.lower() and SECRET in (store.root / "facts.md").read_text()
    monkeypatch.delenv("CLAUDECODE")
    assert main(["--data", str(store.root), "forget", "10", "bananas"]) == 1
    assert "nothing was forgotten" in capsys.readouterr().out
    monkeypatch.setenv("WRONG_NUMBER_ASKED_AT", str(time.time()))
    assert main(["--data", str(store.root), "forget", "10", "minutes"]) == 0
    assert "Forgotten" in capsys.readouterr().out and SECRET not in (store.root / "facts.md").read_text()
