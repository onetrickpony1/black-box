"""Claude Code sessions that day: where, about what, from when to when, and when you typed each prompt.

A session runs on without you (tools, subagents, scheduled prompts), so its first and last entries say when it was
busy, not when you were. `times` holds only the prompts you typed yourself."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from .. import forgotten
from . import Event, day_bounds

NAME = "claude"
MAX_PROMPT = 300


def collect(day: date, home: Path) -> list[Event]:
    start, end = day_bounds(day)
    left_out = forgotten.stretches()
    events = []
    for path in sorted((home / ".claude" / "projects").glob("*/*.jsonl")):
        try:
            if datetime.fromtimestamp(path.stat().st_mtime) < start:
                continue  # not touched since before that day
        except OSError:
            continue
        first = last = None
        prompts: list[str] = []
        times: list[str] = []
        cwd = ""
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"timestamp"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                    at = datetime.fromisoformat(entry["timestamp"]).astimezone()
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                at = at.replace(tzinfo=None)
                if not start <= at < end or forgotten.covers(at, left_out):
                    continue
                first = first or at
                last = max(last or at, at)
                cwd = cwd or entry.get("cwd") or ""  # where the session started
                text = _prompt(entry)
                if text:
                    prompts.append(text)
                    times.append(at.isoformat(timespec="seconds"))
        if first is None or not prompts or _temporary(cwd):
            continue  # scratch runs in temporary folders (tests, one-off scripts) aren't your work
        where = cwd.replace(str(home), "~", 1) if cwd else path.parent.name
        events.append(Event(first, NAME, "session", f"Claude in {where}: {prompts[0][:MAX_PROMPT]}",
                            {"until": last.isoformat(timespec="minutes"), "prompts": len(prompts),
                             "later": [p[:120] for p in prompts[1:6]], "folder": where,
                             "times": times}))
    return events


def _temporary(cwd: str) -> bool:
    import tempfile

    return bool(cwd) and cwd.startswith(("/tmp/", "/var/tmp/", tempfile.gettempdir() + "/"))


def _prompt(entry: dict) -> str:
    """What you typed, from a user entry. Not tool results, system notes, a subagent's brief from its parent
    (isSidechain), messages between agents or task notices (an origin other than "human"), or a prompt a program
    sent (promptSource "sdk", or a session started by the SDK)."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return ""
    if entry.get("userType", "external") != "external" or str(entry.get("entrypoint", "")).startswith("sdk"):
        return ""
    origin = entry.get("origin")
    if origin is not None and (not isinstance(origin, dict) or origin.get("kind") != "human"):
        return ""
    if entry.get("promptSource") in ("system", "sdk"):
        return ""
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    if not isinstance(content, str):
        return ""
    content = content.strip()
    if not content or content.startswith(("<", "[Request interrupted", "Caveat:")):
        return ""
    return " ".join(content.split())
