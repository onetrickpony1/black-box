"""What was watched on Plex that day, from the server's own history (it runs on another machine)."""

from __future__ import annotations

import json
import urllib.request
from datetime import date, datetime
from pathlib import Path

from . import Event, day_bounds

NAME = "plex"


def collect(day: date, home: Path) -> list[Event]:
    from ..config import load_config

    cfg = load_config()
    if not cfg.plex_url or not cfg.plex_token:
        return []
    start, end = day_bounds(day)
    url = (f"{cfg.plex_url.rstrip('/')}/status/sessions/history/all?sort=viewedAt:desc"
           f"&viewedAt>={int(start.timestamp())}&viewedAt<{int(end.timestamp())}")
    req = urllib.request.Request(url, headers={"X-Plex-Token": cfg.plex_token, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read(5 * 1024 * 1024))
    except (OSError, ValueError):
        return []
    out = []
    for item in (data.get("MediaContainer") or {}).get("Metadata") or []:
        at = datetime.fromtimestamp(int(item.get("viewedAt") or 0))
        if not start <= at < end:
            continue
        if item.get("type") == "episode":
            what = (f"{item.get('grandparentTitle')} S{item.get('parentIndex', '?')}E{item.get('index', '?')}: "
                    f"{item.get('title')}")
        else:
            what = f"{item.get('title')}" + (f" ({item['year']})" if item.get("year") else "")
        out.append(Event(at, NAME, "watched", what, {"type": item.get("type", "")}))
    return out
