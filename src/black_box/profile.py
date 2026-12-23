"""me.md: a profile of the owner, kept up to date, that every session in the data folder reads first.

It is written by Claude from what black-box has: the owner's projects, the names of documents on the drive and
in Obsidian, recent journal pages, facts and people. An existing me.md is passed in and updated, never thrown
away, and anything under "## Corrections" is kept word for word: that is where the owner fixes it.
"""

from __future__ import annotations

import logging
import re
import tomllib
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from . import usage
from .config import Config, write_whole
from .diarist import ask_claude
from .redact import redact
from .store import Store, front_matter, read_front_matter

log = logging.getLogger(__name__)
LIMIT = 60000
PROFILE_TIMEOUT = 600  # a long read: it runs in the background on Sundays

PROMPT = """You maintain a private profile of the owner of this computer, kept in a file called me.md. Every
assistant that helps them reads it first, so it should let a stranger understand who they are and what they
mean when they say "the thesis", "the site" or "Elena".

{existing}Below is what is known now. Write the whole of me.md again, updated.

- Sections, leaving out any with nothing to say: Who you are; Work and study; Projects (one line each: what it is
  and how active); People (one line each); Places; Routines (when you work, sleep, what weekends look like);
  Interests; How you like things done; Open questions.
- Open questions: at most three things worth asking the owner that nothing below answers. First look for the answer in
  their notes, facts, documents, messages and journal, and put what you find in its section instead. A question from the
  current profile that is answered now goes, and so does one that no longer matters.
- What the owner wrote themselves (messages, facts, notes) counts for more than what the computer recorded, and newer for
  more than older. Say places by town: no street addresses, phone numbers or account details.
- Second person ("You study..."), British English, plain, no em dashes. Facts only: say "seems" when inferring.
- Keep anything still true from the current profile. Keep the "## Corrections" section exactly as it is, at the
  end, and let it win over anything else.
- Markdown only, starting with "# About you". At most about 700 words, not counting Corrections.

{material}
"""


def write_profile(store: Store, cfg: Config, home: Path | None = None) -> str:
    home = home or Path.home()
    path = store.root / "me.md"
    existing = read_front_matter(path.read_text(encoding="utf-8"))[1] if path.exists() else ""
    material = gather(store, cfg, home)
    with usage.job("profile"):
        text = ask_claude(PROMPT.format(
            existing=f"The current me.md:\n\n{existing}\n\n" if existing else "",
            material=material[:LIMIT]), cfg.extra.get("profile_model", cfg.diary_model), timeout=PROFILE_TIMEOUT)
    if not text.strip():
        return "The profile couldn't be written (Claude didn't answer). me.md is unchanged."
    text = re.sub(r"^## Corrections\s*$.*", "", text.strip(), flags=re.MULTILINE | re.DOTALL).rstrip()
    with store.locked():
        # Read the corrections again now: you may have added one while Claude was writing. Yours always win.
        corrections = _corrections(path) or ("## Corrections\n\nWrite here anything above that is wrong. It is "
                                             "kept as you write it.")
        write_whole(path, front_matter({"kind": "profile", "updated": date.today().isoformat()}) + text + "\n\n"
                    + corrections + "\n")
        store.commit("Profile updated")
    return f"Wrote {path}"


def _corrections(path: Path) -> str:
    if not path.exists():
        return ""
    _, body = read_front_matter(path.read_text(encoding="utf-8"))
    m = re.search(r"^## Corrections\s*$.*", body, re.MULTILINE | re.DOTALL)
    return m.group(0).strip() if m else ""


def gather(store: Store, cfg: Config, home: Path) -> str:
    parts: list[str] = []
    own = home / "user-profile.md"
    if own.is_file():
        parts.append("The owner's own notes about themselves (user-profile.md):\n"
                     + redact(own.read_text(encoding="utf-8", errors="replace")[:8000]))
    projects = []
    for base in ("Apps", "Projects"):
        folder = home / base
        if not folder.is_dir():
            continue
        for child in sorted(folder.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            projects.append(f"- {child.name}: {_readme_line(child)}")
    if projects:
        parts.append("Project folders (~/Apps, ~/Projects) and the first line of each README:\n"
                     + "\n".join(projects[:80]))
    parts += _own_words(store, home)
    journal = sorted((store.root / "journal").rglob("*.md"))[-14:]
    if journal:
        pages = []
        for page in journal:
            _, body = read_front_matter(page.read_text(encoding="utf-8", errors="replace"))
            pages.append(body.split("## Activity")[0].strip()[:2500])
        parts.append("Recent journal pages:\n\n" + "\n\n".join(pages))
    facts = store.root / "facts.md"
    if facts.exists():
        lines = facts.read_text(encoding="utf-8").splitlines()[-80:]
        parts.append("Facts the owner asked to be remembered:\n" + "\n".join(lines))
    rules = store.root / "rules.md"
    if rules.exists():
        parts.append("The owner's filing rules:\n" + rules.read_text(encoding="utf-8")[:3000])
    drive = _drive_summary(store, cfg)  # last: it is long, and says least about them
    if drive:
        parts.append(drive)
    return "\n\n".join(parts)


NOTES = ("people", "projects", "notes", "places", "things", "lists")
MESSAGE_DAYS = 14


def _own_words(store: Store, home: Path) -> list[str]:
    """What the owner told black-box: their notes, the documents they filed, what they wrote lately, where they live and
    where they are."""
    from . import travel, trips
    from .config import config_dir
    from .diarist import chat_messages, errands_on

    parts = []
    notes = []
    for kind in NOTES:
        for path in sorted((store.root / kind).glob("*.md")):
            if path.name == "errands.md":
                continue  # told below, in short
            fields, body = read_front_matter(path.read_text(encoding="utf-8", errors="replace"))
            notes.append(f"{kind}/{fields.get('title') or path.stem}: {' '.join(body.split())[-1200:]}")
    if notes:
        parts.append("The owner's notes (the end of each):\n" + "\n".join(notes)[:16000])
    docs = []
    for path in sorted((store.root / "docs").rglob("*.md")):
        fields, body = read_front_matter(path.read_text(encoding="utf-8", errors="replace"))
        docs.append(f"- {fields.get('date')}, {fields.get('title') or path.stem}: {' '.join(body.split())[:300]}")
    if docs:
        parts.append("Documents the owner filed:\n" + "\n".join(docs[-40:]))
    wrote, errands = [], []
    for back in range(MESSAGE_DAYS, -1, -1):
        day = date.today() - timedelta(days=back)
        wrote += [f"- {day.isoformat()}: {text[:200]}" for _, text in chat_messages(store.root, day, home)
                  if len(text) > 12]
        errands += [f"- {day.isoformat()}: {e['request']}: {e['outcome']}" for e in errands_on(store, day)]
    if wrote:
        parts.append("What the owner wrote to black-box lately:\n" + "\n".join(wrote[-120:]))
    if errands:
        parts.append("Errands black-box ran for them:\n" + "\n".join(errands[-30:]))
    lives = []
    try:
        for place, address in (tomllib.loads((config_dir() / "errand.toml").read_text(encoding="utf-8")).get("address")
                               or {}).items():
            lives.append(f"{place}: {address}")
    except (OSError, ValueError, AttributeError):
        pass
    if lives:
        parts.append("The addresses the owner gives on forms (say the town only): " + "; ".join(lives))
    now = datetime.now()
    try:
        away = [f"{o['place']} from {o['from'][:10]} to {o['leaves'][:10]}" for o in trips.coming(store.root, now)]
        parts.append(f"Today is {now:%A %d %B %Y}. Home is {travel.place_of(travel.zone_name(travel.pc_zone()))}."
                     + (f" Away: {', '.join(away)}." if away else ""))
    except Exception:  # noqa: BLE001 - the profile can do without
        log.exception("the trips couldn't be read for the profile")
    return [redact(p) for p in parts]


def _readme_line(folder: Path) -> str:
    for name in ("README.md", "readme.md", "README.txt", "README"):
        path = folder / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            text = re.sub(r"^#.*$", "", text, flags=re.MULTILINE)
            para = next((p.strip() for p in text.split("\n\n") if p.strip() and not p.strip().startswith(("```",
                                                                                                         "[!", "<"))),
                        "")
            return " ".join(para.split())[:200]
    return "(no README)"


def _drive_summary(store: Store, cfg: Config) -> str:
    db = store.root / ".drive.db"
    if not db.exists():
        return ""
    import sqlite3

    con = sqlite3.connect(db)
    rows = con.execute("SELECT path, mtime FROM files").fetchall()
    con.close()
    if not rows:
        return ""
    tops = Counter(p.split("/")[0] for p, _ in rows if "/" in p)
    import time

    recent_cut = time.time() - 365 * 86400
    docs = [p for p, m in sorted(rows, key=lambda r: -r[1])
            if Path(p).suffix.lower() in (".pdf", ".docx", ".md", ".pages", ".pptx", ".txt") and m > recent_cut]
    obsidian = [Path(p).stem for p, _ in rows if p.startswith("Obsidian/") and p.endswith(".md")]
    out = ["Top folders on the owner's iCloud Drive (files in each): "
           + ", ".join(f"{t} ({n})" for t, n in tops.most_common(30))]
    if obsidian:
        out.append("Obsidian note titles: " + ", ".join(obsidian[:150]))
    if docs:
        out.append("Documents changed in the last year, newest first:\n" + "\n".join(f"- {d}" for d in docs[:150]))
    return "\n".join(out)
