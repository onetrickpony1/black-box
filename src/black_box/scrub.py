"""`black-box scrub`: runs the redactor again over what is already stored, after the redactor learns a new kind
of secret. The day records under senses/ and mail/ are redacted value by value, so they stay valid JSON.

inbox/ is never edited by code, so it is only counted. Git history keeps the old text: the data folder has no
remote and backups are encrypted, but an old commit still holds what was there.
"""

from __future__ import annotations

import json

from .config import write_whole
from .redact import redact
from .senses import _redact_values
from .store import Store


def scrub(store: Store) -> tuple[int, int, int]:
    """Returns (files changed, records changed, inbox lines that would change)."""
    files = records = 0
    with store.locked():
        for path in sorted([*(store.root / "senses").rglob("*.jsonl"), *(store.root / "mail").rglob("*.jsonl")]):
            # split on newlines only: page titles can hold U+2028 and friends, which splitlines() also breaks on
            lines = path.read_text(encoding="utf-8", errors="replace").rstrip("\n").split("\n")
            out, changed = [], 0
            for line in lines:
                try:
                    record = json.loads(line)
                except ValueError:  # not a record: redact it as text
                    clean = redact(line)
                    changed += clean != line
                    out.append(clean)
                    continue
                cleaned = _redact_values(record)
                if cleaned != record:  # rewrite only what changed, so the rest keeps its exact text
                    changed += 1
                    out.append(json.dumps(cleaned, ensure_ascii=False))
                else:
                    out.append(line)
            if changed:
                write_whole(path, "\n".join(out) + "\n")
                files += 1
                records += changed
        if files:
            store.commit(f"Redacted {records} records again in {files} files")
    inbox = sum(1 for p in (store.root / "inbox").rglob("*.md")
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines() if redact(line) != line)
    return files, records, inbox

