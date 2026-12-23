"""Photos and videos taken that day, from a folder synced from your phone (for example by icloudpd).

icloudpd keeps photos in YEAR/MONTH/DAY folders and sets each file's date to when it was taken, so the day's folder
is read first and the file dates are trusted. Pictures also give their GPS position, which the journal can turn
into a place.
"""

from __future__ import annotations

import math
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from . import Event, day_bounds

NAME = "photos"
IMAGES = {".jpg", ".jpeg", ".heic", ".png", ".dng"}
VIDEOS = {".mov", ".mp4", ".m4v"}


def collect(day: date, home: Path) -> list[Event]:
    from ..config import load_config

    cfg = load_config()
    if not cfg.photos_dir:
        return []
    base = Path(cfg.photos_dir).expanduser()
    if not base.is_dir():
        return []
    start, end = day_bounds(day)
    if _dated_layout(base):
        # The day's folder, and its neighbours: a folder's date can be the UTC one, so a photo taken just after
        # midnight may sit in the day before or after
        candidates = [p for d in (-1, 0, 1) for p in _files(base / f"{day + timedelta(days=d):%Y/%m/%d}")]
    else:
        candidates = list(_walk(base))
    images = {(p.parent, _stem(p)) for p in candidates if p.suffix.lower() in IMAGES}
    events = []
    for path in candidates:
        ext = path.suffix.lower()
        if ext not in IMAGES | VIDEOS:
            continue
        if ext in VIDEOS and (path.parent, _stem(path)) in images:
            continue  # the moving part of a Live Photo: the photo itself is counted
        taken, place = _when_where(path) if ext in IMAGES else (None, None)
        if taken is None:
            try:
                taken = datetime.fromtimestamp(path.stat().st_mtime)
            except OSError:
                continue
        if not start <= taken < end:
            continue
        data = {"file": path.name, "video": ext in VIDEOS}
        if place:
            data["lat"], data["lon"] = place
        where = f" at {place[0]:.4f}, {place[1]:.4f}" if place else ""
        events.append(Event(taken, NAME, "video" if ext in VIDEOS else "photo", f"{path.name}{where}", data))
    return sorted(events, key=lambda e: e.time)


def _stem(path: Path) -> str:
    """The name shared by a Live Photo's picture and its video: icloudpd saves IMG_1234.HEIC with IMG_1234.MOV or
    IMG_1234_HEVC.MOV."""
    stem = path.stem.lower()
    return stem.removesuffix("_hevc")


def _dated_layout(base: Path) -> bool:
    """Whether the folder keeps photos in YEAR/MONTH/DAY folders, as icloudpd does."""
    try:
        return any(p.is_dir() and p.name.isdigit() and len(p.name) == 4 for p in base.iterdir())
    except OSError:
        return False


def _files(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []


def _walk(base: Path):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            yield Path(dirpath) / name


def _when_where(path: Path) -> tuple[datetime | None, tuple[float, float] | None]:
    """When the picture was taken and where, from its EXIF data. (None, None) when it has none or can't be read."""
    try:
        from PIL import Image
    except ImportError:
        return None, None
    _heif()
    try:
        with Image.open(path) as img:
            exif = img.getexif()
    except Exception:  # noqa: BLE001 - HEIC without a plugin, a broken file: fall back to the file's date
        return None, None
    taken = None
    raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)  # DateTimeOriginal, else DateTime
    if isinstance(raw, str):
        try:
            taken = datetime.strptime(raw.strip()[:19], "%Y:%m:%d %H:%M:%S")
        except ValueError:
            taken = None
    gps = exif.get_ifd(0x8825)
    place = None
    try:
        if gps and 2 in gps and 4 in gps:
            lat = _degrees(gps[2]) * (-1 if gps.get(1) == "S" else 1)
            lon = _degrees(gps[4]) * (-1 if gps.get(3) == "W" else 1)
            if math.isfinite(lat) and math.isfinite(lon) and (lat, lon) != (0.0, 0.0):  # no fix: no place
                place = (round(lat, 5), round(lon, 5))
    except (TypeError, ValueError, ZeroDivisionError):
        place = None
    return taken, place


_HEIF = []


def _heif() -> None:
    """Let Pillow open iPhone HEIC photos (once)."""
    if _HEIF:
        return
    _HEIF.append(True)
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except ImportError:
        pass


def _degrees(dms) -> float:
    d, m, s = (float(x) for x in dms)
    return d + m / 60 + s / 3600
