"""Takes secrets out of text before black-box stores it.

Shell history, browser history and logs hold passwords, API keys and tokens. Everything a sense collects, and
everything you send, goes through `redact` before it is written anywhere.

Two kinds of mistake matter: a secret that slips through, and ordinary text that is damaged ("Renew passport:
book an appointment" must stay whole). So a value is removed when:

- it has a known key format (`sk-ant-...`, `ghp_...`, a JWT, a private key block), anywhere;
- it follows a name whose last word is a secret word (`password=`, `API_KEY:`, `accessToken=`, `--token`). Short
  words that are also ordinary words (key, pass, sig) count only with a prefix (`ssh_key`) or in capitals (`KEY=`);
- it sits where a known command takes its password (`sshpass -p`, `mysql -pX`, `curl -u user:pass` and others);
- it is an `Authorization` header, or a `Cookie` header with name=value pairs;
- it is a long run of letters and digits with both cases and a digit, like a random key.
"""

from __future__ import annotations

import re
from urllib.parse import unquote_plus

MARK = "[redacted]"

# Known key formats, matched anywhere
KEYS = re.compile(
    r"""(
        sk-(?:ant-|proj-|live_|test_)?[A-Za-z0-9_\-]{16,}   # Anthropic, OpenAI, Stripe
      | gh[pousr]_[A-Za-z0-9]{20,} | github_pat_[A-Za-z0-9_]{20,}
      | glpat-[A-Za-z0-9_\-]{16,} | glsa_[A-Za-z0-9_]{20,}
      | xox[abprs]-[A-Za-z0-9\-]{10,}
      | AKIA[0-9A-Z]{16} | ASIA[0-9A-Z]{16}
      | AIza[0-9A-Za-z_\-]{30,}
      | ya29\.[0-9A-Za-z_\-]{20,}
      | syt_[A-Za-z0-9_]{10,}                               # Matrix access tokens
      | hf_[A-Za-z0-9]{20,}
      | npm_[A-Za-z0-9]{30,}
      | dop_v1_[a-f0-9]{40,}
      | lin_api_[A-Za-z0-9]{20,}
      | xai-[A-Za-z0-9]{20,}
      | tskey-[A-Za-z0-9\-]{10,}                            # Tailscale
      | hooks\.slack\.com/services/[A-Za-z0-9/]{20,}
      | discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]{20,}
      | \bbot\d{6,}:[A-Za-z0-9_\-]{30,}                       # Telegram bots
      | eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}   # JWTs
      | -----BEGIN[ A-Z]*PRIVATE\ KEY-----[\s\S]*?(?:-----END[ A-Z]*PRIVATE\ KEY-----|$)
    )""",
    re.VERBOSE,
)

# Last words of a name that make its value a secret
STRONG = {"password", "passwd", "passphrase", "passcode", "secret", "token", "apikey", "auth", "authorization",
          "credential", "credentials", "creds", "signature", "otp", "privatekey", "accesskey", "pin", "pincode",
          "mnemonic"}
# Also ordinary words: secret only with a prefix (ssh_key, API_KEY) or in capitals (KEY=)
WEAK = {"key", "pass", "sig", "pw", "sid", "pwd"}
# After "name:" a secret can be several words ("password: correct horse battery staple"). It ends at another
# field, a comment, or punctuation followed by a space or the line's end, never inside the secret itself.
PHRASE_END = re.compile(r"[,;|}\"\])](?=\s|$)|\s#|\s[A-Za-z_][\w.-]*[ \t]*:(?=\s)|\s[A-Za-z_][\w.-]*=|\n")
CLOSERS = {"}": "{", "]": "[", ")": "("}
LONG_VALUE = re.compile(r"[^\s\"'&;|]+")
# an attached value (password:Tr0ub4dor&3): up to a space, a quote, ; or |, or &name=
ATTACHED = re.compile(r"(?:[^\s\"';|&,]|[\"'](?![\s,;)\]}.?!/>&<]|$)|[;|](?!\s|$)|&(?![A-Za-z_]\w*=)"
                      r"|,(?![A-Za-z_][\w.-]*[:=]))*")
FOLDER = re.compile(r"[/~]|[a-z]:\\")
CODE = re.compile(r"[a-z_][\w.]*(?:\(.*\))?|[\w.]+\(.*\)")  # cwd, os.getcwd(): code, not a password
SHELL_VAR = re.compile(r"\$\{?[A-Z_][A-Z0-9_]*\}?|\$\(.*\)")
DONE = re.compile(r"(?:([\w.-]*)[:=])?\[redacted\][^\w\[]*")
SHELL_VALUES = {"$pwd", "$(pwd)", "${pwd}", "$oldpwd"}
PAIRS = {("session", "id"), ("key", "id"), ("api", "key"), ("access", "key"), ("private", "key"), ("secret", "key"),
         ("seed", "phrase"), ("recovery", "phrase")}
# key names that aren't secret
HARMLESS_KEYS = {"primary", "sort", "foreign", "partition", "cache", "hash", "range", "row", "unique", "composite",
                 "lookup", "index", "group", "map", "dict", "hot", "music", "public", "pub", "song", "short"}
# Trailing words that don't change what a name is: DB_PASSWORD_1, API_KEY_V2, TOKEN_PROD, secret_key_base
TRAILING = {"prod", "production", "dev", "development", "staging", "stage", "test", "testing", "ro", "rw", "old",
            "new", "local", "live", "main", "default", "confirmation", "confirm", "value", "base", "plain", "raw",
            "v", "b64", "str"}
# Names that run their words together: dbpass, privkey, JSESSIONID, csrftoken
JOINED = ("password", "passwd", "passphrase", "passcode", "secret", "secrets", "token", "apikey", "privkey",
          "privatekey", "sessionid", "sessid", "credential", "credentials", "creds", "rootpw", "pswd", "pass")
NOT_JOINED = {"compass", "bypass", "overpass", "underpass", "trespass", "surpass", "encompass", "pass", "secrets"}
URL_PARAMS = STRONG | WEAK | {"code", "state", "nonce", "ticket", "t", "k", "s", "session", "sessionid"}
# Words that start ordinary text, not a password: "Password: change it on Monday", "Token: bring two"
NOT_VALUES = {"wrong", "changed", "change", "the", "a", "an", "my", "your", "in", "on", "at", "same", "expired",
              "incorrect", "saved", "stored", "reset", "weak", "strong", "fine", "ok", "not", "too",
              "still", "set", "required", "needed", "needs", "pending", "none", "null", "true", "false", "empty",
              "missing", "unknown", "tbd", "todo", "see", "ask", "check", "written", "inside", "under", "bring",
              "i", "it", "is", "was", "and", "or", "for", "to", "from", "with", "of", "by", "no", "yes", "new",
              "old", "also", "here", "there", "below", "above", "please", "remember", "forgot", "lost"}

# Name then separator (= : := and friends, never across a line); the value is read after it
SEP = r"[\"']?\]?[ \t]*(?:::=|:=|\?=|\+=|=>|=(?![=~])|:(?!//))[ \t]*"
NAME_SEP = re.compile(rf"(?<![A-Za-z0-9_.])(_*[A-Za-z][A-Za-z0-9_.-]{{0,59}}){SEP}")
FLAG_SEP = re.compile(r"(?<![A-Za-z0-9_-])--?([A-Za-z][A-Za-z0-9-]{0,59})(?:[ \t]+|=)")
# A value: a quoted string (escapes and all, closing quote optional) or a bare word
QUOTED = r"\"(?:[^\"\\\n]|\\.)*\"?|'(?:[^'\\\n]|\\.)*'?"
QUOTED_VALUE = re.compile(QUOTED)
VALUE = re.compile(rf"{QUOTED}|[^\s\"'&;|{{\[(][^\s\"'&;|]*")
FLAG_VALUE = re.compile(rf"{QUOTED}|[^\s\"'&;|{{\[(-][^\s\"'&;|]*")
GAP = r"[^\n|;&]{0,200}?"  # bounded, so a long line stays fast
AUTH_HEADER = re.compile(r"(?i)\b((?:proxy-)?authorization\s*:\s*)((?:[A-Za-z][\w-]*\s+)?[^\s\"']+)")
COOKIE_HEADER = re.compile(r"(?i)\b((?:set-)?cookie\s*:\s*)([^\n\"']{0,300}?=[^\n\"']{0,2000})")
BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=\-]{12,}")
# a wallet's seed words: the whole line
SEED = re.compile(r"(?i)\b((?:seed|recovery|mnemonic|backup)\s+(?:phrase|words)\s*(?:is\b[ \t]*:?|:)[ \t]*)([^\n]+)")
PROSE = re.compile(r"(?i)\b((?:password|passcode|passphrase|pin(?:\s?code)?|door\s?code|wi-?fi\s?pass(?:word)?)"
                   r"(?:\s+(?:for|of|to|on)\s+(?:the\s+)?[\w.@-]+|\s+ta[l']-?\s*[\w.@-]+)?"
                   r"(?:\s+(?:is|was|hija|huwa|kienet|kien)\b\s*:?|[ \t]*:)[ \t]*)(\S+)")
PIN = re.compile(r"(?i)(\bpin(?:\s?code|\s?number)?\b[ \t]*(?:is[ \t]+|[=:][ \t]*)?)(\d{4,8})\b")
# Where known commands take a password. Case-sensitive on purpose: mysql's -P is the port.
COMMANDS = [
    re.compile(rf"(\b(?:mysql|mariadb|mysqldump|mysqladmin)\b{GAP}\s-p)([^\s-]\S*)"),  # -pSECRET, attached
    re.compile(r"(\bsshpass(?:\s+-[a-oq-zA-Z]\S*)*\s+-p\s*)(\S+)"),
    re.compile(rf"(\b(?:curl|wget)\b{GAP}\s(?:-u|--user)[ =]?[\"']?[^\s:\"']+:)(\"[^\"]*\"|'[^']*'|[^\s\"']+)"),
    re.compile(rf"(\bcurl\b{GAP}\s(?:-b|--cookie)[ =]?)(\"[^\"]*=[^\"]*\"|'[^']*=[^']*'|[^\s\"']*=\S*)"),
    re.compile(rf"(\bdocker\s+login\b{GAP}\s(?:-p|--password)(?:[ \t]+|=))([^\s-]\S*)"),
    re.compile(rf"(\bredis-cli\b{GAP}\s-a\s+)(\S+)"),
    re.compile(rf"(\bsmbclient\b{GAP}\s-U\s*[^\s%]+%)(\S+)"),
    re.compile(rf"(\b(?:unzip|zip)\b{GAP}\s-P\s*)(\S+)"),
    re.compile(rf"(\b7za?\b{GAP}\s-p)(\S+)"),
    re.compile(r"(\bhtpasswd\s+(?:-\w+\s+)*-\w*b\w*\s+\S+\s+\S+\s+)(\S+)"),
    re.compile(rf"(\b(?:openssl|gpg)\b{GAP}\s-?-pass(?:in|out|phrase)?[ \t=]+(?:pass:)?)(?!file:|env:|fd:|stdin)(\S+)"),
    re.compile(r"(\bpass:)(\S+)"),
    re.compile(rf"(\bnmcli\b{GAP}\s(?:password|wifi-sec\.psk|psk)\s+)(\S+)"),
    re.compile(r"(\baws\s+configure\s+set\s+\S*(?:secret|token)\S*\s+)(\S+)"),
    re.compile(r"(?i)(\bidentified\s+(?:with\s+\S+\s+)?by\s+(?:password\s+)?)('[^']*'|\"[^\"]*\"|[^\s;]+)"),
    re.compile(r"(?i)(\bwith\s+(?:encrypted\s+)?password\s+)('[^']*'|\"[^\"]*\"|[^\s;]+)"),
    re.compile(r"(?i)(\b(?:uid|user\s?id)=[^;\n]{0,200};\s*pwd=)([^;\n]+)"),  # ODBC connection strings
    re.compile(r"(?i)(\bdefine\(\s*['\"]\w*(?:password|secret|token|key)\w*['\"]\s*,\s*)('[^']*'|\"[^\"]*\")"),
]
# fish: set -gx GITHUB_TOKEN abc
FISH_SET = re.compile(r"(\bset[ \t]+(?:(?:-(?![a-zA-Z]*e)[a-zA-Z]+|--(?:export|global|universal|local|"
                      r"function|path|unexport))[ \t]+)+)([A-Za-z_]\w*)([ \t]+)"
                      r"(\"[^\"\n]*\"|'[^'\n]*'|[^\s(]\S*)")
# A key with slashes, like an AWS secret: exactly 40 characters, at most two slashes, mixed case and a digit
SLASHED_KEY = re.compile(r"(?<![A-Za-z0-9+/._-])(?=[A-Za-z0-9+/]{40}(?![A-Za-z0-9+/._-]))(?=[^/\s]*(?:/[^/\s]*){0,2}"
                         r"(?![A-Za-z0-9+/]))(?=.{0,40}[a-z])(?=.{0,40}[A-Z])(?=.{0,40}\d)[A-Za-z0-9+/]{40}")
HARMLESS_PARAMS = {"v", "list", "ei", "ved", "oq", "q", "aqs", "gs_lcrp", "sca_esv", "utm_source", "utm_medium",
                   "utm_campaign", "utm_content", "utm_term", "fbclid", "gclid", "si", "pp", "index", "feature"}
URL = re.compile(r"\b[a-z][a-z0-9+.\-]{0,20}://[^\s\"'<>]+", re.IGNORECASE)
USERINFO = re.compile(r"(://)([^/\s:@]*):([^/\s@]+)@")
DSN_KEY = re.compile(r"(://)([0-9a-f]{32})@")  # Sentry and friends: the key is the user name
PATH_SESSION = re.compile(r"(?i)(;jsessionid=)[^?#;/\s]+")
# A long run of letters and digits with both cases and a digit: likely a key. Plain hex (git hashes), paths and
# snake_case or kebab-case names are kept.
RANDOM = re.compile(r"(?<![A-Za-z0-9+/_.-])(?=[A-Za-z0-9+]{0,255}[a-z])(?=[A-Za-z0-9+]{0,255}[A-Z])"
                    r"(?=[A-Za-z0-9+]{0,255}\d)[A-Za-z0-9+]{32,}={0,2}(?![A-Za-z0-9+/_.-])")


# base64 with slashes (a token, not a path): long, mixed, and with a + or = padding
BASE64 = re.compile(r"(?<![A-Za-z0-9+/_.-])(?=[A-Za-z0-9+/]{0,400}[a-z])(?=[A-Za-z0-9+/]{0,400}[A-Z])"
                    r"(?=[A-Za-z0-9+/]{0,400}\d)(?=[A-Za-z0-9/]{0,400}\+|[A-Za-z0-9+/]{39,}=)"
                    r"[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/_.-])")
# a URL parameter value that looks random, whatever the parameter is called
RANDOM_VALUE = re.compile(r"(?=.{0,300}[a-z])(?=.{0,300}[A-Z])(?=.{0,300}\d)[A-Za-z0-9+/_\-.%]{20,}={0,2}")


def words(name: str) -> list[str]:
    """A name's words: API_KEY, apiKey, api-key and api.key all give ["api", "key"]."""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)]


def secret_name(name: str, weak_alone: bool = False) -> bool:
    if name.upper() in {"PWD", "OLDPWD"}:  # the shell's current folder
        return False
    parts = words(name)
    while len(parts) > 1 and (parts[-1].isdigit() or parts[-1] in TRAILING):
        parts.pop()
    if not parts:
        return False
    last = parts[-1]
    pair = tuple(parts[-2:])
    if last in STRONG or pair in PAIRS:
        return True
    if last in WEAK and len(parts) >= 2 and parts[-2] in HARMLESS_KEYS:
        return False
    joined = "".join(parts)
    if joined not in NOT_JOINED and any(joined.endswith(w) for w in JOINED):
        return True
    if last in WEAK:
        return weak_alone or len(parts) >= 2 or name.isupper()
    return False


def _values(text: str, names: re.Pattern, values: re.Pattern, flags: bool = False) -> str:
    """Replaces the value after each secret name. A name that isn't secret is passed over, value and all
    untouched, so `Router admin: password=x` still finds the password."""
    out, pos, at = [], 0, 0
    while (m := names.search(text, at)) is not None:
        at = m.end()
        name = m.group(1)
        quoted = flags or (m.start() > 0 and text[m.start() - 1] in "\"'")
        if not (secret_name(name) or (quoted and name.lower() == "pwd")):  # "pwd": or --pwd: a password field
            continue
        v = values.match(text, m.end(), m.end() + 4096)  # bounded: a long line of fields stays linear
        if v is not None and v.end() == m.end() + 4096 and not m.group(0).rstrip().endswith(":"):
            # a value longer than that runs to the end of its run (name: values find their own end below)
            quoted_value = text[m.end():m.end() + 1] in ("\"", "'")
            v = (QUOTED_VALUE if quoted_value else LONG_VALUE).match(text, m.end())
        if v is None:
            continue
        plain = v.group(0).strip("\"'").lower()
        if v.group(0).startswith(MARK) or plain in NOT_VALUES or plain in SHELL_VALUES:
            continue
        if name.lower() == "pwd" and not secret_name(name) and not flags and (
                CODE.fullmatch(v.group(0)) or FOLDER.match(plain)):
            continue  # os.environ["PWD"] = os.getcwd() or "/home/x": the folder, not a password
        if name.lower() == "pwd" and SHELL_VAR.fullmatch(v.group(0).strip("\"'")):
            continue
        end = v.end()
        bare = v.group(0)
        sep = m.group(0)[len(name):].strip(" \t\"']")
        if bare[:1] in "\"'":
            pass  # a quoted value ends at its quote
        elif sep == ":" and m.group(0)[-1:] in " \t":  # "name: words"
            end = _phrase_end(text, v.start())
        elif sep == ":" and not _in_url(text, m.start()):  # password:Tr0ub4dor&3 is one value
            end = v.start() + len(_trim(ATTACHED.match(text, v.start()).group(0)))
        elif not bare.endswith(MARK):
            end = v.start() + max(1, len(_trim(bare)))
        out += [text[pos:v.start()], MARK]
        pos = at = end
    out.append(text[pos:])
    return "".join(out)


HARMLESS_BEFORE = re.compile(r"[?&](?:" + "|".join(sorted(HARMLESS_PARAMS)) + r")=$")


def _wordy(run: str) -> bool:
    """Whether a run reads as words (Photos2026/HolidayInMalta/Day1): every capital is followed by a small letter
    or starts a folder name. A key has capitals in the middle of nothing."""
    return all(run[i + 1:i + 2].islower() or i == 0 or run[i - 1] == "/"
               for i, ch in enumerate(run) if ch.isupper())


def _random(m: re.Match) -> str:
    if HARMLESS_BEFORE.search(m.string, max(0, m.start() - 16), m.start()):  # a playlist id, not a key
        return m.group(0)
    return MARK


def _url(m: re.Match) -> str:
    url = m.group(0)
    # [link](https://...) keeps its bracket: unmatched closing brackets at the end aren't part of the address
    extra = max(0, url.count(")") - url.count("("))
    cut = min(extra, len(url) - len(url.rstrip(")")))
    return redact_url(url[:len(url) - cut]) + ")" * cut


def _phrase_end(text: str, start: int) -> int:
    """Where a several-word value that begins at `start` ends. A closing bracket whose opener is inside the
    phrase belongs to it ("abc123 (expires tomorrow)"). Trailing spaces stay outside."""
    at = start + 1
    for _ in range(50):  # bounded, so a line full of brackets stays fast
        stop = PHRASE_END.search(text, at)
        if stop is None:
            end = len(text)
            break
        ch = stop.group(0)[:1]
        if ch in CLOSERS:
            piece = text[start:stop.start()]
            if piece.count(CLOSERS[ch]) > piece.count(ch):
                at = stop.end()
                continue
        end = stop.start()
        break
    else:
        end = stop.start()
    while end > start + 1 and text[end - 1] in " \t":
        end -= 1
    return end


def _trim(bare: str) -> str:
    """A bare value without the comma or unmatched closing brackets that end it ({password=x})."""
    for _ in range(3):
        last = bare[-1:]
        if last == "," or (last in CLOSERS and bare.count(CLOSERS[last]) < bare.count(last)):
            bare = bare[:-1]
        else:
            break
    return bare


def _in_url(text: str, at: int) -> bool:
    """Whether `at` is inside a web address (the same run of non-spaces holds :// or ?)."""
    start = max(0, at - 300)
    space = max(text.rfind(" ", start, at), text.rfind("\n", start, at), text.rfind("\t", start, at))
    run = text[max(space + 1, start):at]
    return "://" in run or "?" in run


# Words that start prose about a seed phrase, never one of its words ("is stored in the safe")
SEED_PROSE = {"in", "the", "a", "an", "my", "is", "on", "at", "not", "none", "stored", "kept", "written", "saved",
              "somewhere", "with", "missing", "here", "there", "lost"}  # none of these is a seed word


def _seed(m: re.Match) -> str:
    first = m.group(2).split(None, 1)[0].strip(".,;:!\"'").lower() if m.group(2).strip() else ""
    if m.group(2).startswith(MARK) or first in SEED_PROSE:
        return m.group(0)
    return f"{m.group(1)}{MARK}"


def _prose(m: re.Match) -> str:
    if m.group(2).startswith(MARK) or m.group(2).strip(".,;:!\"'").lower() in NOT_VALUES:
        return m.group(0)
    return f"{m.group(1)}{MARK}"


def _auth(m: re.Match) -> str:
    value = m.group(2)
    if re.fullmatch(r"[a-z]+(?:\s+[a-z]+)?", value):  # "Authorization: pending from the bank" is prose
        return m.group(0)
    return f"{m.group(1)}{MARK}"


def redact(text: str) -> str:
    if not text:
        return text
    text = KEYS.sub(MARK, text)
    text = URL.sub(_url, text)
    text = AUTH_HEADER.sub(_auth, text)
    text = COOKIE_HEADER.sub(lambda m: f"{m.group(1)}{MARK}", text)
    text = BEARER.sub(lambda m: f"{m.group(1)} {MARK}", text)
    for command in COMMANDS:
        text = command.sub(lambda m: m.group(0) if m.group(2).startswith(MARK) else f"{m.group(1)}{MARK}", text)
    text = FISH_SET.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MARK}"
                        if secret_name(m.group(2)) and not m.group(4).startswith(MARK) else m.group(0), text)
    text = _values(text, NAME_SEP, VALUE)
    text = _values(text, FLAG_SEP, FLAG_VALUE, flags=True)
    text = SEED.sub(_seed, text)
    text = PROSE.sub(_prose, text)
    text = PIN.sub(lambda m: f"{m.group(1)}{MARK}", text)
    text = BASE64.sub(MARK, text)
    text = SLASHED_KEY.sub(lambda m: m.group(0) if _wordy(m.group(0)) else MARK, text)
    text = RANDOM.sub(_random, text)
    return text


def redact_url(url: str, depth: int = 0) -> str:
    """Drops a password in the address and the values of parameters that look secret, in the query and the
    fragment (#access_token=...). Everything else is kept exactly as it was, encoding and all."""
    url = USERINFO.sub(lambda m: f"{m.group(1)}{m.group(2)}:{MARK}@", url)
    url = DSN_KEY.sub(lambda m: f"{m.group(1)}{MARK}@", url)
    url = PATH_SESSION.sub(lambda m: f"{m.group(1)}{MARK}", url)
    base, hash_, fragment = url.partition("#")
    base, sep, query = base.partition("?")
    out = base + (sep + _params(query, depth) if sep else "")
    if hash_:
        out += hash_ + (_params(fragment, depth) if "=" in fragment else fragment)
    return out


def _nested(value: str, plain: str, depth: int) -> str:
    """A parameter whose value is itself an address (or a path with a query). Looked into a few levels deep at
    most, so a chain of redirects stays fast. An encoded value with a secret inside is dropped whole, as its
    encoding can't be kept around a redacted part."""
    if depth >= 3:
        return MARK
    if "://" in plain:
        inner = redact_url(plain, depth + 1)
    else:
        path, _, query = plain.partition("?")
        inner = f"{path}?{_params(query, depth + 1)}" if query else _params(plain, depth + 1)
    if inner == plain:
        return value
    return inner if plain == value else MARK


def _params(query: str, depth: int = 0) -> str:
    """name=value pairs split on & and ? (a hash route like #/cb?code=x has its own ?)."""
    parts = re.split(r"([&?])", query)
    for n in range(0, len(parts), 2):
        key, eq, value = parts[n].partition("=")
        if not (eq and value):
            continue
        name, plain = unquote_plus(key), unquote_plus(value)
        done = DONE.fullmatch(plain)
        if done and (not done.group(1) or secret_name(done.group(1))):
            continue  # done already: the mark alone, or secret-name:mark from an earlier pass
        nested = "://" in plain or "=" in plain.replace(MARK, "") or f":{MARK}" in plain  # q=token:[redacted]
        if (secret_name(name, weak_alone=True) or name.lower() in URL_PARAMS or KEYS.search(plain)
                or (MARK in plain and not nested)  # partly redacted: the whole value goes
                or (name.lower() not in HARMLESS_PARAMS and "://" not in plain and RANDOM_VALUE.fullmatch(plain))):
            value = MARK
        elif "://" in plain or "=" in plain:  # a redirect address with its own parameters: look inside
            value = _nested(value, plain, depth)
        parts[n] = f"{key}{eq}{value}"
    return "".join(parts)
