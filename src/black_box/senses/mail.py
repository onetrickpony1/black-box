"""The mail that arrived on a day, from black-box's own record of it (mail/YYYY/MM/DD.jsonl, written by the five
minute mail check). Who wrote about what: bodies were never kept."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from . import Event

NAME = "mail"
USES_DATA = True  # reads the data folder, not the home folder
SAVED = False  # mail/ is its own record: no copy under senses/


def collect(day: date, home: Path, root: Path | None = None) -> list[Event]:
    from ..mail import read_day

    if root is None:
        from ..config import load_config

        root = load_config().data
    out = []
    for r in read_day(Path(root), day):
        try:
            at = datetime.fromisoformat(str(r.get("time")))
        except ValueError:
            continue
        sender = r.get("from_name") or r.get("from") or "someone"
        subject = r.get("subject") or "(no subject)"
        text = f"{sender} to {r.get('to')}: {subject}" + (f". {r['summary']}" if r.get("summary") else "")
        out.append(Event(at, NAME, "bulk" if r.get("bulk") else "mail", text,
                         {"from": sender, "account": r.get("to", ""), "subject": subject,
                          "summary": r.get("summary", ""), "important": bool(r.get("important")),
                          "bulk": bool(r.get("bulk")), "category": r.get("category", "")}))
    return out
