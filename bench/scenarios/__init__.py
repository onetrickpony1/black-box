"""Errand scenarios: one JSON file per site, `{"site": slug, "scenarios": [...]}`. See bench/README.md."""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent

# Who the owner is, for the forms. A scenario can override any of it under "owner". Never a password or card.
OWNER = {
    "name": "Sam Camilleri",
    "first_name": "Sam",
    "last_name": "Camilleri",
    "email": "owner@example.test",
    "phone": "+356 7900 1234",
    "address": "12, Triq il-Fjuri, Ħal Fartas",
    "postcode": "FRT 1234",
    "home_airport": "MAN",
    "car": {"reg": "BBX 123", "make": "Kia", "model": "Picanto", "year": 2019},
}

REQUIRED = ("id", "site", "request", "start", "checkpoint", "ask_owner")


def load_all() -> list[dict]:
    out = []
    for path in sorted(HERE.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for sc in data["scenarios"]:
            sc = {"site": data["site"], **sc}
            sc["owner"] = {**OWNER, **sc.get("owner", {})}
            missing = [k for k in REQUIRED if k not in sc]
            if missing:
                raise ValueError(f"{path.name}: scenario {sc.get('id')} lacks {missing}")
            out.append(sc)
    ids = [s["id"] for s in out]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate scenario ids: {sorted(dupes)}")
    return out


def get(scenario_id: str) -> dict:
    for sc in load_all():
        if sc["id"] == scenario_id:
            return sc
    raise KeyError(scenario_id)
