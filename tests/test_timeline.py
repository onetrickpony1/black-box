"""The timeline page lists the journal's days, newest first, and keeps their text safe as HTML."""

from black_box.store import Store
from black_box.timeline import write_timeline


def test_the_timeline_lists_days_newest_first(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    for day, text in (("2026-11-30", "You wrote <script>alert(1)</script>."), ("2026-12-01", "You built **it**.")):
        page = store.root / "journal" / day[:4] / day[5:7] / f"{day}.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f'---\ndate: "{day}"\n---\n# Day {day}\n\n## What you did\n\n{text}\n')
    html = write_timeline(store).read_text()
    assert html.index("Day 2026-12-01") < html.index("Day 2026-11-30")
    assert "<strong>it</strong>" in html and "<script>alert(1)" not in html
    assert "December 2026" in html and "November 2026" in html


def test_the_timeline_drops_unsafe_links_and_odd_files(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    (store.root / ".gitignore").write_text(".index.db\n")  # a folder from before the page existed
    (store.root / "journal").mkdir(exist_ok=True)
    (store.root / "journal/README.md").write_text("# not a day\n")
    page = store.root / "journal/2026/12/2026-12-01.md"
    page.parent.mkdir(parents=True)
    page.write_text("# Day\n\n[docs](javascript:alert(1)) [ok](https://a.com) ![x](http://tracker/p.png) `a<b`\n")
    html = write_timeline(store).read_text()
    assert "javascript:" not in html and 'href="https://a.com"' in html and "tracker" not in html
    assert "<code>a&lt;b</code>" in html
    assert "timeline.html" in (store.root / ".gitignore").read_text()


def test_a_committed_timeline_is_untracked(tmp_path):
    import subprocess

    store = Store(tmp_path / "box")
    store.init()
    (store.root / ".gitignore").write_text(".index.db\n")
    (store.root / "timeline.html").write_text("old")
    store.commit("an older black-box committed the page")
    write_timeline(store)
    tracked = subprocess.run(["git", "ls-files", "timeline.html"], cwd=store.root, capture_output=True, text=True, check=True)
    assert tracked.stdout == ""
    status = subprocess.run(["git", "status", "--porcelain"], cwd=store.root, capture_output=True, text=True, check=True)
    assert status.stdout == ""


def test_a_page_tracked_while_already_listed_is_untracked_alone(tmp_path):
    import subprocess

    store = Store(tmp_path / "box")
    store.init()
    (store.root / "timeline.html").write_text("old")
    subprocess.run(["git", "add", "-f", "timeline.html"], cwd=store.root, check=True)
    store.commit("committed by an older version")
    (store.root / "facts.md").write_text("an edit in progress\n")
    write_timeline(store)
    out = subprocess.run(["git", "status", "--porcelain"], cwd=store.root, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "M facts.md"  # untracked, and the edit wasn't swept into that commit


def test_the_activity_list_is_folded_under_the_story_and_shown_when_it_is_all_there_is(tmp_path):
    store = Store(tmp_path / "box")
    store.init()
    folder = store.root / "journal/2026/12"
    folder.mkdir(parents=True)
    counted = "## Activity\n\n- Commits: 3\n- The computer on its own:\n  - photo-sync ran once (10:00)\n"
    (folder / "2026-12-02.md").write_text(f"# Wednesday\n\n## What you did\n\nYou read.\n\n### Garden\n\nDug.\n\n{counted}")
    (folder / "2026-12-01.md").write_text(f"# Tuesday\n\nNothing you did was recorded on this day.\n\n{counted}")
    (folder / "2026-02-30.md").write_text("# No such day\n")
    html = write_timeline(store).read_text()
    told, bare = html.split("<article")[1:]
    assert "<details" in told and "What you did" not in told and "Garden" in told
    assert "<details" not in bare.split("</main>")[0] and "Commits: 3" in bare
    assert told.count("<ul>") == 2  # the jobs stay a list within the list
    assert "No such day" not in html and "2 days, 1 Dec 2026 to 2 Dec 2026" in html
