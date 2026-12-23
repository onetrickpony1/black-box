"""`black-box timeline`: one HTML page of your days, newest first, made from the journal. No server: open the file.

The page is made again each time and isn't committed. It holds what the journal holds, so it stays on your
computer like the rest of the data folder.
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime
from pathlib import Path

from .config import write_whole
from .store import GIT_ID, Store, plural, read_front_matter

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>black-box timeline</title>
<style>
:root {{ color-scheme: light dark; --ink: #1d1d1f; --muted: #6e6e73; --line: #e0e0e5; --paper: #fbfbfd; --link: #0057b8; }}
@media (prefers-color-scheme: dark) {{ :root {{ --ink: #f2f2f7; --muted: #98989d; --line: #2c2c2e; --paper: #111113;
  --link: #7db7ff; }} }}
body {{ margin: 0; background: var(--paper); color: var(--ink); font: 16px/1.55 system-ui, sans-serif; }}
main {{ max-width: 42rem; margin: 0 auto; padding: 1.5rem 1.25rem 4rem; overflow-wrap: anywhere; }}
a {{ color: var(--link); }}
header h1 {{ font-size: 1.1rem; margin: 0 0 .25rem; }}
header p, #none {{ color: var(--muted); margin: 0 0 1rem; font-size: .9rem; }}
input {{ width: 100%; box-sizing: border-box; padding: .6rem .8rem; border: 1px solid var(--line); border-radius: 8px;
        background: transparent; color: inherit; font: inherit; }}
nav {{ display: flex; flex-wrap: wrap; gap: 0 1rem; margin: .75rem 0 0; font-size: .9rem; }}
nav a {{ padding: .4rem 0; }}
section h2 {{ font-size: .9rem; font-weight: 600; color: var(--muted); margin: 2rem 0 .5rem; }}
article {{ border-top: 1px solid var(--line); padding: 1.1rem 0; scroll-margin-top: .5rem; content-visibility: auto;
          contain-intrinsic-size: auto 20rem; }}
article h3 {{ font-size: 1.1rem; margin: 0 0 .5rem; }}
article h3 a {{ color: inherit; text-decoration: none; }}
article h4, article h5, article h6 {{ font-size: 1rem; margin: 1rem 0 .3rem; }}
article p {{ margin: .4rem 0; }}
article ul, article ol {{ padding-left: 1.2rem; margin: .3rem 0; }}
summary {{ color: var(--muted); font-size: .9rem; padding: .5rem 0; cursor: pointer; }}
details {{ font-size: .9rem; }}
code {{ font-size: .9em; }}
pre {{ white-space: pre-wrap; }}
[hidden] {{ display: none !important; }}
</style></head><body><main>
<header><h1>black-box timeline</h1><p>{count}. Made {made}.</p></header>
<input id="q" type="search" placeholder="Find days with a word" aria-label="Find days with a word">
{months}
<p id="none" hidden>No day has that.</p>
{days}
</main>
<script>
const q = document.getElementById('q');
const plain = s => s.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, '');
let days;
q.addEventListener('input', () => {{
  days = days || [...document.querySelectorAll('article')].map(a => {{
    const more = a.querySelector('details[data-more]');
    return {{ a, more, text: plain(a.textContent), last: more ? plain(more.textContent) : '' }};
  }});
  const words = plain(q.value).split(/\\s+/).filter(Boolean);
  let shown = 0;
  for (const d of days) {{
    d.a.hidden = !words.every(w => d.text.includes(w));
    shown += !d.a.hidden;
    if (d.more) d.more.open = words.length > 0 && !d.a.hidden && words.some(w => d.last.includes(w));
  }}
  document.querySelectorAll('section').forEach(s => s.hidden = !s.querySelector('article:not([hidden])'));
  document.querySelectorAll('nav').forEach(n => n.hidden = words.length > 0);
  document.getElementById('none').hidden = shown > 0;
}});
</script></body></html>
"""


DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _safe(page: str) -> str:
    """Only web and in-page links survive (a journal line could carry a javascript: link from a page title), no
    picture loads anything, and code shows its text once escaped, not twice."""
    page = re.sub(r"<img\b[^>]*?alt=\"([^\"]*)\"[^>]*>", r"\1", page)
    page = re.sub(r"<img\b[^>]*>", "", page)
    page = re.sub(r'href="(?!https?://|#)[^"]*"', 'href="#"', page, flags=re.IGNORECASE)
    return re.sub(r"<code>(.*?)</code>", lambda m: f"<code>{m.group(1).replace('&amp;', '&')}</code>", page,
                  flags=re.DOTALL)


def _ignore(store: Store) -> None:
    """Keeps the page out of git in data folders made before it existed, and stops tracking a copy that was
    committed before the folder ignored it."""
    import subprocess

    with store.locked():
        ignore = store.root / ".gitignore"
        lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
        listed = "timeline.html" in lines
        if not listed:
            ignore.write_text("\n".join([*lines, "timeline.html"]) + "\n", encoding="utf-8")
        if not (store.root / ".git").exists():
            return

        def git(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["git", *args], cwd=store.root, capture_output=True, check=False)

        tracked = git("ls-files", "--error-unmatch", "timeline.html").returncode == 0
        if listed and not tracked:
            return
        if git("diff", "--cached", "--quiet").returncode != 0:
            return  # something else is staged: leave the change for the next commit to carry
        if tracked:
            git("rm", "--cached", "-q", "timeline.html")
        git("add", ".gitignore")
        # commit just these two, not whatever else happens to be waiting in the folder
        git(*GIT_ID, "commit", "-q", "-m", "timeline.html stays out of git")


def write_timeline(store: Store) -> Path:
    pages = sorted((p for p in (store.root / "journal").rglob("*.md") if _is_day(p.stem)),
                   key=lambda p: p.stem, reverse=True)
    blocks, months = [], []
    for page in pages:
        _, body = read_front_matter(page.read_text(encoding="utf-8", errors="replace"))
        if page.stem[:7] != (months[-1] if months else ""):
            blocks.append(("</section>" if months else "") + f'<section id="{page.stem[:7]}"><h2>{_month(page.stem)}</h2>')
            months.append(page.stem[:7])
        blocks.append(_day(page.stem, body))
    if months:
        blocks.append("</section>")
    _ignore(store)
    out = store.root / "timeline.html"
    count = plural(len(pages), "day")
    if pages:
        first, last = _short(pages[-1].stem), _short(pages[0].stem)
        count += f", {first} to {last}" if first != last else f", {last}"
    jump = "".join(f'<a href="#{m}">{_month(m)}</a>' for m in months) if len(months) > 1 else ""
    write_whole(out, PAGE.format(count=count, made=f"{_short(datetime.now().date().isoformat())}, {datetime.now():%H:%M}",
                                 months=f"<nav>{jump}</nav>" if jump else "",
                                 days="\n".join(blocks) or "<p>No journal pages yet. The first is written tonight.</p>"))
    return out


def _is_day(name: str) -> bool:
    try:
        return bool(DAY.fullmatch(name) and date.fromisoformat(name))
    except ValueError:  # 2026-02-30
        return False


def _month(day: str) -> str:
    return f"{date(int(day[:4]), int(day[5:7]), 1):%B %Y}"


def _short(day: str) -> str:
    at = date.fromisoformat(day)
    return f"{at.day} {at:%b %Y}"


def _day(day: str, body: str) -> str:
    """One day: what happened first. The counted list is folded away under it, unless it is all there is."""
    lines = body.strip().splitlines()
    title = lines[0].lstrip("# ").strip() if lines else day
    story, _, counted = "\n".join(lines[1:]).partition("\n## Activity\n")
    story = re.sub(r"\A\s*## What you did\s*\n", "", story)  # says nothing the page doesn't
    told = "## " in body.partition("\n## Activity\n")[0]
    html_ = _html(story)
    if counted.strip():
        html_ += (f"<details data-more><summary>Activity</summary>{_html(counted)}</details>" if told else _html(counted))
    return f'<article id="{day}"><h3><a href="#{day}">{html.escape(title)}</a></h3>{html_}</article>'


def _html(text: str) -> str:
    import markdown

    text = re.sub(r"(?m)^#(?=#+ )", "##", text)  # under the day's own heading
    # the pages indent a list in a list by two spaces
    return _safe(markdown.markdown(html.escape(text, quote=False), extensions=["sane_lists"], tab_length=2))
