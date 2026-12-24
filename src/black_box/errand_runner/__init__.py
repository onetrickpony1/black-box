"""The errand runner: black-box does an errand on a website itself ("book a table for 4 on Friday at 8"), by
looking at screenshots and working the mouse and keyboard of a browser on a desktop of its own.

    chat.py      what the chat's tools call: start an errand, its status, stop it, answer its question
    runner.py    the supervisor: one detached process per errand that starts the desktop, runs one `claude -p`
                 session with the tools, and tells the chat how it went
    tools.py     the MCP server that session uses (screenshot, click, type, key, scroll, wait, navigate,
                 read_page, ask_owner, report, finish), over session.py
    next_step.py what comes after it: a reminder for the owner's part, the next errand offered, one that was cut off
    guard.py     the safety rules, in code
    codes.py     one-time codes the owner hands over: which part of an answer is one, how long it counts, and its leaving no trace
    scan.py      a QR code on the page, shown to the owner until the page goes on; qr.py finds it on the screen and draws it again
    digid.py     a link into the DigiD app beside its QR code, for a login the owner knows of (off by default)
    desktop.py   the headless KWin, its Xwayland and the dedicated Firefox

Each errand has a folder in the data folder, `errands/YYYY-MM-DD-HHMMSS-slug/` (git-ignored: screenshots don't belong
in the history), and each file there has one writer:

    run.json       the errand: request, context, budget (the chat, once)
    status.json    starting, running, done... (the supervisor)
    desktop.json   the display and the browser's Marionette port (the supervisor)
    steps.jsonl    every tool call, with its screenshot in shots/ (the tools server)
    state.json     steps used, approvals, what was asked (the tools server)
    question.json  the open question to the owner (the tools server)
    answer.json    the owner's answer (the chat, or the bench harness)
    messages.jsonl what the owner sent the running errand unasked, one line each (the chat)
    result.json    how it ended, in the model's words (the tools server)
    stop           the owner said stop (the chat)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

FOLDER = "errands"
RUN, STATUS, DESKTOP, STEPS, STATE = "run.json", "status.json", "desktop.json", "steps.jsonl", "state.json"
QUESTION, ANSWER, RESULT, STOP = "question.json", "answer.json", "result.json", "stop"
MESSAGES = "messages.jsonl"
OUTCOMES = ("done", "ready", "declined", "needs_owner", "failed", "stopped")
BLOCKED = ("captcha", "signin", "refused", "details")  # why a repeat check can't go on: only the owner could
ANSWERS = ("yes", "no", *BLOCKED, "unsure")  # what a look for a repeat check (../checks.py) ends with


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    """Written whole or not at all (a reader in another process never sees half a file)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def is_check(run: dict) -> bool:
    """Whether an errand is a look for a repeat check that hasn't found anything: the owner is never shown those."""
    return bool(run.get("check")) and not run.get("found")


def committed(folder: Path) -> bool:
    """Whether a final click or key went through in an errand."""
    try:
        lines = (Path(folder) / STEPS).read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            step = json.loads(line)
        except ValueError:
            continue
        if isinstance(step, dict) and step.get("final") and not step.get("refused"):
            return True
    return False


def errands_root(data: Path) -> Path:
    """The errands folder in the data folder, made private and kept out of git."""
    root = Path(data) / FOLDER
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    ignore = root / ".gitignore"
    if not ignore.exists():
        ignore.write_text("# errand logs and screenshots stay on this computer, out of the history\n*\n",
                          encoding="utf-8")
    return root
