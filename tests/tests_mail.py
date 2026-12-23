"""Mail records as the mail poll files them, for the tests of what is read out of them."""

import json
from datetime import datetime

NOW = datetime(2026, 12, 20, 10, 0)
_n = [0]


def mail(store, facts, at=NOW, seen=None, sender="Shop", summary="", **extra):
    """Files a mail record with these facts, as the mail poll would have."""
    _n[0] += 1
    record = {"id": f"r{_n[0]:04d}", "time": at.isoformat(timespec="seconds"), "account": "owner@example.com",
              "to": "owner", "from": "shop@example.com", "from_name": sender, "subject": "Your order",
              "bulk": False, "seen": (seen or at).isoformat(timespec="seconds"), "summary": summary,
              "facts": facts, **extra}
    path = store.root / "mail" / f"{at:%Y}" / f"{at:%m}" / f"{at:%d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    return record


def parcel(status, tracking="JD0001", item="Headphones", carrier="DHL", eta=""):
    return {"kind": "parcel", "carrier": carrier, "tracking": tracking, "status": status, "eta": eta, "item": item}
