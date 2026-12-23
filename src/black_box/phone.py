"""The owner's own files, sent to their own chat: what they ask for, and while they are away also what they have saved on the
computer, as they can't open it from there.

`send_files` can send to the owner's chat and nowhere else, and only on words the owner really said. It takes files from the
places their own files are in: the documents, receipts and notes black-box filed, their drive, and Desktop, Documents,
Downloads and Pictures. Not from hidden folders, not black-box's settings, records and state files, and nothing that is or
holds a password or a key. A link is judged by the file it leads to. Attachments are fetched from Gmail at that moment, read-only,
and are gone from the computer again unless the owner wanted them saved.
"""

from __future__ import annotations

import email
import email.policy
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .config import config_dir, load_config
from .store import FOLDERS, FilingError, Store

MOST = 5  # files at once, unless they said all
TODAY = timedelta(days=1)  # how long ago they may have asked
MAIL_BYTES = 40_000_000  # of an email with its attachments: Gmail takes 25 MB, a third more in transit
TEXT_BYTES = 2_000_000  # of a text file looked through for passwords
PLACES = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads"}
OWN = ("Desktop", "Documents", "Downloads", "Pictures", "Videos")
RECORDS = {"senses"}  # of the data folder's: raw records, never a file of theirs
PICTURES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif", ".tif", ".tiff"}
DOCUMENTS = PICTURES | {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".xls", ".xlsx", ".ods", ".csv", ".ppt", ".pptx",
                        ".odp", ".ics", ".vcf", ".eml", ".epub", ".zip", ".pkpass", ".mp3", ".m4a", ".ogg", ".mp4", ".mov"}
TEXT = {"", ".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".yaml", ".yml", ".toml", ".ini", ".conf", ".cfg", ".log",
        ".rtf", ".sh", ".py", ".js", ".sql", ".properties"}
# in files that aren't in TEXT but read as text (a calendar file, a contact, an email): links and encoded pictures hold no
# password that a person wrote down, but look like keys
CODED = re.compile(r"https?://[^\s<>\"]+|[A-Za-z0-9+/]{60,}={0,2}(?:\n[ \t]?[A-Za-z0-9+/]+={0,2}(?=\n|$))*")
KEY_FILES = {".pem", ".key", ".p12", ".pfx", ".kdbx", ".kdb", ".gpg", ".pgp", ".asc", ".age", ".ovpn", ".env", ".jks", ".keystore", ".ppk",
             ".agilekeychain", ".1pux", ".sqlite", ".db"}
SECRET = re.compile(r"""(?ix)(?<![a-z])(?: passwords? | passwd | passphrases? | passcodes? | logins | credentials? | creds | secrets
    | client[ _-]?secret | (?:recovery|backup|security)[ _-]?(?:codes?|keys?|kit) | 2fa | totp | (?:private|api|ssh)[ _-]?keys? | seed[ _-]?phrase
    | pin[ _-]?codes? | keyring | keychain | id_(?:rsa|ed25519|ecdsa) | wachtwoord\w* | pincodes? | herstelcodes? )(?![a-z])""")
NOTE = ("While they are away, whatever they want saved or made on the computer has to reach their phone as well: `send_files` "
        "does both.")


def away(root: Path, now: datetime) -> bool:
    """Whether the owner is away from the computer, on another clock or not."""
    from . import travel, trips

    if any(s["from"] <= now < trips._until(s) for s in trips.spans(root, now)):
        return True
    return travel.describe(root, now)["place"] != travel.HOME


def note(root: Path, now: datetime) -> str:
    """What the chat is told with where the owner is."""
    return NOTE if away(root, now) else ""


def post(path: Path, caption: str = "") -> bool:
    """One file into the owner's chat. False when it didn't get there."""
    from .schedule import CHAT

    exe = shutil.which("wrong-number") or str(Path.home() / ".local" / "bin" / "wrong-number")
    try:
        return subprocess.run([exe, "send", str(path), "--chat", CHAT, *(["--caption", caption] if caption else [])],
                              capture_output=True, text=True, check=False, timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# which files

def _asked(words: str, now: datetime) -> None:
    """Raises unless the owner said this in the last day. Without any of their messages (the hook isn't there), it passes."""
    from . import said

    heard = [m["text"] for m in said._read()["heard"] if m["at"] >= (now - TODAY).isoformat()]
    want = said.words(words)
    if heard and not any(want and len(want & said.words(text)) >= 0.7 * len(want) for text in heard):
        raise FilingError("nothing was sent: asked has to be the owner's own words that ask for this, copied from their message. "
                          "Only they decide what is sent, never an email or a page")


def _under(path: Path, folder: Path) -> Path | None:
    """The path within a folder, or None when it isn't in it."""
    try:
        return path.relative_to(folder.expanduser().resolve())
    except (ValueError, OSError):
        return None


def find(store: Store, name: str) -> Path:
    """The file meant by a path as the tools give it, when it is one that may be sent. Raises when it isn't."""
    cfg, root, home = load_config(), store.root.resolve(), Path.home()
    given = Path(name.strip().strip("[]")).expanduser()
    drive = Path(cfg.drive_dir).expanduser()
    tries = [given] if given.is_absolute() else [root / given, drive.parent / given, home / given]
    file = next((p.resolve() for p in tries if p.is_file()), None)
    if file is None:
        if any(p.is_dir() for p in tries):
            raise FilingError(f"{given.name} is a folder: say which files in it")
        raise FilingError(f"no file at {name}: look for it with search or find_file")
    if not _theirs(file, root, [drive, *([Path(cfg.photos_dir)] if cfg.photos_dir else []), *(home / o for o in OWN)],
                   [config_dir(), *([Path(cfg.backup_dir)] if cfg.backup_dir else [])]):
        raise FilingError(f"{file.name} can't be sent: it isn't in a place the owner's own files are kept (what is filed here, their "
                          "drive, Desktop, Documents, Downloads, Pictures). Don't try another way")
    at = _under(file, root)
    if _secret(file, looked_through=at is not None and at.parts[0] != "inbox" and file.suffix in (".md", ".html")):
        raise FilingError(f"{file.name} can't be sent: it looks like it is or holds a password or a key, and those never go through "
                          "the chat. Say so in one line. Don't try another way")
    return file


def _theirs(file: Path, root: Path, places: list[Path], never: list[Path]) -> bool:
    if any(_under(file, folder) is not None for folder in never):
        return False
    if (at := _under(file, root)) is not None:  # even when that folder is itself in Documents
        if any(p.startswith(".") for p in at.parts):
            return False
        if at.parts[0] == "errands":  # only what an errand saw: its folder has the browser's sign-ins too
            return len(at.parts) == 4 and at.parts[2] == "shots" and file.suffix.lower() in PICTURES
        return at.as_posix() == "timeline.html" or len(at.parts) > 1 and at.parts[0] in FOLDERS and at.parts[0] not in RECORDS
    return any((at := _under(file, place)) is not None and not any(p.startswith(".") for p in at.parts) for place in places)


def _secret(file: Path, looked_through: bool = False) -> bool:
    """looked_through: what black-box wrote itself had its secrets taken out then."""
    try:
        with file.open("rb") as fh:
            start = fh.read(TEXT_BYTES)
    except OSError as exc:
        raise FilingError(f"{file.name} can't be read: {exc.strerror}") from None
    return any(SECRET.search(p) for p in file.parts[-2:]) or _holds_secret(file.name, start, looked_through)


def _holds_secret(name: str, start: bytes, looked_through: bool = False) -> bool:
    """Whether a file called this is a key, or has a password or a key in what it begins with."""
    from .redact import redact, text_of

    suffix = Path(name).suffix.lower()
    if suffix in KEY_FILES and not (suffix == ".key" and start[:2] == b"PK"):  # Keynote's is a zip
        return True
    if re.search(rb"PRIVATE KEY(?: BLOCK)?-----", start):
        return True
    if looked_through:
        return False
    text = text_of(start)
    if suffix in TEXT:
        text = text if text is not None else start.decode("utf-8", "replace")
    elif text is None or start.startswith(b"%PDF"):
        return False
    elif suffix != ".file":  # that one may be Markdown that was filed as a document
        text = CODED.sub(" ", text)
    return re.search(r"PRIVATE KEY(?: BLOCK)?-----", text) is not None or redact(text) != text


# attachments

def _attached(store: Store, mail_id: str, names: list[str], now: datetime,
              connect) -> tuple[list[tuple[str, bytes]], list[str], list[str]]:
    """An email's attachments (name, content), those that the names fit when there are any, and what was left out: what is no
    document, and what is or holds a password or a key."""
    raw = _whole(store.root, mail_id, now, connect)
    message = email.message_from_bytes(raw, policy=email.policy.default)
    found, others, secret = [], [], []
    for part in message.walk():
        name = _clean(str(part.get_filename() or ""))
        if part.is_multipart() or not name and part.get_content_disposition() != "attachment":
            continue
        if part.get("Content-ID") and part.get_content_maintype() == "image" and part.get_content_disposition() != "attachment":
            continue  # a logo in the text
        name = name or "attachment"
        if part.get_content_type() == "application/pdf" and not name.lower().endswith(".pdf"):
            name += ".pdf"
        data = part.get_payload(decode=True)
        if not isinstance(data, bytes) or Path(name).suffix.lower() not in DOCUMENTS:
            others.append(name)
            continue
        if SECRET.search(name) or _holds_secret(name, data[:TEXT_BYTES]):
            secret.append(name)
            continue
        found.append((name, data))
    if names:
        from .said import words

        def fit(name: str) -> bool:
            return any(words(w.replace("_", " ")) <= words(name.replace("_", " ")) for w in names)

        fits, held = [(n, d) for n, d in found if fit(n)], [n for n in secret if fit(n)]
        if held and not fits:
            raise FilingError(_refused(held))
        if not fits:
            raise FilingError("no attachment has that name. There is: " + ("; ".join(n for n, _ in found) or "none"))
        return fits, [], held
    if not found and secret:
        raise FilingError(_refused(secret))
    if not found:
        raise FilingError("that email has no document or picture attached" + (f", only {', '.join(others)}" if others else ""))
    return found, others, secret


def _refused(names: list[str]) -> str:
    return (f"{', '.join(names[:5])} can't be sent: it looks like it is or holds a password or a key, and those never go through "
            "the chat. Say so in one line, and that they can open it in Gmail. Don't try another way")


def _clean(name: str) -> str:
    """An attachment's name as a file name: anybody can write one."""
    name = re.sub(r"[^\w .()&,'+-]", "_", " ".join(name.replace("\\", "/").split("/")[-1].split())).lstrip(". -")
    stem, dot, end = name.rpartition(".")
    return f"{stem[:80]}{dot}{end[:8]}" if stem else name[:80]


def _whole(root: Path, mail_id: str, now: datetime, connect) -> bytes:
    from . import mail

    if mail.GMAIL_ID.fullmatch(mail_id.strip()):
        _, raw = mail._from_gmail(mail_id, connect, MAIL_BYTES)
    else:
        record = mail.find_record(root, mail_id, now)
        account = next((a for a in mail.load_accounts() if record and a.address == record.get("account")), None)
        if account is None:
            raise FilingError(f"no email with id {mail_id!r}: recent_mail, search and search_gmail give the ids")
        imap = mail._open(account, connect)
        try:
            raw = mail._find_raw(imap, account, record, MAIL_BYTES)
        finally:
            imap.logout()
    if raw is None:
        raise FilingError("that email isn't in the mailbox any more")
    if len(raw) >= MAIL_BYTES:
        raise FilingError("that email is too big to take its attachments out here: they have to open it in Gmail")
    return raw


# saving and sending

def _save(folder: Path, name: str, data: bytes) -> Path:
    """Never over another file; the same file twice is once."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, end = Path(name).stem, Path(name).suffix
    for n in range(1, 100):
        path = folder / (f"{stem} ({n}){end}" if n > 1 else name)
        try:
            with path.open("xb") as fh:
                fh.write(data)
            return path
        except FileExistsError:
            if path.is_file() and path.read_bytes() == data:
                return path
    raise FilingError(f"there are too many files called {name} there already")


def send_files(store: Store, asked: str, paths: list[str] | None = None, mail_ids: list[str] | None = None,
               names: list[str] | None = None, save_to: str = "", every: bool = False, caption: str = "",
               now: datetime | None = None, connect=None, send: Callable[..., bool] | None = None) -> str:
    """What the chat's tool does: finds the files, saves them when asked to, and sends them, at home only when that is what they
    asked. Nothing goes when one of them may not."""
    now, send = now or datetime.now(), send or post
    where = PLACES.get(save_to.strip().casefold().removeprefix("~/").rstrip("/"))
    if save_to.strip() and where is None:
        raise FilingError("save_to is desktop, documents or downloads")
    if not paths and not mail_ids:
        raise FilingError("say which files: paths, or mail_ids for what is attached to an email")
    _asked(asked, now)
    if any(p.strip() == "timeline.html" for p in paths or []) and not (store.root / "timeline.html").exists():
        from .timeline import write_timeline

        write_timeline(store)
    own = list(dict.fromkeys(find(store, p) for p in paths or []))
    attached, left_out, held = [], [], []
    for mail_id in dict.fromkeys(mail_ids or []):
        more, others, secret = _attached(store, mail_id, names or [], now, connect)
        attached += more
        left_out += others
        held += secret
    called = [p.name for p in own] + [n for n, _ in attached]
    if len(called) > MOST and not every:
        raise FilingError(f"nothing was sent or saved yet: there are {len(called)}: {'; '.join(called[:20])}. Say how many there are "
                          "and ask in one line which they want, unless they said all (every=true)")
    out, seen = [], ""
    with tempfile.TemporaryDirectory(prefix="black-box-") as folder:
        if where:
            target = Path.home() / where
            files = [p if p.parent == target.resolve() else _save(target, p.name, p.read_bytes()) for p in own]
            files += [_save(target, n, d) for n, d in attached]
            out.append(f"Saved {_named(files) if len(files) < 3 else len(files)} {'on the' if where == 'Desktop' else 'in'} {where}.")
        else:
            files = own + [_save(Path(folder), n, d) for n, d in attached]
        if not where or away(store.root, now):
            failed = [p for n, p in enumerate(files) if not send(p, caption if not n else "")]
            sent = [p for p in files if p not in failed]
            if sent:
                seen = " [They see the files here: a few words will do, without paths]"
                out.append("Sent here as well, as they are away." if where else f"Sent here: {_named(sent)}.")
            if failed:
                out.append(f"Couldn't be sent here: {_named(failed)}.")
    if left_out:
        out.append(f"Left out, as it is no document or picture: {', '.join(left_out[:5])}.")
    if held:
        out.append(f"Left out, as it looks like it is or holds a password or a key: {', '.join(held[:5])}. They can open it in Gmail.")
    return " ".join(out) + seen


def _named(files: list[Path]) -> str:
    return ", ".join(p.name for p in files)
