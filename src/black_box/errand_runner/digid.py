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
- what the code holds is a login and nothing else (`link`): no other action, host or unknown part;
- when it holds the letters of the app as well, they are the ones the owner gave: that much of the comparison is still made.

The link is a secret while it lasts. It is in the message to the owner and nowhere else on this side: no log, no file.

The page is as one real login had it in December 2026: "Inloggen bij" with the organisation on the next line, and a code with an empty
`lb` and the app's letters. The link is taken from public sources, and the app took it at that login. Once the owner has confirmed, the
app opens the phone's own browser at digid.nl, which knows of no login and says to log in again; the errand's browser has gone on.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote, urlsplit

OPENS = "https://app.digid.nl/digid-app"
SCHEME = "digid-app-auth://"
WITHIN = 10 * 60  # seconds after the owner gave the code from their app
NAME_CHARS = 60
LETTERS = "verification_code"  # the ones the app showed and the owner gave; not in every code
PARTS = {"app_session_id": re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE),
         "lb": re.compile(r"[A-Za-z0-9._:+-]{0,64}"),  # empty on the page as it is now
         "at": re.compile(r"\d{10}", re.ASCII), "host": re.compile(r"digid\.nl"), LETTERS: re.compile(r"[A-Z]{4}")}
_KEY = re.compile(r"[A-Za-z_]{1,30}")
_TO = re.compile(r"(?:Inloggen bij|Log in to|Logging in to)(?:\s+(\S.*)|:?)", re.IGNORECASE)
_NO_NAME = re.compile(r"(?:stap|step) \d.*|scan\b.*|digid", re.IGNORECASE)  # what else stands on that page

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


def link(payload: str, given: str = "") -> tuple[str, str]:
    """The link for what a login's QR code holds, or "" and why not: anything else than a login at DigiD, or one for other letters
    than the owner gave from their app. The reason names parts of it at most, never what is in them."""
    payload = str(payload or "")
    if not payload.startswith(SCHEME):
        return "", "payload: another kind" if payload else "payload: none"
    parts = [p.partition("=") for p in payload[len(SCHEME):].split("&")]
    got = {k: v for k, _, v in parts}
    if unknown := [k if _KEY.fullmatch(k) else "?" for k in got if k not in PARTS]:
        return "", f"payload: unknown {', '.join(unknown[:5])}"
    if len(got) != len(parts) or not all(eq for _, eq, _ in parts):
        return "", "payload: not key=value once each"
    if missing := [k for k in PARTS if k not in got and k != LETTERS]:
        return "", f"payload: without {', '.join(missing)}"
    if odd := [k for k, v in got.items() if not PARTS[k].fullmatch(v)]:
        return "", f"payload: unexpected form of {', '.join(odd)}"
    if LETTERS in got and got[LETTERS] != given.upper():
        return "", "other letters than the owner gave"
    # the app takes all that follows "data=" and decodes it, so the "&" in it has to be encoded
    return f"{OPENS}?browser=safari&data={quote(payload, safe='')}", ""


def _clean(name: str) -> str:
    """A name from the page, with nothing in it that the chat would take for markup or that can't be seen."""
    name = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in unicodedata.normalize("NFC", name))
    name = " ".join(re.sub(r"[^\w .,&'()+-]|_", " ", name).split()).strip(" .,-")
    return name if len(name) <= NAME_CHARS else name[:NAME_CHARS - 1].rstrip() + "…"


def service(heads: list, text: str) -> str:
    """What the owner is logging in to, as the page says ("Inloggen bij Example Clinic", also with the name on the next line), or ""
    when it doesn't, or names several."""
    body = [line for line in (" ".join(t.split()) for t in str(text or "").splitlines()) if line]
    for lines, after in (([" ".join(str(h).split()) for h in heads or []], []), (body, body[1:])):
        names = set()
        for i, line in enumerate(lines):
            if len(line) <= 160 and (m := _TO.fullmatch(line)):
                names.add(_clean(m[1] or (after[i] if i < len(after) else "")))
        names = {n for n in names if re.search(r"[^\W\d_]{2}", n) and not _NO_NAME.fullmatch(n)}
        if names:
            return names.pop() if len(names) == 1 else ""
    return ""


def offered(desktop, given: str) -> tuple[str, str, str]:
    """What the page in front logs in to, the link for its code, and why there is none, in words of our own. given: the letters the
    owner gave from their app."""
    url, page = desktop.read_top(PAGE_JS)
    if not url:
        return "", "", "page changed"
    if not on_site(url):
        return "", "", "other site"
    if not (name := service(page.get("heads"), page.get("text"))):
        return "", "", "no name"
    to, why = link(page.get("code"), given)
    return name, to, why


def message(name: str, to: str, again: bool = False) -> str:
    return (("The link before this one is over. " if again else "") + f"On this phone: [open the DigiD app]({to}). Only go on if the app "
            f"names \"{name}\". Your browser may then say that you have to log in again: ignore that, I carry on here.")
