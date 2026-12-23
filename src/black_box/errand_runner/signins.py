"""The owner's sign-ins, brought from their own Firefox to the errand browser as an errand starts.

A copy, not their profile itself: Firefox can't open one profile twice, and the errand browser's remote control and
settings have no place in the browser they use every day. Their profile is only ever read. What comes along is what
keeps a site signed in: cookies, and the small stores some sites use instead. No saved passwords, history or cards.

An errand reads whatever pages it meets, and one of them may try to talk it into something. So the accounts that
open all the others, or hold money, stay behind: email accounts, banks, password managers, government logins
(`KEPT_OUT`). In config.toml, `errand_allow_sites` lets one through and `errand_block_sites` keeps more out.
"""

from __future__ import annotations

import configparser
import logging
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

log = logging.getLogger(__name__)

KEPT_OUT = (
    # email accounts, which can reset every other password
    "google.com", "google.com.mt", "google.nl", "gmail.com", "youtube.com", "live.com", "microsoft.com",
    "microsoftonline.com", "outlook.com", "office.com", "icloud.com", "apple.com", "yahoo.com", "proton.me",
    "protonmail.com", "fastmail.com", "zoho.com", "gmx.net", "gmx.com",
    # money
    "paypal.com", "revolut.com", "wise.com", "bunq.com", "n26.com", "monzo.com", "bov.com", "hsbc.com",
    "hsbc.com.mt", "ing.nl", "ing.com", "abnamro.nl", "abnamro.com", "rabobank.nl", "asnbank.nl", "sns.nl", "knab.nl",
    "triodos.nl", "stripe.com", "coinbase.com", "binance.com", "kraken.com", "crypto.com", "degiro.nl", "degiro.com",
    # password managers and government logins
    "1password.com", "bitwarden.com", "lastpass.com", "dashlane.com", "nordpass.com", "digid.nl", "gov.mt",
)
BANK = re.compile(r"bank", re.IGNORECASE)
STORE_MAX = 5_000_000  # bytes of one site's own storage: a sign-in is small, more is a cache


def real_profile(home: Path | None = None) -> Path | None:
    """The profile the owner's Firefox opens, from its profiles.ini. None when there is none."""
    home = home or Path.home()
    for base in (home / ".config/mozilla/firefox", home / ".mozilla/firefox"):
        ini = configparser.ConfigParser(interpolation=None)
        try:
            if not ini.read(base / "profiles.ini", encoding="utf-8"):
                continue
        except (configparser.Error, UnicodeDecodeError):
            continue
        # the installed Firefox's own choice first, then the old "default" mark, then the only one there is
        named = [ini[s]["Default"] for s in ini.sections() if s.startswith("Install") and "Default" in ini[s]]
        profiles = [s for s in ini.sections() if s.startswith("Profile") and "Path" in ini[s]]
        named += [ini[s]["Path"] for s in sorted(profiles, key=lambda s: ini[s].get("Default") != "1")]
        for name in named:
            path = base / name  # an absolute path stays as it is
            if (path / "cookies.sqlite").is_file():
                return path
    return None


def kept_out(host: str, allow: list[str] = (), block: list[str] = ()) -> bool:
    """Whether a site's sign-in stays behind. A name covers its subdomains; the owner's own lists win."""
    host = host.lower().strip(".")

    def among(names) -> bool:
        return any(host == n or host.endswith("." + n) for n in (str(x).lower().strip(". ") for x in names) if n)

    if among(block):
        return True
    return not among(allow) and (among(KEPT_OUT) or bool(BANK.search(host)))


def bring(dest: Path, source: Path | None, allow: list[str] = (), block: list[str] = ()) -> int:
    """Brings the sign-ins in `source` that are newer than those in `dest`, a profile no Firefox has open. What was
    signed in to in the errand browser itself stays. Returns how many sites came with cookies."""
    if source is None or source.resolve() == Path(dest).resolve():
        return 0

    def out(host: str) -> bool:
        return kept_out(host, allow, block)

    sites = _cookies(Path(dest), source, out)
    _storage(Path(dest), source, out)
    return sites


def _cookies(dest: Path, source: Path, out) -> int:
    with tempfile.TemporaryDirectory(dir=dest, prefix="signins-") as tmp:  # in the profile: private, never /tmp
        copy = Path(tmp) / "cookies.sqlite"
        for end in ("", "-wal"):  # Firefox may have it open and locked: a copy with its log opens as it stood
            if (source / f"cookies.sqlite{end}").exists():
                shutil.copyfile(source / f"cookies.sqlite{end}", f"{copy}{end}")
        with closing(sqlite3.connect(copy)) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("Firefox was writing its cookies just then")
            hosts = [h for (h,) in db.execute("SELECT DISTINCT host FROM moz_cookies")]
            db.executemany("DELETE FROM moz_cookies WHERE host = ?", [(h,) for h in hosts if out(h)])
            db.execute("DELETE FROM moz_cookies WHERE originAttributes LIKE '%userContextId%' "
                       "OR originAttributes LIKE '%privateBrowsingId%'")  # another container's sign-in, or a private one
            db.commit()
            sites = len({h.strip(".") for (h,) in db.execute("SELECT DISTINCT host FROM moz_cookies")})
            version = db.execute("PRAGMA user_version").fetchone()[0]
            target = dest / "cookies.sqlite"
            if not target.exists():
                db.execute("VACUUM INTO ?", (str(target),))
                os.chmod(target, 0o600)
                return sites
        with closing(sqlite3.connect(target, timeout=5)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != version:
                # after an update, until the owner's own Firefox has been opened once
                log.warning("the owner's Firefox keeps cookies in another version's format: not brought this time")
                return 0
            db.execute("ATTACH ? AS theirs", (str(copy),))
            names = [r[1] for r in db.execute("PRAGMA table_info(moz_cookies)") if r[1] != "id"]
            changed = "updateTime" if "updateTime" in names else "creationTime"
            cols = ", ".join(names)
            db.execute(f"""INSERT OR REPLACE INTO main.moz_cookies ({cols})
                SELECT {cols} FROM theirs.moz_cookies AS t WHERE NOT EXISTS (
                    SELECT 1 FROM main.moz_cookies AS m WHERE m.name = t.name AND m.host = t.host AND m.path = t.path
                    AND m.originAttributes = t.originAttributes AND m.{changed} >= t.{changed})""")
            db.commit()
        os.chmod(target, 0o600)
    return sites


def _newest(folder: Path) -> float:
    return max((p.stat().st_mtime for p in folder.rglob("*") if p.is_file()), default=0.0)


def _storage(dest: Path, source: Path, out) -> None:
    """Local storage and small databases, one folder per site, where the owner's are newer."""
    theirs, ours = source / "storage/default", dest / "storage/default"
    for site in sorted(theirs.glob("http*+++*")) if theirs.is_dir() else []:
        origin, _, attributes = site.name.partition("^")
        host = origin.split("+++", 1)[1].partition("+")[0]
        if out(host) or "userContextId" in attributes or "privateBrowsingId" in attributes:
            continue
        for kind in ("ls", "idb"):
            folder, target = site / kind, ours / site.name / kind
            try:
                if not folder.is_dir() or sum(p.stat().st_size for p in folder.rglob("*")) > STORE_MAX:
                    continue
                if target.is_dir() and _newest(target) >= _newest(folder):
                    continue
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(folder, target, symlinks=True)
                meta = site / ".metadata-v2"
                if meta.exists() and not (target.parent / meta.name).exists():
                    shutil.copy2(meta, target.parent / meta.name)
            except OSError as exc:  # changing as it was read: the next errand brings it
                log.info("a site's storage wasn't brought: %s", type(exc).__name__)


def for_errand(profile: Path) -> int:
    """What the supervisor calls before the browser starts. Never stops an errand: without it, it runs signed out."""
    from ..config import load_config

    try:
        cfg = load_config()
        if not cfg.errand_signins:
            return 0
        return bring(profile, real_profile(), cfg.errand_allow_sites, cfg.errand_block_sites)
    except Exception as exc:  # noqa: BLE001
        log.warning("the owner's sign-ins couldn't be brought: %s: %s", type(exc).__name__, exc)
        return 0
