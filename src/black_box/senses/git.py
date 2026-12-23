"""Commits made that day in every repo under the project folders."""

from __future__ import annotations

import subprocess
from datetime import date, datetime
from pathlib import Path

from . import Event, day_bounds

NAME = "git"
ROOTS = ("Apps", "Projects", "src", "code")


def repos(home: Path) -> list[Path]:
    found = []
    for root in ROOTS:
        base = home / root
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if (child / ".git").is_dir():  # a worktree's .git is a file: its commits show in the main repo
                found.append(child)
    return found


def collect(day: date, home: Path) -> list[Event]:
    start, end = day_bounds(day)
    events = []
    for repo in repos(home):
        try:
            out = subprocess.run(
                ["git", "log", "--all", "--no-merges", f"--since={start.isoformat()}", f"--until={end.isoformat()}",
                 "--format=%H%x09%aI%x09%an%x09%s", "--shortstat"],
                cwd=repo, capture_output=True, text=True, timeout=30, check=False).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        current = None
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 4:
                sha, when, author, subject = parts
                at = datetime.fromisoformat(when).astimezone().replace(tzinfo=None)
                if not start <= at < end:
                    current = None
                    continue
                current = Event(at, NAME, "commit", f"{repo.name}: {subject}",
                                {"repo": repo.name, "sha": sha[:10], "author": author})
                events.append(current)
            elif current is not None and "changed" in line:
                current.data["stat"] = line.strip()
    return events
