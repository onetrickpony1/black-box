"""Where the owner is: the time zone their brief, check-in and reminders follow, and their trips from the mail.

The place lives in ``location.json`` in the data folder, so it is versioned, with a history of where they were.
With no file, or after "I'm home", it is the computer's own zone. Times everywhere else in black-box are the
computer's local time with no zone (as `datetime.now()` gives them); this module turns them into the owner's.

Flights and stays are read from the "facts" the mail sorter adds to mail records (it extracts them; this only
reads them). From those: a check-in message a day before a flight, the travel in the morning brief, and on landing
in another zone, the location moves there by itself.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from .store import FilingError, Store

log = logging.getLogger(__name__)
FILE = "location.json"
HOME = "home"
STATE = "travel.json"  # in the config folder: which trip messages went out
FACTS_DAYS = 365  # how far back the mail is read for bookings
CHECKIN_BEFORE = timedelta(hours=24)
CHECKIN_LATEST = timedelta(hours=8)  # told by then, in the night too
UNSENT_FOR = timedelta(hours=6)  # a move's message not sent by then is old news
SAY_HOURS = (7, 22)  # what isn't about this minute is said between these hours where the owner is
CHANGE_WITHIN = timedelta(hours=12)  # less than this between two flights is a change of planes, as in trips.py
LANDED_WITHIN = timedelta(hours=12)  # a landing found later than this (the computer was off) moves nothing

# Places the time zone database doesn't name (it knows cities like Rome, Tokyo and New York by their own names).
# Countries with more than one zone (the US, Canada, Australia, Russia, Brazil, Mexico) need a city.
PLACES = {
    "malta": "Europe/Malta", "gozo": "Europe/Malta", "valletta": "Europe/Malta", "uk": "Europe/London",
    "england": "Europe/London", "scotland": "Europe/London", "wales": "Europe/London", "britain": "Europe/London",
    "united kingdom": "Europe/London", "manchester": "Europe/London", "edinburgh": "Europe/London",
    "ireland": "Europe/Dublin", "italy": "Europe/Rome", "milan": "Europe/Rome", "venice": "Europe/Rome",
    "florence": "Europe/Rome", "naples": "Europe/Rome", "catania": "Europe/Rome", "sicily": "Europe/Rome",
    "pisa": "Europe/Rome", "bologna": "Europe/Rome", "turin": "Europe/Rome", "france": "Europe/Paris",
    "nice": "Europe/Paris", "lyon": "Europe/Paris", "marseille": "Europe/Paris", "germany": "Europe/Berlin",
    "munich": "Europe/Berlin", "frankfurt": "Europe/Berlin", "hamburg": "Europe/Berlin", "cologne": "Europe/Berlin",
    "spain": "Europe/Madrid", "barcelona": "Europe/Madrid", "seville": "Europe/Madrid", "valencia": "Europe/Madrid",
    "malaga": "Europe/Madrid", "portugal": "Europe/Lisbon", "porto": "Europe/Lisbon", "netherlands":
    "Europe/Amsterdam", "holland": "Europe/Amsterdam", "rotterdam": "Europe/Amsterdam", "eindhoven":
    "Europe/Amsterdam", "the hague": "Europe/Amsterdam", "utrecht": "Europe/Amsterdam", "belgium": "Europe/Brussels",
    "switzerland": "Europe/Zurich", "geneva": "Europe/Zurich", "austria": "Europe/Vienna", "salzburg":
    "Europe/Vienna", "czechia": "Europe/Prague", "czech republic": "Europe/Prague", "poland": "Europe/Warsaw",
    "krakow": "Europe/Warsaw", "hungary": "Europe/Budapest", "greece": "Europe/Athens", "crete": "Europe/Athens",
    "turkey": "Europe/Istanbul", "ankara": "Europe/Istanbul", "croatia": "Europe/Zagreb", "split": "Europe/Zagreb",
    "dubrovnik": "Europe/Zagreb", "denmark": "Europe/Copenhagen", "sweden": "Europe/Stockholm", "norway":
    "Europe/Oslo", "finland": "Europe/Helsinki", "iceland": "Atlantic/Reykjavik", "cyprus": "Asia/Nicosia",
    "tunisia": "Africa/Tunis", "egypt": "Africa/Cairo", "morocco": "Africa/Casablanca", "marrakech":
    "Africa/Casablanca", "japan": "Asia/Tokyo", "osaka": "Asia/Tokyo", "kyoto": "Asia/Tokyo", "china":
    "Asia/Shanghai", "beijing": "Asia/Shanghai", "korea": "Asia/Seoul", "south korea": "Asia/Seoul", "india":
    "Asia/Kolkata", "delhi": "Asia/Kolkata", "new delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata", "thailand": "Asia/Bangkok", "vietnam": "Asia/Ho_Chi_Minh", "hanoi":
    "Asia/Bangkok", "uae": "Asia/Dubai", "abu dhabi": "Asia/Dubai", "qatar": "Asia/Qatar", "doha": "Asia/Qatar",
    "israel": "Asia/Jerusalem", "tel aviv": "Asia/Jerusalem", "philippines": "Asia/Manila", "malaysia":
    "Asia/Kuala_Lumpur", "indonesia": "Asia/Jakarta", "bali": "Asia/Makassar", "new zealand": "Pacific/Auckland",
    "wellington": "Pacific/Auckland", "south africa": "Africa/Johannesburg", "cape town": "Africa/Johannesburg",
    "kenya": "Africa/Nairobi", "argentina": "America/Argentina/Buenos_Aires", "buenos aires":
    "America/Argentina/Buenos_Aires", "peru": "America/Lima", "colombia": "America/Bogota", "chile":
    "America/Santiago", "san francisco": "America/Los_Angeles", "seattle": "America/Los_Angeles", "las vegas":
    "America/Los_Angeles", "boston": "America/New_York", "washington": "America/New_York", "miami":
    "America/New_York", "atlanta": "America/New_York", "philadelphia": "America/New_York", "orlando":
    "America/New_York", "dallas": "America/Chicago", "houston": "America/Chicago", "austin": "America/Chicago",
    "montreal": "America/Toronto", "san diego": "America/Los_Angeles", "hawaii": "Pacific/Honolulu",
    "nyc": "America/New_York", "la": "America/Los_Angeles", "sf": "America/Los_Angeles", "rio": "America/Sao_Paulo",
    "rio de janeiro": "America/Sao_Paulo",
}
HOME_WORDS = {"home", "back home", "at home", "home again", "here", "the computer", "pc"}


# zones

def pc_zone() -> tzinfo:
    """The computer's own time zone, the one `datetime.now()` gives times in."""
    name = _pc_zone_name()
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return datetime.now().astimezone().tzinfo or ZoneInfo("UTC")


def _pc_zone_name() -> str:
    env = (os.environ.get("TZ") or "").lstrip(":")
    if env and not env.startswith("/"):
        return env
    try:
        target = os.path.realpath(env or "/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    try:
        return Path("/etc/timezone").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def zone_name(zone: tzinfo) -> str:
    return getattr(zone, "key", None) or str(zone)


def zone_key(zone: tzinfo) -> str:
    """The IANA name to store for a zone, or "" for one without (a bare offset): stored, that means the computer's."""
    return zone.key if isinstance(zone, ZoneInfo) else ""


def same(a: tzinfo, b: tzinfo) -> bool:
    return a is b or zone_name(a) == zone_name(b)


def zone(name: str | None) -> tzinfo:
    """The zone called `name`, or the computer's own for none (or one this computer doesn't know)."""
    if not name:
        return pc_zone()
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return pc_zone()


def aware(wall: datetime, where: tzinfo) -> datetime:
    """A wall-clock time in `where`, as a real moment. A time the clocks skip (02:30 when they go forward) becomes
    the moment it would have been, one hour on; a time that happens twice means the first."""
    if wall.tzinfo is not None:
        return wall.astimezone(where)
    return wall.replace(tzinfo=where, fold=0).astimezone(ZoneInfo("UTC")).astimezone(where)


def local(moment: datetime, where: tzinfo) -> datetime:
    """A moment (aware, or the computer's local time with no zone) as wall-clock time in `where`, with no zone."""
    pc = pc_zone()
    if moment.tzinfo is None:
        if same(where, pc):
            return moment
        moment = aware(moment, pc)
    return moment.astimezone(where).replace(tzinfo=None)


def pc_time(moment: datetime) -> datetime:
    """An aware moment as the computer's local time with no zone."""
    return local(moment, pc_zone())


def place_of(zone_key: str) -> str:
    """"America/New_York" -> "New York"."""
    return zone_key.rsplit("/", 1)[-1].replace("_", " ")


def resolve(text: str) -> tuple[str, str]:
    """(place, IANA zone) for "Tokyo", "Rome, Italy", "japan", "Europe/Rome" or "home" (zone "" is the computer's
    own). Raises FilingError for a place it doesn't know."""
    raw = " ".join(str(text).split()).strip(" .!")
    raw = re.sub(r"(?i)^(?:i'?m |i am |now |back )?(?:in |at )?", "", raw).strip() or raw
    key = raw.casefold()
    if not key or key in HOME_WORDS:
        return HOME, ""
    zones = _zones()
    if "/" in key and key in zones or key in ("utc", "gmt"):
        name = zones.get(key, "UTC")
        return place_of(name), name
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    for part in parts:
        if part.casefold() in PLACES:
            return _title(parts[0]), PLACES[part.casefold()]
        city = part.casefold().replace(" ", "_")
        for name in zones.values():
            if name.casefold().rsplit("/", 1)[-1] == city and not name.startswith(("Etc/", "SystemV/")):
                return _title(parts[0]), name
    raise FilingError(f"I don't know the time zone of {raw!r}. Say a nearby big city, or give the zone, like "
                      "Europe/Rome or America/Chicago")


def _title(text: str) -> str:
    """"rome" -> "Rome", but "NYC" and "Den Haag" stay as typed."""
    return text if any(c.isupper() for c in text) else text.title()


_ZONES: dict[str, str] = {}


def _zones() -> dict[str, str]:
    if not _ZONES:
        _ZONES.update({z.casefold(): z for z in available_timezones() if not z.startswith(("posix/", "right/"))})
    return _ZONES


# the owner's location

def _path(root: Path) -> Path:
    return root / FILE


def read(root: Path) -> dict:
    """location.json, or home when there is none (or it is broken: a hand edit gone wrong mustn't stop the tick)."""
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    tz = data.get("tz") if isinstance(data.get("tz"), str) else ""
    if tz:
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            tz = ""
    history = [h for h in data.get("history") or [] if isinstance(h, dict)]
    return {"place": str(data.get("place") or HOME), "tz": tz,
            "since": str(data.get("since") or ""), "until": str(data.get("until") or ""),
            "by": str(data.get("by") or ""), "history": history}


def owner_zone(root: Path, now: datetime | None = None) -> tzinfo:
    """Where the owner's clock is: the place they said, until its end date, else the computer's own zone."""
    here = read(root)
    if not here["tz"] or _ended(here, now):
        return pc_zone()
    return ZoneInfo(here["tz"])


def _ended(here: dict, now: datetime | None) -> bool:
    if not here.get("until"):
        return False
    try:
        until = datetime.fromisoformat(here["until"])
    except ValueError:
        return False
    moment = aware(now or datetime.now(), pc_zone())
    return aware(until, zone(here["tz"])) <= moment


def away(root: Path, now: datetime | None = None) -> bool:
    return not same(owner_zone(root, now), pc_zone())


def describe(root: Path, now: datetime | None = None) -> dict:
    """For the location tool: where, the zone, the local time there, since when, until when, and the last places."""
    now = now or datetime.now()
    here = read(root)
    if _ended(here, now):
        here = {**here, "place": HOME, "tz": "", "until": ""}
    where = zone(here["tz"])
    out = {"place": here["place"], "timezone": zone_name(where), "local_time": f"{local(now, where):%a %d %b %H:%M}",
           "on_home_time": not here["tz"] or same(where, pc_zone())}
    if here["since"]:
        out["since"] = here["since"]
    if here["until"]:
        out["until"] = here["until"]
    if here["by"]:
        out["set_by"] = here["by"]
    if not out["on_home_time"]:
        out["home_timezone"] = zone_name(pc_zone())
    if here["history"]:
        out["history"] = here["history"][-10:]
    return out


def set_location(store: Store, place_or_timezone: str, until: str = "", now: datetime | None = None,
                 by: str = "you", name: str = "") -> dict:
    """Moves the owner to a place (or home), keeping where they were in the history. until is when they leave
    (YYYY-MM-DD or YYYY-MM-DDTHH:MM, in the new place's time; a bare date means the start of that day): after it,
    they are home again. name overrides the place's name. Repeating reminders move with them. Returns what
    location() returns."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    place, tz = resolve(place_or_timezone)
    place = name.strip()[:80] or place
    where = zone(tz)
    if tz and equivalent(where, pc_zone()):
        tz = ""  # a place on the computer's own clock (Rome, for a computer in Malta): only its name is kept
    end = ""
    if until.strip():
        if place == HOME:
            raise FilingError("until is for a trip: say where you are and when you're back")
        text = until.strip().replace(" ", "T", 1)
        try:
            when = datetime.fromisoformat(text)
        except ValueError:
            raise FilingError(f"until must be YYYY-MM-DD or YYYY-MM-DDTHH:MM, not {until!r}") from None
        when = when.replace(tzinfo=None, second=0, microsecond=0)
        if when <= local(now, where):
            raise FilingError(f"{when:%Y-%m-%d %H:%M} has passed in {place}")
        end = when.isoformat(timespec="minutes")
    stamp = aware(now, pc_zone()).astimezone(where).isoformat(timespec="minutes")
    from .schedule import Schedule

    with store.locked():
        here = read(store.root)
        history = here["history"]
        old_zone = zone(here["tz"])  # where the reminders were moved to last, even when its end date has passed
        if here["since"]:
            left = here["until"] if here["until"] and _ended(here, now) else stamp
            history.append({"place": here["place"], "tz": here["tz"] or zone_name(pc_zone()),
                            "from": here["since"], "to": left})
        data = {"place": place, "tz": tz, "since": stamp, "until": end, "by": by, "history": history[-200:]}
        _write(_path(store.root), data)
        moved = 0
        if not same(old_zone, zone(tz)):
            moved = Schedule(store).follow(zone(tz), now)
        store.commit(f"Location: {place}" + (f" ({tz})" if tz else "") + (f" until {end}" if end else "")
                     + (f", {moved} repeating reminders moved" if moved else ""))
    return describe(store.root, now)


def equivalent(a: tzinfo, b: tzinfo, now: datetime | None = None) -> bool:
    """Whether two zones keep the same clock over the coming year (Europe/Rome and Europe/Malta do)."""
    if same(a, b):
        return True
    start = datetime.now(ZoneInfo("UTC")) if now is None else aware(now, pc_zone())
    return all(start.astimezone(a).utcoffset() == start.astimezone(b).utcoffset()
               for start in (start + timedelta(days=7 * week) for week in range(0, 53, 2)))


def where_on(root: Path, day: date) -> list[str]:
    """The places the owner was on a day away from home (from the history and the current place), for the journal.
    Empty for a day at home."""
    here = read(root)
    spans = list(here["history"])
    if here["place"] != HOME:
        spans.append({"place": here["place"], "tz": here["tz"], "from": here["since"], "to": here["until"]})
    out: list[str] = []
    for span in spans:
        if span.get("place") in (None, "", HOME):
            continue
        start, end = str(span.get("from") or "")[:10], str(span.get("to") or "9999")[:10]
        if start and start <= day.isoformat() <= end and span["place"] not in out:
            out.append(str(span["place"]))
    return out


def _write(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# trips from the mail

def bookings(root: Path, now: datetime, days: int = FACTS_DAYS) -> tuple[list[dict], list[dict]]:
    """(flights, stays) from the facts on mail records of the last `days` days. A booking mailed more than once (the
    confirmation, a change, the check-in mail) counts once: the newest mail about it wins, also when it has another day."""
    flights: dict[tuple, dict] = {}
    stays: dict[tuple, dict] = {}
    for back in range(days, -1, -1):
        day = now.date() - timedelta(days=back)
        path = root / "mail" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}.jsonl"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if '"facts"' not in text:
            continue
        rows = []
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("facts"), list):
                rows.append(row)
        for row in sorted(rows, key=lambda r: str(r.get("time"))):
            facts = [f for f in row["facts"] if isinstance(f, dict)]
            new = {(f["flight"], f["departs"][:10]): f for f in map(
                _flight, (f for f in facts if f.get("kind") == "flight")) if f}
            _drop_moved(flights, new, day)
            flights |= new
            new = {(s["place"].casefold(), s["from"]): s for s in map(
                _stay, (f for f in facts if f.get("kind") == "stay")) if s}
            _drop_moved(stays, new, day)
            stays |= new
    return (sorted(flights.values(), key=lambda f: f["departs_at"]),
            sorted(stays.values(), key=lambda s: s["from"]))


def _drop_moved(known: dict[tuple, dict], new: dict[tuple, dict], mailed: date) -> None:
    """Takes out the bookings that a newer mail has moved to another day. Both are {(flight number or place, day): booking}.
    A mail that names a day known already (the check-in mail for the first of two) moves nothing by that, what was over
    when it came stays, and when it isn't clear which one moved all of them do."""
    def alike(a: tuple, b: tuple) -> bool:
        x, y = (known | new)[a], (known | new)[b]
        return a[0] == b[0] and bool(_ref(x)) and _ref(x) == _ref(y) and _same_route(x, y)

    over = (mailed - timedelta(days=1)).isoformat()  # a flight missed today may still be moved
    for key in [k for k in new if k not in known]:
        fresh = [k for k in new if k not in known and alike(k, key)]
        gone = [k for k in known if k not in new and alike(k, key)
                and (known[k].get("departs") or known[k].get("to") or k[1])[:10] >= over]
        if len(gone) <= len(fresh):
            for k in gone:
                del known[k]


def _ref(booking: dict) -> str:
    return re.sub(r"\W", "", booking["booking_ref"]).upper()


def _same_route(a: dict, b: dict) -> bool:
    """Whether two flights go from and to the same places, however these are written: "LHR", "London (LHR)". Always so for
    stays. One number can be two flights in a row."""
    for end in ("from", "to") if "flight" in a else ():
        if a[f"{end}_tz"] and b[f"{end}_tz"] and a[f"{end}_tz"] != b[f"{end}_tz"]:
            return False
        x, y = (set(re.findall(r"\w+", f[end].casefold())) for f in (a, b))
        codes = [bool(re.fullmatch(r"[A-Z]{3}", f[end])) for f in (a, b)]
        if x and y and not x & y and codes[0] == codes[1]:
            return False
    return True


def _flight(fact: dict) -> dict | None:
    out = {k: " ".join(str(fact.get(k) or "").split())[:80] for k in
           ("flight", "from", "to", "departs", "arrives", "from_tz", "to_tz", "booking_ref", "checkin_opens")}
    out["flight"] = out["flight"].replace(" ", "").upper()
    if not out["flight"]:
        return None
    from_tz, to_tz = _fact_zone(out["from_tz"], out["from"]), _fact_zone(out["to_tz"], out["to"])
    try:
        departs = datetime.fromisoformat(out["departs"])
    except ValueError:
        return None
    out["from_tz"], out["to_tz"] = from_tz, to_tz
    out["departs_at"] = aware(departs.replace(tzinfo=None), zone(from_tz)).isoformat()
    try:
        arrives = datetime.fromisoformat(out["arrives"]).replace(tzinfo=None)
        out["arrives_at"] = aware(arrives, zone(to_tz)).isoformat() if to_tz else ""
    except ValueError:
        out["arrives_at"] = ""
    try:
        opens = datetime.fromisoformat(out["checkin_opens"]).replace(tzinfo=None)
        out["checkin_at"] = aware(opens, zone(from_tz)).isoformat()
    except ValueError:
        out["checkin_at"] = ""
    return out


def _stay(fact: dict) -> dict | None:
    out = {k: " ".join(str(fact.get(k) or "").split())[:80] for k in
           ("place", "city", "tz", "from", "to", "booking_ref")}
    try:
        date.fromisoformat(out["from"][:10])
    except ValueError:
        return None
    out["place"] = out["place"] or out["city"]
    if not out["place"]:
        return None
    out["tz"] = _fact_zone(out["tz"], out["city"])
    return out


def _fact_zone(tz: str, place: str) -> str:
    """The zone as the fact gives it, else worked out from the city; "" when neither works."""
    if tz:
        try:
            ZoneInfo(tz)
            return tz
        except (ZoneInfoNotFoundError, ValueError):
            pass
    if place:
        try:
            return resolve(re.sub(r"\s*\([A-Z]{3}\)\s*|\b[A-Z]{3}\b", " ", place).strip() or place)[1]
        except FilingError:
            return ""
    return ""


def brief_lines(root: Path, today: date, now: datetime) -> list[str]:
    return travel_day(root, today, now)[0]


def travel_day(root: Path, today: date, now: datetime) -> tuple[list[str], list[str]]:
    """For the morning brief on a travel day: flights leaving or landing today (with booking references), one that leaves
    tomorrow before noon, and stays starting or ending today, or the one tonight when there is a flight. A flight that
    has landed is left out. Also what they are known by, in small letters without spaces, to know them in the calendar."""
    try:
        flights, stays = bookings(root, now)
    except OSError:
        return [], []
    lines: list[str] = []
    known: list[str] = []
    moment = aware(now, pc_zone())
    tomorrow = (today + timedelta(days=1)).isoformat()
    todays = [f for f in flights if today.isoformat() in (f["departs"][:10], f["arrives"][:10])]
    for f in [*todays, *(f for f in flights if f["departs"][:10] == tomorrow and f["departs"][11:16] < "12:00")]:
        known.append(f["flight"].casefold())
        departs = datetime.fromisoformat(f["departs_at"])
        lands = datetime.fromisoformat(f["arrives_at"]) if f["arrives_at"] else None
        if (lands or departs + LANDED_WITHIN) <= moment:
            continue
        route = f"{f['from']} to {f['to']}" if f["from"] and f["to"] else f["to"] or f["from"]
        day = f"{datetime.fromisoformat(f['arrives']):%a} " if lands and f["arrives"][:10] != f["departs"][:10] else ""
        landing = f"lands {day}{f['arrives'][11:16]}" if f["arrives"][11:16] else ""
        if departs <= moment and landing:  # in the air: when it left is no news
            times = f"{landing.replace(day, '')} (local time)"
        else:
            times = f"departs {f['departs'][11:16]}" + (f", {landing}" if landing else "") + " (local times)"
        lines.append(f"✈️ {'Tomorrow: ' if f not in todays else ''}{f['flight']} {route}, {times}"
                     + (f". Booking {f['booking_ref']}" if f["booking_ref"] else ""))
    for s in stays:
        start, end = s["from"][:10], s["to"][:10]
        if start == today.isoformat():
            what = f"Check in at {s['place']}"
        elif end == today.isoformat():
            what = f"Check out of {s['place']}"
        elif todays and start <= today.isoformat() < (end or start):
            what = f"Staying at {s['place']}"
        else:
            continue
        known.append(re.sub(r"\W+", "", s["place"]).casefold())
        lines.append(f"🏨 {what}" + (f", {s['city']}" if s["city"] and s["city"] not in s["place"] else "")
                     + (f". Booking {s['booking_ref']}" if s["booking_ref"] else ""))
    return lines, [k for k in known if len(k) > 2]


def _state_path() -> Path:
    from .config import config_dir

    return config_dir() / STATE


def _read_state() -> dict:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    if not isinstance(state.get("done"), dict):
        state["done"] = {}
    return state


def _save_state(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write(path, state)


def tick(store: Store, now: datetime, send: Callable[[str], bool]) -> list[str]:
    """From the minute tick: the check-in message before a flight, moving the owner on landing, and home again
    when a stay's end date passes, which there_and_back.py says. Returns what it did, for the log. A move whose message couldn't be sent
    (wrong-number down) is told at a later tick, within UNSENT_FOR."""
    from . import offers, there_and_back

    now = now.replace(second=0, microsecond=0)
    moment = aware(now, pc_zone())
    done: list[str] = []
    state = _read_state()
    unsent = [u for u in state.get("unsent") or [] if isinstance(u, dict) and isinstance(u.get("text"), str)]
    changed = False

    def say(text: str, at: datetime | None = None) -> None:
        """at: not before then."""
        unsent.append({"text": text, "at": (at or now).isoformat(timespec="minutes")})

    here = read(store.root)
    if here["until"] and _ended(here, now):
        set_location(store, HOME, now=now, by="the end date")
        there_and_back.ended(store, here, now)
        done.append("home again")
    flights, _ = bookings(store.root, now)
    seen = state["done"]
    for f in flights:
        key = _flight_key(f)
        mine = seen.setdefault(key, {})
        departs = datetime.fromisoformat(f["departs_at"])
        opens = datetime.fromisoformat(f["checkin_at"]) if f["checkin_at"] else departs - CHECKIN_BEFORE
        wait = _by_day(max(now, pc_time(opens)), owner_zone(store.root, now))
        if wait >= pc_time(departs) - CHECKIN_LATEST:
            wait = now  # it leaves too soon to wait for the morning
        if not mine.get("checkin") and any(_same_journey(f, e) for e in flights if e["departs_at"] < f["departs_at"]
               and seen.get(_flight_key(e), {}).get("checkin")):
            mine["checkin"] = "with the flight before it"
            changed = True
        if not mine.get("checkin") and opens <= moment < departs and wait <= now:
            route = f" {f['from']} to {f['to']}" if f["from"] and f["to"] else ""
            text = (f"✈️ Check in for {f['flight']}{route}, departs {departs.astimezone(zone(f['from_tz'])):%a %H:%M}."
                    + (f" Booking {f['booking_ref']}." if f["booking_ref"] else ""))
            if offers.tell(store, text, offers.check_in(f, key, departs), send, now):
                mine["checkin"] = now.isoformat(timespec="minutes")
                changed = True
                done.append(f"check-in {f['flight']}")
        if f["arrives_at"] and f["to_tz"] and not mine.get("landed"):
            lands = datetime.fromisoformat(f["arrives_at"])
            if lands <= moment:
                mine["landed"] = now.isoformat(timespec="minutes")
                changed = True
                onward = any(timedelta(0) <= datetime.fromisoformat(n["departs_at"]) - lands < CHANGE_WITHIN and n["to_tz"]
                             for n in flights if n is not f)
                home = same(zone(f["to_tz"]), pc_zone())
                moves = not equivalent(owner_zone(store.root, now), zone(f["to_tz"])) or home and f["from_tz"] != f["to_tz"] and (
                    f["from_tz"] or read(store.root)["place"] != HOME)  # home from a place on the same clock counts too
                if moment - lands <= LANDED_WITHIN and not onward and moves:
                    left = there_and_back.left_on(store, now) if home else None
                    place = place_of(f["to_tz"]) if not f["to"] or re.fullmatch(r"[A-Z]{3}", f["to"]) else f["to"]
                    if not home or read(store.root)["place"] != HOME:
                        set_location(store, HOME if home else f["to_tz"], now=now, by=f"flight {f['flight']}",
                                     name="" if home else place)
                    if home:
                        there_and_back.landed(store, left, now)
                    else:
                        say(f"🛬 Landed in {place}? Your brief and reminders will follow {place} time.")
                    done.append(f"landed {f['flight']}")
    told = []
    for item in unsent:  # this tick's, and any from earlier that couldn't be sent then
        try:
            at = datetime.fromisoformat(str(item.get("at")))
            fresh = now - at <= UNSENT_FOR
        except ValueError:
            at, fresh = now, False
        if at > now:
            continue
        if fresh and not send(item["text"]):
            break  # wrong-number is down: the rest at the next tick, in order
        told.append(item)
    if changed or told or unsent != (state.get("unsent") or []):
        cutoff = (now - timedelta(days=FACTS_DAYS + 30)).date().isoformat()
        state["done"] = {k: v for k, v in seen.items() if k.split(" ")[-1] >= cutoff and v}
        left = [u for u in unsent if u not in told]
        if left:
            state["unsent"] = left
        else:
            state.pop("unsent", None)
        _save_state(state)
    return done


def _flight_key(f: dict) -> str:
    return f"{f['flight']} {f['departs'][:10]}"


def _same_journey(f: dict, first: dict) -> bool:
    """Whether a flight is the next one of a journey on one booking: checking in for the first does both."""
    if not f["booking_ref"] or f["booking_ref"] != first["booking_ref"]:
        return False
    lands = datetime.fromisoformat(first["arrives_at"] or first["departs_at"])
    return timedelta(0) <= datetime.fromisoformat(f["departs_at"]) - lands < CHANGE_WITHIN


def _by_day(when: datetime, where: tzinfo) -> datetime:
    """This moment, or the next SAY_HOURS morning in `where` when it is night there. Both on the computer's clock."""
    here = local(when, where)
    if SAY_HOURS[0] <= here.hour < SAY_HOURS[1]:
        return when
    morning = here.replace(hour=SAY_HOURS[0], minute=0) + timedelta(days=here.hour >= SAY_HOURS[1])
    return pc_time(aware(morning, where))


def event_time(event: dict, where: tzinfo) -> dict:
    """A calendar event with its times moved from the computer's clock to another one. All-day events stay."""
    if event.get("all_day"):
        return event
    try:
        moved = {k: local(datetime.fromisoformat(event[k]), where).isoformat(timespec="minutes") for k in ("start", "end")}
    except (KeyError, TypeError, ValueError):
        return event
    return {**event, **moved}


def show(moment: datetime, root: Path, now: datetime | None = None) -> str:
    """A time (the computer's, with no zone) as the owner reads it: "Sat 14:02", in their zone."""
    here = local(moment, owner_zone(root, now))
    return f"{here:%a} {here.day} {here:%b %H:%M}"


def stamp_zone(root: Path, now: datetime | None = None) -> str:
    """"" at home, else " (Tokyo time)" for messages that show times."""
    where = owner_zone(root, now)
    if same(where, pc_zone()):
        return ""
    place = read(root)["place"]
    return f" ({place if place != HOME else place_of(zone_name(where))} time)"
