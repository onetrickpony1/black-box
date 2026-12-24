"""A link that opens the DigiD app on the owner's own phone, beside the QR code of a DigiD login. This one site only, and off
unless `errand_digid_link = true` in config.toml.

DigiD's app scans the QR code on another screen. An owner with only their phone can't do that, and DigiD's own page opens the app
through a link instead. This makes that same link out of what the page's code holds.

It gives up a protection. After a scan the app has the letters on the page compared with its own; a link says that the login
was started on this phone, and then it doesn't. That comparison is what stops somebody else's login from being approved by the
owner, so these stand in for it, all checked here or in the session and none left to the model:

- the page in front is https on digid.nl itself, by the address the browser gives (`on_site`);
- the owner asked for this errand, and in the last ten minutes gave it a code from their app that was typed on this same site
  (`Session._app_link`): a login they know of;
- the message says what they log in to, as the page has it, to compare with the app before their PIN. No name, no link;
- what the code holds is a login and nothing else (`link`): no other action, host or unknown part.

The link is a secret while it lasts. It is in the message to the owner and nowhere else on this side: no log, no file.

How the page and the link look is taken from public sources and hasn't been tried on a real login.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote, urlsplit

OPENS = "https://app.digid.nl/digid-app"
SCHEME = "digid-app-auth://"
WITHIN = 10 * 60  # seconds after the owner gave the code from their app
NAME_CHARS = 60
KEYS = {"app_session_id", "lb", "at", "host"}
_SESSION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_VALUE = re.compile(r"[A-Za-z0-9._:+-]{1,64}")
_TO = re.compile(r"(?:Inloggen bij|Log in to|Logging in to)\s+(\S.*)", re.IGNORECASE)

# Runs in the page in front, apart from the page's own scripts
PAGE_JS = r"""
const block = document.getElementById('app_verification_code');
const holder = block && (block.hasAttribute('data-code') ? block : block.querySelector('[data-code]'));
const shown = e => e.checkVisibility ? e.checkVisibility() : true;
return {code: holder ? holder.getAttribute('data-code') : '',
  heads: [...document.querySelectorAll('h1, h2, h3')].filter(shown).map(e => e.innerText).slice(0, 20),
  text: (document.body ? document.body.innerText : '').slice(0, 6000)};
"""


def wanted() -> bool:
    """Whether the owner turned it on."""
    from ..config import ConfigError, load_config

    try:
        return load_config().errand_digid_link is True
    except ConfigError:
        return False


def on_site(url: str) -> bool:
    """Whether an address, as the browser gives it, is a page of DigiD itself."""
    url = str(url or "")
    if not re.fullmatch(r"[\x21-\x7e]+", url) or "\\" in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    return parts.scheme == "https" and "@" not in parts.netloc and port in (None, 443) and \
        (host == "digid.nl" or bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+digid\.nl", host)))


def link(payload: str) -> str:
    """The link for what a login's QR code holds, or "" when that is anything else than a login at DigiD."""
    payload = str(payload or "")
    if not payload.startswith(SCHEME):
        return ""
    parts = [p.split("=", 1) for p in payload[len(SCHEME):].split("&")]
    if any(len(p) != 2 for p in parts):
        return ""
    got = dict(parts)
    if len(got) != len(parts) or set(got) != KEYS or got["host"] != "digid.nl" or not _SESSION.fullmatch(got["app_session_id"]) or \
            not all(_VALUE.fullmatch(v) for v in got.values()):
        return ""
    # the app takes all that follows "data=" and decodes it, so the "&" in it has to be encoded
    return f"{OPENS}?browser=safari&data={quote(payload, safe='')}"


def _clean(name: str) -> str:
    """A name from the page, with nothing in it that the chat would take for markup or that can't be seen."""
    name = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in unicodedata.normalize("NFC", name))
    name = " ".join(re.sub(r"[^\w .,&'()+-]|_", " ", name).split()).strip(" .,-")
    return name if len(name) <= NAME_CHARS else name[:NAME_CHARS - 1].rstrip() + "…"


def service(heads: list, text: str) -> str:
    """What the owner is logging in to, as the page says ("Inloggen bij Example Clinic"), or "" when it doesn't, or names several."""
    for lines in ([" ".join(str(h).split()) for h in heads or []], str(text or "").splitlines()):
        names = {_clean(m[1]) for line in lines if len(line) <= 160 and (m := _TO.fullmatch(line.strip()))}
        names = {n for n in names if re.search(r"[^\W\d_]{2}", n)}
        if names:
            return names.pop() if len(names) == 1 else ""
    return ""


def offered(desktop) -> tuple[str, str]:
    """What the page in front logs in to, and the link for its code; ("", "") unless it is DigiD's and both can be read."""
    url, page = desktop.read_top(PAGE_JS)
    if not on_site(url):
        return "", ""
    name, to = service(page.get("heads"), page.get("text")), link(page.get("code"))
    return (name, to) if name and to else ("", "")


def message(name: str, to: str, again: bool = False) -> str:
    return ((("The link before this one is over. " if again else "") + f"On this phone only: <{to}> opens the DigiD app. You log in to "
             f"\"{name}\". Opened this way the app doesn't ask you to compare the letters, so before you give your PIN, look whether it names "
             f"\"{name}\" too. If it doesn't, stop there."))
