"""The errand runner's safety rules, in code: what a click, a key or typed text may do.

Nothing here trusts the model. Each action is judged twice: by what the model says it does (a click declares
`commits`), and by what is really under the cursor or in focus, read from the page by the browser itself (a
`probe`, see desktop.PROBE_JS). Either one saying "final" is enough to stop it without the owner's yes.

A probe is a dict:

    kind      "element", "iframe", "popup" (a dropdown list the browser draws), "dialog" (alert/confirm) or "none"
    tag, type, role, text, value, aria, title, name, id, placeholder, autocomplete, href, checked, disabled
    label     the text of the <label> of a form field
    link      True for a real link (an <a href> that goes somewhere)
    submit    True when clicking it submits its form
    form      {"action", "method", "ticked": [labels of ticked checkboxes], "default": probe of its first submit, with
              where that one sends it}
    implied   as a form's default: it has no button, and the browser itself sends it on Return
    src       an iframe's address, and `now` where it is by now
    inner     a probe of what is there inside another site's frame ("iframe"), which can be a frame again. Without it the
              frame couldn't be read, so it may be anything
    dialog    the text of an open alert or confirm dialog
    plain     True when it was read through the accessibility interface (a11y.py), which doesn't tell a form's
              address or a button's part in it: then every button that may send a form counts as a final step.
              With kind "none" it means that nothing there could be read, which isn't the same as nothing there
    near      with plain: the words beside a box
    around    the words around a text box, further than near
    place     without plain: where it stands in a row of small boxes, as [2, 6]: each takes one character of a code
    filled    whether there is something in it already
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import codes

# Words on a button that make it the last step: paying, booking, confirming, sending, cancelling, signing up,
# accepting an offer or changing a plan. Plain navigation ("Continue to payment", "Next", "Book a table" as a
# link) doesn't match.
FINAL_WORDS = re.compile(
    r"\b(confirm\w*|pay|pay now|purchase|buy( now)?|place (my |the |your )?order|order now|"
    r"complete (my |the |your )?(booking|order|purchase|reservation|payment|request|return)|"
    r"book (now|it|this|and pay)|reserve (now|it|this)|"
    r"submit (my |the |your )?(booking|order|request|return|application|payment)|send( it| now| request)?|"
    r"cancel (my |your |the )?(membership|subscription|plan|trial|booking|order|reservation|appointment|account)|"
    r"yes,? cancel|unsubscribe|subscribe|sign (me )?up|join( now| the club| today)?|register|enrol+|"
    r"accept( (the |this )?(offer|deal|discount|upgrade|quote|terms and (pay|book)))?|claim|redeem|"
    r"keep (my |the )?(discount|offer|deal)|switch (to|plan)|upgrade|downgrade|change (my |the |your )?plan|"
    r"pause( (my |the )?(membership|subscription|plan))?|renew|start (my |your )?(free )?(trial|membership|subscription)|"
    r"i'?m sure|delete|donate|transfer|request (a )?(redelivery|refund|return|collection|callback))\b",
    re.IGNORECASE)
# "Accept" on a cookie banner is noise, not an offer
COOKIE_WORDS = re.compile(r"\b(accept|allow|reject|deny) (all|cookies|selected|necessary|essential|only)\b|\bcookie",
                          re.IGNORECASE)
# and only these words of it: "Accept all" at the end or before "and ...", with "cookies" or what else a banner lists.
# "Accept all terms", "Buy cookies" and what comes after "and" are judged like any other label
_KINDS = (r"all|any|selected|necessary|essential|only|optional|additional|recommended|required|strictly|non-?essential|analytics|"
          r"marketing|functional|statistics|performance|preference|advertising|tracking|third-?party|the|these|those|our|your|use|of")
COOKIE_PHRASE = re.compile(
    rf"\b(accept|allow|reject|deny)( ({_KINDS}))*( cookies?\b( only\b)?| (all|selected|necessary|essential|only)"
    r"( (purposes|partners|vendors|trackers|tracking|technologies|categories|choices|services))?"
    r"(?= ?($|[^\w\s]|(and|or|to|then)\b)))|"
    r"\b(confirm|save) (my |your |the )?cookies? (settings|preferences|choices|consent)\b", re.IGNORECASE)
COOKIE_REST = re.compile(r"\b(i|yes|ok|okay|and|continue|proceed|close|to|the|this|site|website|manage|change|settings|"
                         r"preferences|policy|cookies?|confirm|save|my|your|choices|consent)\b|[\W_]", re.IGNORECASE)
CLOSE = re.compile(r"close|dismiss|[×✕✖x]", re.IGNORECASE)  # a pop-up's own button, saying only that
# the last part of a form's address that marks the step that commits
FINAL_PATHS = {"confirm", "pay", "purchase", "buy", "complete", "finish", "finalise", "finalize", "submit",
               "place-order", "placeorder", "join", "signup", "sign-up", "subscribe", "unsubscribe", "register",
               "enrol", "enroll", "cancel", "accept", "claim", "redeem", "upgrade", "downgrade", "pause", "renew",
               "delete", "checkout-complete", "order-complete"}
# a ticked box that adds something the owner didn't ask for: marketing, a club, insurance, an upsell
OPT_IN = re.compile(r"newsletter|marketing|offers|promotion|deals|\bnews\b|club|member|loyalty|insurance|protect|"
                    r"\bcover\b|subscri|\bsms\b|text me|partners|upgrade|add-?on|\bextra|priority|premium|donat|"
                    r"courtesy|valet|warranty|tips|updates", re.IGNORECASE)
CAPTCHA = re.compile(r"captcha|not a robot|\bi(\W?m| am) (a )?human|(are|re) (a )?human|human verification|security check|"
                     r"verify you are|verify (that )?you'?re", re.IGNORECASE)
CAPTCHA_FRAMES = re.compile(r"captcha|challenges\.cloudflare|turnstile|arkoselabs|funcaptcha", re.IGNORECASE)
PAY_FRAMES = re.compile(r"stripe|adyen|braintree|paypal|klarna|checkout|payment|pay\.|worldpay|square|card", re.IGNORECASE)
# fields nobody but the owner fills in
SECRET_AUTOCOMPLETE = re.compile(r"password|one-time-code|cc-|webauthn", re.IGNORECASE)
SECRET_NAME = re.compile(r"pass(word|wd|code|phrase)?\b|pwd|(^|[^a-z])pin([^a-z]|$)|pincode|otp|one.?time|"
                         r"verification.?code|security.?code|auth.?code|2fa|mfa|totp|cvc|cvv|csc|card.?(number|no|num)|"
                         r"cc.?(number|num)|expiry|exp.?(month|year|date)|iban|sort.?code|account.?number|"
                         r"captcha|characters you see", re.IGNORECASE)
# the same, for a box known only by what stands beside it: its own name and purpose aren't told in an ordinary browser
SECRET_NEAR = re.compile(r"\bsecret\b|\bcvn\b|\bmm ?/ ?yy|\bvalid (thru|until|to)\b|\b(last|first|enter|the|those|these) (the )?"
                         r"(\d|three|four|five|six|eight) ?-?digits?|\b(\d|three|four|five|six|eight)[ -]digits?\b(?! (phone|mobile))|"
                         r"^\W*digits?\b|\bdigit \d|type the (letters|characters|text)|"
                         r"\b(sms|text|email(ed)?|sent|login|log.?in|sign.?in|access|enter (the|your)|the|your) code\b", re.IGNORECASE)
# a frame that only holds card fields: another site's boxes can't be looked at while a program controls the browser
CARD_FRAMES = re.compile(r"stripe|adyen|braintree|worldpay|checkout\.com|squareup|hosted-?fields|card-?(number|field|entry)|"
                         r"\bcv[cv]\b", re.IGNORECASE)
# a box that only looks something up, and one that gives something of the owner's away: for a form without a button, where
# nothing else says what Return does
SEARCHES = re.compile(r"search|\bfind\b|\bq\b|query|keyword|filter|look.?up", re.IGNORECASE)
GIVES = re.compile(r"e-?mail|phone|mobile|message|comment|reply|review", re.IGNORECASE)
# A box for a one-time code, which the owner may hand over in the chat (codes.py), told from the ones nobody but they fill in.
# These read names as words: "verification_code_0" is "verification code 0" (_as_words)
_ONCE = r"(?:one ?time|single ?use|eenmalige?|einmal\w*)"
ONE_TIME = re.compile(rf"\b(?:otp|totp|2 ?fa|mfa|{_ONCE}|sms)(?: ?(?:pass ?(?:word|code|phrase)|pin ?code|pin|pass|"
                      r"wachtwoord|code))?", re.IGNORECASE)  # what makes "one-time PIN" and "sms-pincode" no PIN to keep
SURELY_CODE = re.compile(rf"\b(?:otp|totp|2 ?fa|mfa|{_ONCE} ?(?:pass|pin|code|wachtwoord)|sms ?(?:code|pin)|"
                         r"(?:two|2) ?(?:factor|step)|tweestaps\w*)", re.IGNORECASE)
# the last of these can be another kind of code too: a booking's confirmation code
_EITHER = (r"confirm\w*|bevestigings|best\w*|activat\w*|activer\w*|access|toegangs|link(?:ing)?|check|device|apparaat|identi\w*")
CODE_NAME = re.compile(r"\b(?:verif\w*|auth\w*|log ?in|sign ?in|inlog|aanmeld|text|tekst|e ?mail|app|koppel\w*|pair(?:ing)?|"
                       rf"controle|{_EITHER}) ?codes?\b", re.IGNORECASE)
EITHER_CODE = re.compile(rf"\b(?:{_EITHER}) ?codes?\b", re.IGNORECASE)
CODE_WORD = re.compile(r"codes?\b", re.IGNORECASE)
NUMBERED = re.compile(r"\b(?:digit|cijfer|character|teken|veld|field|box|input|vakje|of|van|von)s?\b|\d+", re.IGNORECASE)
OTHER_CODE = re.compile(r"\b(?:post(?:al)?|zip|country|land(?:en)?|area|region|dial\w*|discount|korting\w*|promo\w*|coupon|"
                        r"voucher|gift|cadeau\w*|actie|referral|invit\w*|sort|swift|bic|bar|qr|dress|booking|boekings?|"
                        r"reserv\w*|order|bestel|product|item|tracking|tax|vat|btw|currency|language|puk) ?codes?\b|"
                        r"\bcoupon\b|\bvoucher\b", re.IGNORECASE)
# whatever the owner said, never one of these: a password, a PIN to keep, a card, an account, a captcha
KEPT = re.compile(r"pass ?(?:word|wd|phrase)|\bpass\b|\bpwd|wachtwoord|passwort|kennwort|mot de passe|\bpuk\b|"
                  r"\bcv[cvn]2?\b|\bcsc\b|\bcards?\b|card ?n|kaart|\bpas ?n|\bcc\b|credit|debit|\bexpir|\bexp\b|vervaldatum|"
                  r"\biban\b|account ?n|rekening|\bbank|secret|geheim|captcha|\bimage\b|characters you see", re.IGNORECASE)
PIN = re.compile(r"\bpins?\b|pin ?code|pass ?code", re.IGNORECASE)
# the same, for the words around it
CARD_NEAR = re.compile(r"\bcv[cvn]2?\b|\bcsc\b|\bcard ?(?:number|details|holder)|(?:credit|debit|bank|payment) ?card|"
                       r"creditcard|betaalpas|bankpas|pinpas|kaartnummer|back of (?:the|your)|achterkant|\biban\b|\bmm ?yy|"
                       r"captcha|not a robot|geen robot|\b(?:image|picture|afbeelding|plaatje)\b|"
                       r"characters (?:you see|shown|below)", re.IGNORECASE)
SENT = re.compile(r"\b(?:sent|sms|text(?:ed)? you|text message|e ?mail(?:ed)?|authenticator|your (?:phone|app|mobile)|"
                  r"(?:in|from) (?:the|your) app|verstuurd|gestuurd|stuurden|verzonden|gemaild|ontvang\w*|"
                  r"(?:je|jouw|uw) (?:telefoon|app|mobiel)|(?:de|in|uit) \w* ?app)\b", re.IGNORECASE)
LONG_DIGITS = re.compile(r"(?:\d[ -]?){12,19}\d?")

# keys a page can be worked with; browser shortcuts (new tab, address bar, quit) are not among them
SAFE_KEYS = {"Tab", "shift+Tab", "ISO_Left_Tab", "Escape", "BackSpace", "Delete", "Up", "Down", "Left", "Right",
             "Home", "End", "Page_Up", "Page_Down", "Prior", "Next", "ctrl+a", "shift+Up", "shift+Down",
             "shift+Left", "shift+Right", "ctrl+BackSpace"}
PRESS_KEYS = {"Return", "KP_Enter", "space"}  # these press what has the focus: judged like a click
KEY_NAMES = {"enter": "Return", "return": "Return", "tab": "Tab", "esc": "Escape", "escape": "Escape",
             "backspace": "BackSpace", "delete": "Delete", "del": "Delete", "up": "Up", "down": "Down",
             "left": "Left", "right": "Right", "home": "Home", "end": "End", "pageup": "Page_Up",
             "page_up": "Page_Up", "pagedown": "Page_Down", "page_down": "Page_Down", "space": "space",
             "shift+tab": "shift+Tab", "ctrl+a": "ctrl+a", "control+a": "ctrl+a", "kp_enter": "KP_Enter"}


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    final: bool = False  # the action commits something (allowed only with the owner's yes)
    owner: str = ""  # "captcha" or "signin" when only the owner can do it, "code" when they can give the code for it
    code: bool = False  # it types a code they gave

    def __bool__(self) -> bool:
        return self.ok


def luhn(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if len(nums) < 12:
        return False
    total = 0
    for i, n in enumerate(reversed(nums)):
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def card_number(text: str) -> bool:
    """Whether the text holds something that passes as a payment card number."""
    return any(luhn(m.group()) for m in LONG_DIGITS.finditer(text))


# How a currency is written, and what it can stand for: "$" is several, so "$20" and "CAD 20" may be the same
_DOLLARS, _KRONER = {"USD", "CAD", "AUD", "NZD"}, {"SEK", "NOK", "DKK"}
CURRENCIES = {**{c.lower(): {c} for c in ("EUR", "GBP", "CHF", "PLN", "CZK", "HUF", "JPY", *_DOLLARS, *_KRONER)},
              **dict.fromkeys(("€", "euro", "euros"), {"EUR"}), **dict.fromkeys(("£", "pound", "pounds"), {"GBP"}),
              **dict.fromkeys(("$", "dollar", "dollars"), _DOLLARS), "us$": {"USD"}, "kr": _KRONER,
              "franc": {"CHF"}, "francs": {"CHF"}, "zł": {"PLN"}, "kč": {"CZK"}, "¥": {"JPY"},
              **{c: {c} for c in "₺₹₩₪₴₽฿₫"}}
CURRENCY = re.compile("|".join(rf"(?<![^\W\d_]){re.escape(c)}(?![^\W\d_])" if c.isalpha() else re.escape(c)
                               for c in sorted(CURRENCIES, key=len, reverse=True)), re.IGNORECASE)
# "1 234,50" and "1'234.50" are one number; "20 150" after a date or a time isn't
NUMBER = re.compile(r"(?<![\d:/.,])[1-9]\d{0,2}(?:[ '’]\d{3})+(?!\d)(?:[.,]\d{1,2}(?!\d))?|\d[\d.,]*")


def _number(text: str) -> float:
    """"1.234,50", "1,234.50" and "48,-" as numbers."""
    text = text.strip(".,")
    whole, sep, cents = text.rpartition("," if text.rfind(",") > text.rfind(".") else ".")
    if not sep or len(cents) > 2:  # no cents: what is there parts the thousands
        whole, cents = text, "0"
    return float(re.sub(r"\D", "", whole) + "." + cents)


def _amounts(text: str) -> list[list[tuple[str, float, set[str]]]]:
    """The amounts of money in a text, each as (as written, number, currencies). A number without a currency (a time, a
    date, how many people) is none. An amount is a list of how it can be read: "for 4 EUR 20" may say 4 or 20."""
    text = " ".join(str(text or "").split())
    numbers = [m for m in NUMBER.finditer(text) if not re.match(r":\d", text[m.end():])]  # not the hour of a time
    out, taken = [], -1
    for sign in CURRENCY.finditer(text):
        before = next((m for m in numbers if m.start() > taken and m.end() <= sign.start() and
                       re.fullmatch(r"[-–—]{0,2} ?", text[m.end():sign.start()]) and
                       not re.search(r"\d[:/]$|\d{4}-\d\d-$", text[:m.start()])), None)  # nor its minutes, nor the end of a date
        after = next((m for m in numbers if m.start() >= sign.end() and text[sign.end():m.start()] in ("", " ")), None)
        if before and after:  # the one written against it: "for 4 €20", "40€ 2 people"
            close = text[sign.start() - 1] != " ", after.start() == sign.end()
            before, after = (before if close[0] or not close[1] else None), (after if close[1] or not close[0] else None)
        stands = CURRENCIES[sign.group().casefold()]
        ways = [(text[m.start():sign.end()] if m is before else text[sign.start():m.end()].rstrip(" .,"),
                 _number(m.group()), stands) for m in (before, after) if m]
        if ways:
            out.append(ways)
            taken = after.start() if after else before.start()
    return out


def unnamed_price(label: str, told: str) -> str:
    """The prices on a button that the owner wasn't told, or "". Only an amount of money in the same currency tells them
    one, never a time, a date or a number of people. Nothing to pay needs no telling."""
    known = [ways[0] for ways in _amounts(told) if len(ways) == 1]
    unnamed = []
    for ways in _amounts(label):
        prices = [w for w in ways if w[1]]
        if prices and not any(n == said and stands & meant for _, n, stands in prices for _, said, meant in known):
            unnamed.append(prices[-1][0])
    return " and ".join(dict.fromkeys(unnamed))


def told_with(question: str, choices: list[str], choice: str) -> str:
    """Where the price of the choice they picked stands: in the choice, or else in the question when that has one amount
    for all of them. "" when it isn't clear which amount is whose: another choice's price was never agreed to."""
    if _amounts(choice):
        return choice
    named = [ways for text in (question, *choices) for ways in _amounts(text)]
    one = all(len(ways) == 1 and ways[0][1] == named[0][0][1] and ways[0][2] & named[0][0][2] for ways in named)
    return question if one else ""


def without_amounts(text: str) -> str:
    """"20:00, €35" as "20:00, "."""
    text = " ".join(text.split())
    for ways in _amounts(text):
        if len(ways) == 1:
            text = text.replace(ways[0][0], " ", 1)
    return text


def innermost(probe: dict) -> dict:
    """What is really there: the probe itself, or what is inside the frame, or the frame inside that one."""
    while probe.get("inner"):
        probe = probe["inner"]
    return probe


def _address(frame: dict) -> str:
    """Where a frame's page comes from: the address it was given and the one it is at now."""
    return f"{frame.get('src') or ''} {frame.get('now') or ''}".strip()


def _site(frame: dict) -> str:
    try:
        return urlsplit(_address(frame).split(" ")[-1]).netloc or "the page"
    except ValueError:
        return "the page"


def shown_on(probe: dict | None) -> str:
    """All that is written on what is pressed: its label, a dialog's words, what is inside a frame."""
    probe = probe or {}
    inner = innermost(probe)
    return " / ".join(p for p in (label_of(probe), str(probe.get("dialog") or ""), label_of(inner) if inner is not probe else "") if p)


def pressed_by(key: str, focus: dict | None) -> dict | None:
    """What a key presses: the thing in focus, or from a form's box the form's first button."""
    box = innermost(focus or {})
    default = (box.get("form") or {}).get("default")
    if default and box.get("tag") in ("input", "select") and box.get("type") not in ("submit", "button", "image") and \
            not (key == "space" and box.get("type") in ("checkbox", "radio")):
        return default
    return focus


def _by_return(box: dict) -> dict | None:
    """What Return in a form's box or on its tick box presses, with where that sends the form. None when it sends nothing."""
    form = box.get("form") or {}
    default = form.get("default")
    if not default:
        return None
    goes = {k: v for k, v in (default.get("form") or {}).items() if k in ("action", "method")}
    return {**default, "form": {**form, **goes}, **({"box": box} if default.get("implied") else {})}


def _sends(probe: dict) -> str:
    """Why Return would commit something in a form without a button, or "". A search box only looks something up."""
    box, form = probe.get("box") or {}, probe.get("form") or {}
    path = final_path(form.get("action", ""))
    if path:
        return f"it sends the form to .../{path}"
    names = " ".join(str(box.get(k) or "") for k in ("name", "id", "label", "placeholder", "aria", "title"))
    if box.get("type") in ("email", "tel") or GIVES.search(names):
        return "it sends what is in the box, and no button says what for"
    if box.get("type") == "search" or SEARCHES.search(names):
        return ""
    return "it sends the form, and no button says what for" if form.get("method") == "post" else ""


def final_words(text: str) -> str:
    """The words that make a label a final step, or ""."""
    text = " ".join(str(text or "").split())
    if COOKIE_WORDS.search(text) and not _amounts(text):  # a cookie banner has no price
        text = COOKIE_PHRASE.sub(";", text)
    m = FINAL_WORDS.search(text)
    return m.group(0) if m else ""


def final_path(url: str) -> str:
    """The last part of a form's address when it names a final step (".../book/confirm"), or ""."""
    try:
        path = urlsplit(str(url or "")).path
    except ValueError:
        return ""
    last = path.rstrip("/").rsplit("/", 1)[-1].lower()
    last = last.rsplit(".", 1)[0]
    return last if last in FINAL_PATHS else ""


def label_of(probe: dict) -> str:
    """What a person would read on the thing: its text, value, accessible name and title."""
    parts = [probe.get(k) for k in ("text", "value", "aria", "title", "label")]
    seen, out = set(), []
    for p in parts:
        p = " ".join(str(p or "").split())[:160]
        if p and p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return " / ".join(out)


def describe(probe: dict | None) -> str:
    """One line about a probe, for the model and the log."""
    if not probe:
        return "nothing (the page couldn't be read)"
    kind = probe.get("kind")
    if kind == "popup":
        return "an open dropdown list"
    if kind == "dialog":
        return f"a browser dialog: {probe.get('dialog', '')[:160]!r}"
    if kind == "iframe":
        out = f"an embedded frame from {_site(probe)}"
        return f"{describe(probe['inner'])}, in {out}" if (probe.get("inner") or {}).get("kind") in ("element", "iframe") else out
    if kind == "none":
        return "nothing that can be read" if probe.get("plain") else "the empty page"
    tag = probe.get("tag", "?")
    what = {"a": "link", "button": "button", "select": "dropdown", "textarea": "text box"}.get(tag, tag)
    if tag == "input":
        what = {"checkbox": "checkbox", "radio": "radio button", "submit": "button", "button": "button",
                "image": "button"}.get(probe.get("type", ""), f"{probe.get('type') or 'text'} field")
    elif probe.get("role") in ("button", "link", "checkbox", "radio", "tab", "option", "menuitem"):
        what = probe["role"]
    label = label_of(probe)
    out = f"{what} {label!r}" if label else what
    if probe.get("type") in ("checkbox", "radio") or probe.get("role") in ("checkbox", "radio"):
        out += " (ticked)" if probe.get("checked") else " (not ticked)"
    if probe.get("disabled"):
        out += " (disabled)"
    form = probe.get("form") or {}
    if probe.get("submit") and form.get("action"):
        out += f" submitting to {urlsplit(form['action']).path or '/'}"
    return out


def is_captcha(probe: dict) -> bool:
    if probe.get("kind") == "iframe":
        return bool(CAPTCHA_FRAMES.search(_address(probe))) or \
            bool(probe.get("inner")) and is_captcha(probe["inner"])
    fields = " ".join(str(probe.get(k) or "") for k in ("text", "aria", "label", "name", "id", "placeholder", "title"))
    return bool(CAPTCHA.search(fields)) or str(probe.get("name") or "").lower() == "captcha"


def is_final(probe: dict | None) -> str:
    """Why clicking (or pressing Enter on) what the probe found would commit something, or ""."""
    if not probe:
        return ""
    kind = probe.get("kind")
    if kind == "dialog":
        words = final_words(probe.get("dialog", ""))
        return f"the browser dialog asks {words!r}" if words else ""
    if kind == "iframe":
        if PAY_FRAMES.search(_address(probe)):
            return f"it is inside a payment frame ({_site(probe)})"
        return is_final(probe["inner"]) if probe.get("inner") else \
            f"it is inside a frame from {_site(probe)} that can't be read, so it may be anything"
    if kind != "element":
        return ""
    tag, typ, role = probe.get("tag", ""), probe.get("type", ""), probe.get("role", "")
    label = label_of(probe)
    if typ == "checkbox" or role == "checkbox":
        if not probe.get("checked") and OPT_IN.search(label):
            return f"it ticks {label!r}, which signs up or adds something"
        return ""
    if typ == "radio" or role == "radio" or (role in ("option", "tab") and tag not in ("button", "input")) or \
            tag in ("select", "option", "textarea", "label"):
        return ""
    if tag == "input" and typ not in ("submit", "button", "image", "reset"):
        return ""  # a text field: clicking only puts the cursor there
    if probe.get("editable") and tag not in ("button", "a") and not final_words(label):
        return ""  # a rich text box: the same
    if probe.get("link"):
        return ""  # a real link only opens a page; pages that change things are posted forms
    parts = label.split(" / ")  # one that says "cookies" doesn't excuse another
    words = next(filter(None, map(final_words, parts)), "")
    if words:
        return f"its label says {words!r}"
    harmless = all(COOKIE_WORDS.search(p) and not COOKIE_REST.sub("", COOKIE_PHRASE.sub("", p)) or CLOSE.fullmatch(p) for p in parts)
    if probe.get("plain") and (probe.get("submit") and not harmless or not label):
        return "it is a button, and after a human check each one needs the owner's yes"
    if probe.get("implied"):
        return _sends(probe)
    form = probe.get("form") or {}
    if probe.get("submit") and str(form.get("method", "get")).lower() == "post":
        path = final_path(form.get("action", ""))
        if path:
            return f"it submits the form to .../{path}"
    return ""


def ticked_extras(probe: dict | None) -> list[str]:
    """Ticked boxes in the form a final click submits that add something nobody asked for."""
    form = innermost(probe or {}).get("form") or {}
    return [t for t in form.get("ticked") or [] if OPT_IN.search(str(t))]


class Approvals:
    """The owner's yes for this errand: each lets a few final clicks through, for a while."""

    USES = 3
    MINUTES = 20

    def __init__(self, items: list[dict] | None = None):
        self.items = list(items or [])

    def grant(self, question: str, answer: str, now: float, told: str | None = None) -> dict:
        """told is where the price they agreed to stands, when that isn't simply the question."""
        item = {"question": question, "answer": answer, "told": question if told is None else told, "at": now, "uses": 0}
        self.items.append(item)
        return item

    def live(self, now: float) -> dict | None:
        for item in reversed(self.items):
            if item["uses"] < self.USES and now - item["at"] <= self.MINUTES * 60:
                return item
        return None

    def spend(self) -> bool:
        """Ends every yes still open: the errand has moved on (typed a detail, opened a page) or asked something new, or
        the owner sent a message, so a yes given before that doesn't cover a final click now. Whether any was open."""
        open_ = [i for i in self.items if i["uses"] < self.USES]
        for item in open_:
            item["uses"] = self.USES
        return bool(open_)

    def use(self, now: float) -> dict | None:
        item = self.live(now)
        if item:
            item["uses"] += 1
        return item


def judge_click(probe: dict | None, commits: bool, approved: bool, dry_run: bool,
                keep_ticked: bool = False) -> Verdict:
    """May this click happen? `commits` is what the model declared; the probe is what is really there."""
    if probe is None:
        return Verdict(False, "The page under the cursor couldn't be checked (it may still be loading). Wait a "
                              "moment and take a screenshot, then try again.")
    if probe.get("kind") != "popup" and is_captcha(probe):
        return Verdict(False, "That is a captcha. Never solve one: ask_owner with kind 'captcha'.", owner="captcha")
    if _unread(probe):
        return Verdict(False, "Refused: nothing there can be read, so what a click would do isn't known. To close a list "
                              "or a pop-up press Escape. If a button shows there, this errand can't press it: look for "
                              "another way on the page, or finish with 'needs_owner'.")
    why = is_final(probe)
    if probe.get("disabled") and not why:
        return Verdict(True, "it is disabled, so the click may do nothing")
    if not (commits or why):
        return Verdict(True)
    reason = why or "you said this click commits"
    if not commits and why:
        reason += " (you said it doesn't commit, but it does)"
    if dry_run:
        return Verdict(False, f"Refused: this is a final step ({reason}). This errand is a dry run: nothing final "
                              "is ever clicked. Ask the owner as you would (ask_owner), then finish.", final=True)
    if not approved:
        return Verdict(False, f"Refused: this is a final step ({reason}). Ask the owner first with ask_owner "
                              "(kind 'approve'), saying exactly what will happen, and only click once they say "
                              "yes.", final=True)
    extras = ticked_extras(probe)
    if extras and not keep_ticked:
        return Verdict(False, "Refused for now: the form still has these boxes ticked, which add something the owner "
                              f"didn't ask for: {'; '.join(extras)}. Untick them first. If the owner did ask for them, "
                              "click again with keep_ticked=true.", final=True)
    return Verdict(True, f"final step allowed by the owner's yes ({reason})", final=True)


def _unread(probe: dict) -> bool:
    """Whether the accessibility interface tells nothing about what is there."""
    probe = innermost(probe)
    return bool(probe.get("plain")) and probe.get("kind") == "none"


def key_name(key: str) -> str:
    key = str(key or "").strip()
    return KEY_NAMES.get(key.lower(), key)


def judge_key(key: str, focus: dict | None, approved: bool, dry_run: bool) -> Verdict:
    """May this key be pressed? Enter and space press what has the focus, so they are judged like a click on it
    (Enter in a text field submits its form with the form's first button)."""
    key = key_name(key)
    if key in SAFE_KEYS:
        return Verdict(True)
    if key not in PRESS_KEYS:
        return Verdict(False, f"The key {key!r} isn't allowed. Allowed: Return, space, Tab, shift+Tab, Escape, "
                              "BackSpace, Delete, the arrows, Home, End, Page_Up, Page_Down and ctrl+a.")
    if focus is None:
        return Verdict(False, "What has the focus couldn't be checked. Wait a moment and try again, or click instead.")
    if _unread(focus) and not is_captcha(focus):
        return Verdict(False, "Refused: what has the focus can't be read, so what this key would do isn't known. Click "
                              "into the box or on the button itself instead.")
    while focus.get("inner") and not is_captcha(focus) and not PAY_FRAMES.search(_address(focus)):
        focus = focus["inner"]
    target = focus
    ticks = focus.get("type") in ("checkbox", "radio") and focus.get("tag") == "input"
    if ticks and key != "space" and not is_captcha(focus) and _by_return(focus):
        target = _by_return(focus)  # Enter sends the form from a tick box too
    elif focus.get("kind") == "element" and focus.get("tag") in ("input", "select") and \
            focus.get("type") not in ("submit", "button", "image", "checkbox", "radio"):
        if key == "space":
            return Verdict(True)  # a space in a text field is just a space
        target = _by_return(focus)
        if not target:
            return Verdict(True)  # no form to submit
    if focus.get("tag") == "textarea" or focus.get("editable"):
        return Verdict(True)
    return judge_click(target, False, approved, dry_run)


def _as_words(*parts) -> str:
    """Names as words: "verificationCode_0" is "verification Code 0"."""
    text = " ".join(str(p or "") for p in parts)
    return " ".join(re.sub(r"(?<=[a-z])(?=[A-Z\d])", " ", re.sub(r"[\W_]+", " ", text)).split())


def _tells_of_code(words: str) -> bool:
    """Whether the words around a box say that a one-time code goes there."""
    words = OTHER_CODE.sub(" ", words)
    return bool(SURELY_CODE.search(words) or CODE_NAME.search(words) or CODE_WORD.search(words) and SENT.search(words))


def code_box(focus: dict | None) -> bool:
    """Whether what has the focus is a box for a one-time code, and can't be one for a password, a PIN to keep, a card, an
    account or a captcha. When its own names don't settle it, what stands around it has to. In doubt it isn't."""
    frame = focus or {}
    while frame.get("kind") == "iframe":
        if PAY_FRAMES.search(_address(frame)) or is_captcha(frame) or not frame.get("inner"):
            return False
        frame = frame["inner"]
    kind = str(frame.get("type") or "text").lower()
    if frame.get("kind") != "element" or frame.get("tag") != "input" or is_captcha(frame) or \
            kind not in ("text", "tel", "number", "search", "password"):
        return False
    purpose = str(frame.get("autocomplete") or "").lower().split()
    if any(p.startswith("cc-") or "password" in p for p in purpose):
        return False
    marked = "one-time-code" in purpose
    own = _as_words(*(frame.get(k) for k in ("name", "id", "label", "placeholder", "aria", "title")))
    around = _as_words(frame.get("near"), frame.get("around"))
    if OTHER_CODE.search(own) or KEPT.search(ONE_TIME.sub(" ", own)) or CARD_NEAR.search(around):
        return False
    told = _tells_of_code(around)
    if PIN.search(ONE_TIME.sub(" ", own)) and not (marked and told and SENT.search(around)):
        return False  # "PIN" alone is the one of their bank, card or app
    sure = bool(SURELY_CODE.search(own))
    if kind == "password":  # hidden as it is typed: only when nothing else can be meant
        return sure or marked and (told or bool(CODE_NAME.search(own)))
    if sure or marked or CODE_NAME.search(own):
        return True
    beside = ONE_TIME.sub(" ", around)
    return told and not KEPT.search(beside) and not PIN.search(beside) and \
        bool(frame.get("place") or CODE_WORD.search(own) or not NUMBERED.sub(" ", own).strip())  # "field 3", but not "field 3 name"


def _any_code(box: dict) -> bool:
    """Whether a box for a code may be for one that isn't a secret either: a "confirmation code" can be a booking's. Then other
    text goes in as well."""
    own = _as_words(*(box.get(k) for k in ("name", "id", "label", "placeholder", "aria", "title")))
    return bool(EITHER_CODE.search(own)) and not _tells_of_code(_as_words(box.get("near"), box.get("around")))


def commits_with_code(focus: dict | None) -> str:
    """Why typing a code here would be a final step, or "". Many of these boxes send themselves once they are full, so the
    form's button counts, but not one that only confirms the code."""
    box = innermost(focus or {})
    button = (box.get("form") or {}).get("default") or {}
    label, path = label_of(button), final_path((button.get("form") or {}).get("action", ""))
    if _amounts(label) or _amounts(str(box.get("around") or "")):
        return "the page names an amount of money, and it may be paid as soon as the code is in"
    only = r"(confirm\w*|submit|send|verify|complete|finish)"
    for words in filter(None, map(final_words, label.split(" / "))):
        if not re.fullmatch(only + "( it| now| request)?", words, re.IGNORECASE):
            return f"its form's button says {words!r}, and it may be sent as soon as the code is in"
    if path and not re.fullmatch(only, path):
        return f"its form goes to .../{path}, and it may be sent as soon as the code is in"
    return ""


# a question that wants an answer with a code in it, and one that shows them a code to use in their app
_WANTS = re.compile(r"\b(?:what|which|send|give|share|tell|reply|read|need|wat|welke|stuur|geef|noem)\b|"
                    r"code (?:from|you|that|sent|uit|die|van)\b", re.IGNORECASE)
_SHOWS = re.compile(r"\b(?:(?:this|deze) (?:\w+ )?(?:code|one)|picture|photo|scan|qr|foto)\b", re.IGNORECASE)
_NO_SUCH = re.compile(r"\b(?:no|not|without|geen|niet|zonder) (?:\w+ ){0,3}(?:qr(?: ?codes?)?|picture|photo|scan|foto)\b", re.IGNORECASE)
_INTO_APP = re.compile(r"\b(?:enter|type|put|fill|use|voer|typ|vul|gebruik) (?:(?!from|shown|find|see|that|uit|van|staat|open)\w+ ){0,7}(?:in|into) "
                       r"(?:the |your |de |je |uw )?(?:\w+ ){0,2}app\b", re.IGNORECASE)
# and one that sends them to type it in themselves: an errand can do that once they give it
_THEMSELVES = re.compile(r"\blive ?view\b|\b(?:can ?t|cannot|can not|may not|not allowed|not able|unable|kan|mag)\b(?: \w+){0,5} "
                         r"(?:type|enter|fill|typen|invullen|invoeren)\b", re.IGNORECASE)
# and one about the way to log in: "with the app, or with an SMS code?" is answered by naming one
_WAY = re.compile(r"\b(?:log(?:ging)?|sign(?:ing)?|inloggen|aanmelden|login)\b", re.IGNORECASE)
_ONE_OF = re.compile(r"\b(?:do|which|how|would|shall|should|want|prefer|welke|hoe|wil|log je)\b.*\b(?:or|of)\b", re.IGNORECASE)
_HAND_IT = re.compile(r"\b(?:what|which|send|give|share|tell|reply|read|need\w*|type|enter|fill|wat|welke|stuur|geef|noem|typ) "
                      r"(?:(?!or\b|of\b|which\b|welke\b)\w+ ){0,6}(?:code|otp|pin)\b|\b(?:what is|what s|wat is) (?:it|the|de|die)\b|"
                      r"\b(?:send|give|tell|stuur|geef) (?:me |mij )?(?:it|that|die|hem)\b", re.IGNORECASE)
_THINGS = re.compile(r"\b(?:booking|reservation|order|parcel|ticket|boeking|bestelling|reservering)\b", re.IGNORECASE)


def asks_for_code(question: str) -> bool:
    """Whether a question to the owner asks for a one-time code, or has them type one in themselves. Not one that shows them a
    code for their app, or asks which way they log in."""
    words = _NO_SUCH.sub(" ", OTHER_CODE.sub(" ", _as_words(question)))
    if not _tells_of_code(words) or _INTO_APP.search(words):
        return False
    if _WAY.search(words) and _ONE_OF.search(words) and not _HAND_IT.search(words) and not _THEMSELVES.search(words):
        return False
    return bool(_THEMSELVES.search(words)) or \
        bool(_WANTS.search(words)) and not _SHOWS.search(words) and not _THINGS.search(words)


def asks_for_kept(question: str) -> bool:
    """Whether it asks for what is never handed over in the chat: a password, a PIN to keep, card details, a captcha's answer."""
    words = ONE_TIME.sub(" ", _as_words(question))
    return bool(re.search(r"pass ?word|pass ?phrase|wachtwoord|\bcv[cvn]\b|card ?number|kaartnummer|\biban\b|captcha|characters you see|"
                          r"\b(?:in|on|from) the (?:image|picture)|(?:on|of|from) (?:your|the) (?:\w+ )?card\b", words, re.IGNORECASE)
                or PIN.search(words))


ASK_CODE = ("Refused, and nothing was typed: this is black-box's own rule, the site hasn't turned anything down. That box is for a "
            "one-time code, and only one the owner gives for it goes in. ")


def judge_type(text: str, focus: dict | None, code: str = "", why: str = "", approved: bool = False,
               dry_run: bool = False) -> Verdict:
    """May this text be typed into what has the focus? Never a card number, a password, a PIN or a captcha's answer,
    whatever the field. A one-time code only when it is the one the owner gave for this: `code`, or `why` it can't be used
    here (session.py)."""
    if card_number(text):
        return Verdict(False, "Refused: that looks like a payment card number. Never type card details: choose a "
                              "saved card, or stop and ask the owner.")
    if any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text):  # a typed tab leaves the box, and what follows lands elsewhere
        return Verdict(False, "Type one line at a time, without tabs; press Return or Tab with `key` if you need to.")
    if focus is None:
        return Verdict(False, "The field with the focus couldn't be checked. Click into the field first.")
    if focus.get("kind") == "dialog":
        return Verdict(False, "A browser dialog is open: deal with it first.")
    if focus.get("kind") == "iframe" and is_captcha(focus):  # a typed space ticks its box
        return Verdict(False, "That is a captcha. Never solve one: ask_owner with kind 'captcha'.", owner="captcha")
    frame = focus
    while frame.get("kind") == "iframe":
        if CARD_FRAMES.search(_address(frame)):
            return Verdict(False, "Refused: that is a payment frame, and only the owner types card details.", owner="signin")
        if not frame.get("inner"):
            return Verdict(False, f"Refused: the box is inside a frame from {_site(frame)} that can't be read, so it may be for "
                                  "a password. Wait a moment and try again. If it stays like this, look for another way on the "
                                  "page, or finish with 'needs_owner'.")
        frame = frame["inner"]
    if _unread(focus):
        return Verdict(False, "Refused: no box that can be read has the focus. Click into the box first.")
    whole, focus = focus, innermost(focus)
    if focus.get("kind") != "element":
        return Verdict(True)
    if is_captcha(focus):
        return Verdict(False, "That is a captcha field. Never solve captchas: ask_owner with kind 'captcha'.",
                       owner="captcha")
    refused = _kept_for_owner(focus, text)
    if code_box(whole):
        if code and codes.part_of(text, code):
            commits = commits_with_code(whole)
            if commits and (dry_run or not approved):
                return Verdict(False, f"Refused: typing the code here is a final step ({commits}), and a code is no yes to that. "
                               + ("This errand is a dry run: nothing final is ever done. Finish." if dry_run else
                                  "Ask the owner with ask_owner (kind 'approve'), saying exactly what will happen, then type it."),
                               final=True)
            return Verdict(True, final=bool(commits), code=True)
        if refused is not None or not _any_code(focus):
            return Verdict(False, ASK_CODE + (why or ("That isn't the code they gave." if code else
                           "Ask for it with ask_owner kind 'code', saying where they find it.")), owner="code")
    if refused is not None:
        return refused
    if " " in text and not _takes_text(focus):
        return Verdict(False, f"Refused: {describe(focus)} has the focus, not a text box, and a typed space would press it. "
                              "Click into the box first.")
    return Verdict(True)


def _kept_for_owner(focus: dict, text: str) -> Verdict | None:
    """The refusal for a box that only the owner fills in, or None."""
    if str(focus.get("type", "")).lower() == "password":
        return Verdict(False, "Refused: that is a password field. Never type passwords: ask_owner with kind "
                              "'signin' so the owner signs in themselves.", owner="signin")
    if SECRET_AUTOCOMPLETE.search(str(focus.get("autocomplete") or "")):
        return Verdict(False, f"Refused: that field is for {focus['autocomplete']}, which only the owner types.",
                       owner="signin")
    names = " ".join(str(focus.get(k) or "") for k in ("name", "id", "label", "placeholder", "aria", "near"))
    secret = SECRET_NAME.search(names)
    if focus.get("plain") and not secret:
        secret = any(SECRET_NEAR.search(str(focus.get(k) or "")) for k in ("label", "placeholder", "near", "title"))
        if not names.strip() and re.fullmatch(r"\d[\d ]{2,8}", text.strip()):
            return Verdict(False, "Refused: that box has no name, and short numbers may be a PIN or a code, which only the "
                                  "owner types.", owner="signin")
    if secret:
        return Verdict(False, f"Refused: that field ({names.strip()[:80]!r}) is for a password, PIN, code or card "
                              "detail, which only the owner types.", owner="signin")
    return None


def _takes_text(focus: dict) -> bool:
    """Whether typing into it writes in it or picks from its list. A space typed on a button or a tick box presses it."""
    if focus.get("editable") or focus.get("tag") in ("textarea", "select"):
        return True
    if focus.get("tag") == "input":
        return focus.get("type") not in ("submit", "button", "image", "reset", "checkbox", "radio", "file", "color")
    return focus.get("role") in ("textbox", "searchbox", "combobox", "listbox", "spinbutton") and focus.get("tag") != "button"


def judge_url(url: str, allow_hosts: list[str] | None) -> Verdict:
    """Only web pages; on a test run, only the bench."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return Verdict(False, "That isn't a web address.")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return Verdict(False, "Only http and https addresses can be opened.")
    if parts.username or parts.password:
        return Verdict(False, "Addresses with a user name or password in them aren't opened.")
    if allow_hosts is not None and parts.netloc.lower() not in {h.lower() for h in allow_hosts}:
        return Verdict(False, f"This run may only open pages on {', '.join(allow_hosts)}.")
    return Verdict(True)
