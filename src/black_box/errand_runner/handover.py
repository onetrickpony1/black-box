"""An errand that ended at a site's human check: what the owner needs to do it in their own browser.

The errand lets go of its browser before the owner does a check in the live view (`Desktop.let_go`), but a check may
still refuse it, for reasons it doesn't give. Then the errand stops and hands over the page and everything it had
filled in, ready to paste.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import STEPS, codes

BOX = re.compile(r"Clicked (?:[\w-]+ (?:field|box)|dropdown) '(.*)'")  # what a click on a form's box says


def _steps(folder: Path) -> list[dict]:
    try:
        lines = (Path(folder) / STEPS).read_text(encoding="utf-8").splitlines()
        return [s for s in map(json.loads, lines) if isinstance(s, dict)]
    except (OSError, ValueError):
        return []


def filled_in(steps: list[dict]) -> dict[str, str]:
    """What was typed or picked in the last page's form, by the name of each box."""
    fields: dict[str, str] = {}
    label = ""
    for step in steps:
        tool, args, said = step.get("tool"), step.get("args") or {}, str(step.get("result") or "")
        if step.get("refused"):
            continue
        if tool == "navigate":
            fields, label = {}, ""  # another page: what was typed before isn't in this form
        elif tool == "click":
            box = BOX.match(said)
            if box:
                label = " ".join(box[1].split(" / ")[-1].split())
                fields[label] = ""  # clicked again to type it anew
            elif said.startswith("Clicked an open dropdown list") and label:
                fields[label] = re.sub(r"\s+(option|item|entry)$", "", str(args.get("what") or ""))
            else:
                label = ""
        elif tool == "type" and args.get("text") == codes.MARK:
            fields.pop(label, None)  # a one-time code: over by now, and not kept
        elif tool == "type" and said.startswith("Typed") and label:
            fields[label] += str(args.get("text") or "")
        elif tool == "key" and label and args.get("key") == "Return" and fields[label]:
            fields[label] += "\n"
    return {k: v.strip() for k, v in fields.items() if v.strip()}


def handover(folder: Path, result: dict) -> str:
    """The message for the chat, or "" for an errand that didn't end at a human check."""
    steps = _steps(folder)
    asked = any(s.get("tool") == "ask_owner" and (s.get("args") or {}).get("kind") == "captcha" for s in steps)
    if result.get("outcome") != "needs_owner" or not asked:
        return ""
    url = str(result.get("url") or "")
    lines = [f"Open {f'<{url}>' if url else 'the page'} in your phone's own browser: the check should pass there."]
    fields = filled_in(steps)
    if fields:
        lines += ["", "What I had filled in:"]
    lines += [f"- {k}: {v}" for k, v in fields.items() if "\n" not in v]
    for k, v in fields.items():
        if "\n" in v:
            lines += ["", k, "```", v.replace("```", ""), "```"]
    return "\n".join(lines)
