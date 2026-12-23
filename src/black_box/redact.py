"""Takes secrets out of text before black-box stores it.

Shell history, browser history and logs hold passwords, API keys and tokens. Everything a sense collects, and
everything you send, goes through `redact` before it is written anywhere.

Two kinds of mistake matter: a secret that slips through, and ordinary text that is damaged ("Renew passport:
book an appointment" must stay whole). So a value is removed when:

- it has a known key format (`sk-ant-...`, `ghp_...`, a JWT, a private key block), anywhere;
- it follows a name whose last word is a secret word (`password=`, `API_KEY:`, `accessToken=`, `--token`). Short
  words that are also ordinary words (key, pass, sig) count only with a prefix (`ssh_key`) or in capitals (`KEY=`);
- it follows "password" in a sentence ("my password's hunter2") or stands on the line under it, and looks like one: it has
  a digit or a sign in it, and is no date, amount or file. A PIN or a door code is four to eight digits;
- it is in a table's column of passwords, or in the cell after such a name;
- it sits where a known command takes its password (`sshpass -p`, `mysql -pX`, `curl -u user:pass` and others);
- it is an `Authorization` header, or a `Cookie` header with name=value pairs;
- it is a long run of letters and digits with both cases and a digit, like a random key.

Notes and emails have markup, so a name counts with it too: `**Password:** x`, `<b>PIN</b>: 1`, `| API key | x |`. The
markup around the name stays, and the mark takes the place of the value.
"""

from __future__ import annotations

import re
from urllib.parse import unquote_plus

MARK = "[redacted]"

# Known key formats, matched anywhere
KEYS = re.compile(
    r"""(
        sk-(?:ant-|proj-|live_|test_)?[A-Za-z0-9_\-]{16,}   # Anthropic, OpenAI
      | (?:(?<![A-Za-z])[sr]k_(?:live|test)_                # Stripe. After a letter (task_test_...) only with a digit
          | [sr]k_(?:live|test)_(?=[A-Za-z]{0,99}\d))[A-Za-z0-9]{16,}
      | gh[pousr]_[A-Za-z0-9]{20,} | github_pat_[A-Za-z0-9_]{20,}
      | glpat-[A-Za-z0-9_\-]{16,} | glsa_[A-Za-z0-9_]{20,}
      | xox[abprs]-[A-Za-z0-9\-]{10,}
      | AKIA[0-9A-Z]{16} | ASIA[0-9A-Z]{16}
      | AIza[0-9A-Za-z_\-]{30,}
      | (?<![A-Za-z0-9_.])SG\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{30,}   # SendGrid
      | (?<![A-Za-z0-9])pypi-(?:AgE[A-Za-z0-9_\-]{16,}|(?=[A-Za-z_\-]{0,99}\d)[A-Za-z0-9_\-]{60,})
      | AGE-SECRET-KEY-(?:PQ-)?1[0-9A-Za-z]{20,}
      | (?<![A-Za-z])whsec_[A-Za-z0-9+/]{16,}={0,2}         # Stripe's webhooks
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
      | -----BEGIN[ A-Z]*PRIVATE\ KEY(?:\ BLOCK)?-----[\s\S]*?(?:-----END[ A-Z]*PRIVATE\ KEY(?:\ BLOCK)?-----|$)
    )""",
    re.VERBOSE,
)

# Last words of a name that make its value a secret
STRONG = {"password", "passwd", "passphrase", "passcode", "secret", "token", "apikey", "auth", "authorization",
          "passwords", "passwort", "kennwort", "wachtwoord", "credential", "credentials", "creds", "signature", "otp", "privatekey", "accesskey", "pin", "pincode",
          "mnemonic"}
# Also ordinary words: secret only with a prefix (ssh_key, API_KEY) or in capitals (KEY=)
WEAK = {"key", "pass", "sig", "pw", "sid", "pwd"}
# After "name:" a secret can be several words ("password: correct horse battery staple"). It ends at another
# field, a comment, or punctuation followed by a space or the line's end, never inside the secret itself.
PHRASE_END = re.compile(r"[,;|}\"\])](?=\s|$)|\s#|\s[A-Za-z_][\w.-]*[ \t]*:(?=\s)|\s[A-Za-z_][\w.-]*=|\n"
                        r"|\s(\*{1,3}|_{1,3}|`)[A-Za-z][\w. -]{0,40}(?:\1[ \t]*:|:\1)(?=\s)")  # x **PIN:** 1
CLOSERS = {"}": "{", "]": "[", ")": "("}
LONG_WORD = re.compile(r"\S+")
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
              "old", "also", "here", "there", "below", "above", "please", "remember", "forgot", "lost", "now"}
# Of those, the ones that a password of several words can start with too ("old horse battery staple"). Then it is ordinary text
# only when it goes on like a sentence
EITHER = {"the", "a", "an", "my", "your", "same", "weak", "strong", "fine", "still", "set", "true", "false", "empty", "inside", "under",
          "no", "yes", "not", "new", "old", "here", "there", "below", "above", "lost", "ok"}
SENTENCE = NOT_VALUES | {"are", "as", "be", "been", "but", "can", "has", "have", "if", "one", "should", "so", "than", "that", "this",
                         "until", "were", "when", "where", "which", "who", "will", "today", "tomorrow", "yesterday"}

# Markup that can stand around a name or a value: Markdown's * _ ` ~ and simple HTML tags
TAG = (r"(?i:</?(?:a|b|i|u|s|em|strong|code|kbd|tt|pre|mark|small|big|span|font|p|div|li|dt|dd|td|th|tr|h[1-6])"
       r"\b[^<>\n]{0,200}>)")
MARKUP = rf"(?:[*_`~]|{TAG}){{0,8}}"  # right after a name
AFTER = rf"(?:[ \t]*(?:[*_`~]{{1,6}}(?=[\s<])|{TAG})){{0,4}}"  # right after a separator, where it closes the name's
A_TAG = re.compile(TAG)
TAG_END = re.compile(r"(?i)</[a-z][a-z0-9]{0,9}>|<br\b")  # a value ends where its tag closes
RUN = re.compile(r"[*_`~]+")
# what follows a name that stands on its own: (`KEY=`), and so on
NOTHING = re.compile(r"[,;.!?)\]}]+(?=\s|$)")
NOT_MARKUP = re.compile(r"(?<=[^\W_])_+(?=[^\W_])|(?<!\S)[*_`~]+(?=\s)")  # snake_case, and a list's bullet
# Name then separator (= : := and friends, never across a line); the value is read after it
SEP = r"[\"']?\]?[ \t]*(::=|:=|\?=|\+=|=>|=(?![=~])|:(?!//))[ \t]*"
NAME_SEP = re.compile(rf"(?<![A-Za-z0-9_.])(_*[A-Za-z][A-Za-z0-9_.-]{{0,59}})({MARKUP}){SEP}")
FLAG_SEP = re.compile(r"(?<![A-Za-z0-9_-])--?([A-Za-z][A-Za-z0-9-]{0,59})(?:[ \t]+|=)")
SPACED = re.compile(r"(?i)(?<![A-Za-z0-9])(?:api|access|private|secret)[ \t]{1,3}$")  # "API key:", in two words
# A value: a quoted string (escapes and all, closing quote optional) or a bare word
QUOTED = r"\"(?:[^\"\\\n]|\\.)*\"?|'(?:[^'\\\n]|\\.)*'?"
QUOTED_VALUE = re.compile(QUOTED)
VALUE = re.compile(rf"{QUOTED}|[^\s\"'&;|{{\[(][^\s\"'&;|]*")
# "secret: &abc12": a sign that could also open code or an aside, so only with a digit and without quotes
SIGN_VALUE = re.compile(r"(?!\[redacted\]|\[[\d,. -]*(?:\]|\s|$))[&({\[](?=[^\s\"']*\d)[^\s\"']{3,}(?!\S)")
FLAG_VALUE = re.compile(rf"{QUOTED}|[^\s\"'&;|{{\[(-][^\s\"'&;|]*")
GAP = r"[^\n|;&]{0,200}?"  # bounded, so a long line stays fast
AUTH_HEADER = re.compile(rf"(?i)\b((?:proxy-)?authorization{MARKUP}\s*:{AFTER}\s*)"
                         r"(?![*_`~]+(?:\s|$))([*_`~]{0,6}(?:[A-Za-z][\w-]*\s+)?(?:[^\s\"'<]|<(?!/))+)")
COOKIE_HEADER = re.compile(rf"(?i)\b((?:set-)?cookie{MARKUP}\s*:{AFTER}\s*)"
                           r"([^\n\"']{0,300}?=[^\n\"']{0,2000})")
BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=\-]{12,}")
# where a label begins: a word, or the underscores of _PIN:_
START = r"(?:\b|(?<=(?<!\w)_)|(?<=(?<!\w)__))"
# a wallet's seed words: the whole line
SEED = re.compile(rf"(?i){START}((?:seed|recovery|mnemonic|backup)\s+(?:phrase|words){MARKUP}"
                  rf"\s*(?:is\b[ \t]*:?|:){AFTER}[ \t]*)([^\n]+)")
PASSWORDS = r"(?:password|passwort|kennwort|wachtwoord|passcode|passphrase|wi-?fi\s?(?:pass(?:word)?|pw))"
CODES = r"(?:door|alarm|gate|garage|entry|lock(?:er)?)\s?code"  # "code" alone is an ordinary word
LABEL = rf"(?:{PASSWORDS}|pin(?:\s?code)?|{CODES})"
# "for my card", between a label and its "is"
BETWEEN = r"(?:[ \t]+(?:for|of|to|on|at|in)(?:[ \t]+(?!(?:is|was|and|but|or)\b)[\w@.'’&*`~-]{1,40}){1,7}?)"
PROSE = re.compile(rf"(?i){START}{LABEL}{MARKUP}"
                   r"(?:\s+(?:for|of|to|on)\s+(?:the\s+)?[\w.@-]+|\s+ta[l']-?\s*[\w.@-]+)?"
                   rf"{MARKUP}(?:\s+(?:is|was|ist|hija|huwa|kienet|kien)(?:\b|(?=_+\W)){MARKUP}\s*(:?)|[ \t]*(:))[ \t]*")
PIN = re.compile(rf"(?i)({START}(?:pin(?:\s?code|\s?number)?|otp(?:\s?code)?|passcode|{CODES}|(?:safe|access|building)\s?code)"
                 rf"(?:\b|(?=_+\W)){MARKUP}(?:{BETWEEN}[ \t]+is[ \t]+|['’]s[ \t]+|[ \t]{{0,20}}(?:is[ \t]+|[=:][ \t]{{0,20}})?){MARKUP}"
                 r"[ \t]{0,20})(\d{4,8})(?:\b|(?=_+(?!\w)))")
# A password in a sentence: "password hunter2", "my password's hunter2", "the password of the wifi at home is hunter2"
SPOKEN = re.compile(rf"(?i){START}{PASSWORDS}(?:\b|(?=_+\W)){MARKUP}(?:{BETWEEN}?{MARKUP}(?:['’]s|[ \t]+(?:is|was|ist|hija|huwa)\b|[ \t]+(to)\b"
                    rf"|[ \t]*(:)){MARKUP}(?:[ \t]+(?:now|still|just|(?:changed|set|reset)[ \t]+to)\b)?)?(?=[ \t])")
CHANGED = re.compile(r"(?i)\b(?:chang(?:e|ed|ing)|(?:re)?set|updated?)\b[^\n]{0,40}$")  # "I changed the password to"
# A label alone on its line, with the password on the next
ABOVE = re.compile(rf"(?im)^([ \t>#*_`~-]{{0,12}}(?:[\w'’.-]{{1,30}}[ \t]{{1,20}}){{0,4}}(?:{LABEL}|otp|api[ _]key){MARKUP}[ \t]{{0,20}}:?"
                   rf"{MARKUP}[ \t]{{0,20}}\n(?:[ \t]{{0,20}}\n)?[ \t>]{{0,12}}(?:[-*•][ \t]{{1,20}})?)(\S{{1,200}})(?=[ \t]{{0,20}}$)")
# "password: pw:[redacted]": the second label has had its turn
HAD_ITS_TURN = re.compile(rf"[^\s=:]*[A-Za-z]{MARKUP}[:=]{MARKUP}[\"']?{re.escape(MARK)}|https?://\S*={re.escape(MARK)}")
# Labels that several secrets can follow. In the first group those that say so themselves ("passwords", "door codes")
LISTED = re.compile(rf"(?i){START}(?:((?P<passwords>{PASSWORDS}s)|(?P<pins>pins|pin\s?codes|otps)"
                    rf"|(?P<codes>{CODES}s|(?:access|safe|building)\s?codes)"
                    r"|(?P<spare>(?:backup|recovery|security|2fa)\s?codes)|(?P<keys>(?:api|access|secret)[ _]?keys)"
                    rf"|(?P<bare>codes))|(?P<password>{PASSWORDS})|(?P<pin>pin(?:\s?code)?|otp)|(?P<code>{CODES})"
                    r"|(?P<key>api[ _]?key|token))(?:\b|(?=_+\W))")
LIST_IS = r"[ \t]+(?:are|were|is)\b"
LIST_BEGINS = re.compile(rf"[\"']?{MARKUP}(?:{BETWEEN}(?={MARKUP}(?:{LIST_IS}|[ \t]{{0,20}}[:=])))?{MARKUP}"
                         rf"(?:{LIST_IS})?[ \t]{{0,20}}(:|=)?{MARKUP}[ \t]{{0,20}}[\[({{]?")
LIST_BELOW = re.compile(rf"{MARKUP}[ \t]{{0,20}}(:)?{MARKUP}[ \t]{{0,20}}\r?\n(?:[ \t]{{0,20}}\r?\n)?")
LIST_LINE = re.compile(r"[ \t>]{0,20}([-*•+][ \t]+|\d{1,3}[.)][ \t]+)?([^\n]*)"
                       r"(?:\n(?:[ \t]{0,20}\r?\n(?=[ \t>]{0,20}(?:[-*•+]|\d{1,3}[.)])[ \t]))?|$)")
BETWEEN_TWO = r"(?:[ \t]*[,;][ \t]+|[ \t]+[/&+][ \t]+|[ \t]*[,;/&+](?=[\"'\d])|(?:(?<=[ \t])|[ \t]+)(?:and|or)[ \t]+)+"
NEXT_ITEM = re.compile(rf"(?i)[\"'`*]{{0,3}}{BETWEEN_TWO}")
LIST_FIELD = re.compile(r"[\"'({]*[^\W\d_]{1,30}[\"']?[:=](?=[^\s:=/])")  # "bank:" before a value, "id": in JSON
AFTER_ITEM = {"are", "were", "is", "was", "for", "both", "work", "works", "worked", "at", "on", "in", "with"}
ITEM_ENDS = re.compile(rf"(?i)(?=[\s,;/&+.!?\])}}]|$)(?:{BETWEEN_TWO}|[.!?](?=\s|$)|[\])}}\n]|$)")
# What has a digit or a sign in it and is no password: dates and times, amounts, "24hrs", files, addresses, WPA2
ORDINARY = re.compile(r"""(?ix) \d{1,4}(?:[-/.,:]\d{1,4}){1,3}(?:[ap]m)? | [€£$]?\d{1,3}(?:[.,]\d+)*[€%+]? | [€£$]\d[\d.,]* | \#\d+
    | \d{1,4}(?:st|nd|rd|th|x|h|hrs?|hours?|m|mins?|minutes?|s|secs?|ms|k|km|kg|g|mb|gb|tb|am|pm|days?|weeks?|months?|years?|px|eur|usd|gbp)
    | v\d[\w.]* | 1password\S* | [\w.+-]+@[\w-]+(?:\.[\w-]+)+ | \S*/\S* | \w+=\S* | \$\{?(?-i:[A-Z0-9_]+)\}? | %\w+ | \w+\([^()]*\)? | \w+\[[\w.]*\]
    | [\w-]+(?:\.[\w-]+)*\.(?:txt|md|py|js|html?|json|ya?ml|csv|pdf|png|jpe?g|log|sh|conf|cfg|toml|xml|docx?|xlsx?|gpg|kdbx|zip|db|sql
        |com|org|net|eu)
    | (?:sha|md|aes|wpa|oauth|base|pbkdf|argon|utf|iso|rfc|cve|tls|win|windows|iphone|ios)-?\d[\w-]*""")
ODD = re.compile(r"\d|\w[!#$%@^*+\\{}\[\]<>~]+\w")
COUNT = re.compile(r"[€£$]?\d{1,3}(?:[.,]\d+)?(?![\w.,-]*\w)")  # "passwords: 3 weak", "pw: 250"
ENDS_IN_LABEL = re.compile(rf"(?i)(?:^|\s){LABEL}$")
# Markdown table rows: | Wifi password | x |
ROW = re.compile(r"^[ \t>]*\|[^\n]*", re.MULTILINE)
CELL = re.compile(r"\|((?:`[^`\n]*`|\\.|[^|\n\\])*)")
RULE = re.compile(r"\n[ \t>]*\|?[ \t]*:?-[-:| \t]*(?=\n|$)")  # the |---|---| under a table's headings
HTML_TABLE = re.compile(r"(?i)<(tr|td|th)\b[^<>]{0,200}>|</table\b")
CELL_END = re.compile(r"(?i)</?(?:t[dhr]|table)\b")
# What a column or a cell's neighbour holds, by its name. A pin is often one of a chip, and a token or a key often a word
KINDS = [("password", re.compile(rf"(?i)(?:^|\s)(?:{PASSWORDS}s?|pwd?)$")), ("pin", re.compile(r"(?i)(?:^|\s)(?:pin(?:\s?code)?s?|otp)$")),
         ("code", re.compile(rf"(?i)(?:^|\s){CODES}s?$"))]
KEY_LIKE = re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])(?![A-Z0-9]+(?:_[A-Z0-9]+)+$)\S{8,}")  # not API_KEY_2, the name of one
# what a cell under "Password" can say about one, or where it is
ABOUT_ONE = NOT_VALUES | {"optional", "supported", "n/a", "never", "always", "default", "shared", "unique", "good", "medium", "both",
                          "only", "kept", "minimum", "min", "max", "long", "short", "characters", "chars", "letters", "digits", "words",
                          "bitwarden", "keepass", "keepassxc", "lastpass", "dashlane", "firefox", "chrome", "safari", "keychain", "icloud",
                          "google", "apple", "vault"}
SIGNS = re.compile(r"\d|[^\w\s.,:?/()'&-]")
# What an older redactor left of "**Password:** hunter2": it took the ** for the value and kept the password
HALF = re.compile(r"(?<![\w.*])(\*{1,3}|_{1,3}|<(?i:b|i|em|strong)>)"
                  r"((?:[\w.'-]{1,40}[ \t]){0,5}[\w.'-]{1,40}:)\[redacted\][ \t]+(?=\S)")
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
    re.compile(r"(\bpass:)(?![*_`~]+(?:[\s<]|$)|</?[A-Za-z])(\S+)"),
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


def _open(text: str, at: int, run: str) -> bool:
    """Whether `run` (**, _ or `) was opened on this line before `at` and not closed yet."""
    line = text[max(0, at - 200):at].rpartition("\n")[2]
    return NOT_MARKUP.sub("", line).count(run) % 2 == 1


def _past_markup(text: str, at: int) -> int:
    """Where the value begins that follows a separator: after tags, and after the markup that closes the name's
    (`**Password:** x`). Markup that belongs to the value (`*x*`, or a password that begins with a star) stays in it.
    The end of the text when there is no value."""
    for _ in range(6):  # bounded, so a line full of markup stays fast
        while text[at:at + 1] in (" ", "\t"):
            at += 1
        if tag := A_TAG.match(text, at):
            at = tag.end()
            continue
        run = RUN.match(text, at)
        if run is None:
            break
        end = run.end()
        if end == len(text) or text[end].isspace() or A_TAG.match(text, end):
            at = end
            continue
        size = next((n for n in range(min(3, end - at), 0, -1)
                     if text[at:at + n] == text[at] * n and _open(text, at, text[at:at + n])), 0)
        if not size:
            break
        at += size
        if NOTHING.match(text, at):  # (`KEY=`), a name on its own
            return len(text)
    return at


def _wrapped_end(text: str, start: int) -> int:
    """The end of a value in markup of its own (`a, b`, **a b** or <b>a, b</b>), whatever is inside. `start` when it has
    none."""
    if text[start - 1:start] == ">" and (tag := TAG_END.search(text, start, start + 4096)) \
            and "\n" not in text[start:tag.start()]:
        return tag.start()
    run = RUN.match(text, start, start + 5)
    for size in range(len(run.group(0)) if run else 0, 0, -1):
        mark = text[start:start + size]
        at = start + size
        for _ in range(20):  # bounded, so a line full of markup stays fast
            at = text.find(mark[::-1], at, start + 4096)
            if at < 0 or "\n" in text[start:at]:
                break
            end = at + size
            if at > start + size and ("`" in mark or not (text[at - 1].isspace() or text[end:end + 1].isalnum())):
                return end
            at = end
    return start


def _plain(text: str, start: int, inner: int, bare: str) -> str:
    """What to look up in NOT_VALUES: the first word without a closing tag, and all of a value in backticks."""
    return text[start:inner] if inner > start and text[start] == "`" else TAG_END.split(bare, maxsplit=1)[0]


def _cut_markup(text: str, start: int, inner: int, end: int) -> int:
    """Leaves out of a value the markup that closes something opened before its name: **Password: x** or
    <li>PIN: 1</li>. Nothing before `inner` is looked at."""
    if tag := TAG_END.search(text, max(start + 1, inner), end):
        end = tag.start()
    for run in ("`", "**", "__", "~~"):  # `password: x` was changed
        at = text.find(run, max(start + 1, inner), end)
        if at > 0 and _open(text, start, run) and (run == "`" or not (
                text[at - 1].isspace() or text[at + 2:at + 3].isalnum())):
            end = at
    last = text[end - 1]
    for size in (3, 2, 1) if last in "*_`~" else ():
        if end - size > start and end - size >= inner and text[end - size:end] == last * size \
                and _open(text, start, last * size):
            return end - size
    return end


def _values(text: str, names: re.Pattern, values: re.Pattern, flags: bool = False) -> str:
    """Replaces the value after each secret name. A name that isn't secret is passed over, value and all
    untouched, so `Router admin: password=x` still finds the password."""
    out, pos, at = [], 0, 0
    while (m := names.search(text, at)) is not None:
        at = m.end()
        name = m.group(1)
        quoted = flags or (m.start() > 0 and text[m.start() - 1] in "\"'")
        short = not flags and name in ("pw", "Pw", "pwd", "Pwd") and (m.group(3) == ":" or m.group(0) == f"{name}=")
        if not (secret_name(name) or (quoted and name.lower() == "pwd")  # "pwd": or --pwd: a password field
                or short or (name.strip("_").lower() == "key" and SPACED.search(text, max(0, m.start() - 11), m.start()))):
            continue
        sep = "" if flags else m.group(3)
        if sep.endswith("=") and m.group(2)[:1] == "*" and not _open(text, m.start(), m.group(2)):
            continue  # token *= 2: a sum, not markup
        start = m.end() if flags else _past_markup(text, m.end())
        spaced = start > m.end() or m.group(0)[-1:] in " \t"
        v = values.match(text, start, start + 4096)  # bounded: a long line of fields stays linear
        if v is None and sep == ":" and spaced:
            v = SIGN_VALUE.match(text, start, start + 4096)
        if v is not None and v.end() == start + 4096 and sep != ":":
            # a value longer than that runs to the end of its run (name: values find their own end below)
            quoted_value = text[start:start + 1] in ("\"", "'")
            v = (QUOTED_VALUE if quoted_value else LONG_VALUE).match(text, start)
        if v is None:
            continue
        bare = v.group(0)
        inner = _wrapped_end(text, start)
        plain = _plain(text, start, inner, bare).strip("\"'*_`~").lower()
        phrase = sep == ":" and spaced and bare[:1] not in "\"'"
        if bare.lstrip("*_`~").startswith(MARK) or HAD_ITS_TURN.match(text, start) or plain in SHELL_VALUES or (
                _ordinary(text, start, inner, plain) if phrase else plain in NOT_VALUES):
            continue
        if short and COUNT.match(text, start) or name.lower().endswith("passwords") and _about_several(text, start, phrase):
            continue
        if short and not quoted and not _odd(bare) and (sep == "=" or CODE.fullmatch(_trim(bare)) and name.lower() == "pwd"
                                                       or FOLDER.match(plain)):
            continue  # pwd: not a directory
        if name.lower() == "pwd" and not secret_name(name) and not flags and (
                CODE.fullmatch(bare) and (quoted or not _odd(bare)) or FOLDER.match(plain)):
            continue  # os.environ["PWD"] = os.getcwd() or "/home/x": the folder, not a password
        if name.lower() == "pwd" and SHELL_VAR.fullmatch(bare.strip("\"'")):
            continue
        end = v.end()
        if bare[:1] not in "\"'":  # a quoted value ends at its quote
            if sep == ":" and spaced:  # "name: words"
                end = _phrase_end(text, start, inner)
            elif sep == ":" and not _in_url(text, m.start()):  # password:Tr0ub4dor&3 is one value
                end = max(inner, start + len(_trim(ATTACHED.match(text, start).group(0))))
            elif not bare.endswith(MARK):
                end = max(inner, start + max(1, len(_trim(bare))))
            end = _cut_markup(text, start, inner, end)
        out += [text[pos:start], MARK]
        pos = at = end
    out.append(text[pos:])
    return "".join(out)


def _ordinary(text: str, start: int, inner: int, plain: str) -> bool:
    """Whether the words after a label are about it ("change it on Monday"), and not a password of several words."""
    if plain not in EITHER or inner > start:
        return plain in NOT_VALUES
    piece = text[start:start + 300]
    said = [w.strip(".,;:!?\"'*_`~()").lower() for w in piece[:_phrase_end(piece, 0)].split()[1:]]
    return (len(said) < 3 or not SENTENCE.isdisjoint(said)) and not any(_odd(w) for w in said)


def _about_several(text: str, start: int, phrase: bool) -> bool:
    """Whether "passwords:" is followed by something about them: "3 weak", "only the bank's is new"."""
    piece = text[start:start + 300]
    said = piece[:_phrase_end(piece, 0)].split()
    return COUNT.match(text, start) is not None or phrase and len(said) > 1 and not any(map(_odd, said))


def _odd(word: str) -> bool:
    """Whether a word looks like a password: a digit or a sign in it, and no date, amount or file."""
    word = word.strip(".,;:!?\"'“”‘’…*_`~()")
    return (len(word) >= 4 and word[0] not in "[{<" and MARK not in word and ODD.search(word) is not None
            and ORDINARY.fullmatch(word) is None)


def _spoken(text: str) -> str:
    """A password in a sentence. Only a word that looks like one goes, so "my password for work is long" stays."""
    out, pos, at = [], 0, 0
    while (m := SPOKEN.search(text, at)) is not None:
        at = m.end()
        start = _past_markup(text, m.end())
        v = QUOTED_VALUE.match(text, start, start + 4096) or LONG_WORD.match(text, start, start + 4096)
        if v is None or MARK in v.group(0) or m.group(1) and not CHANGED.search(text[max(0, m.start() - 60):m.start()]):
            continue
        end = v.end() if v.group(0)[0] in "\"'" else start + len(v.group(0).rstrip(".,;:?)\"'”’"))
        found = _odd(v.group(0))
        if m.group(2):  # "password for the wifi at home: correct horse 77"
            piece = text[start:start + 300]
            phrase = piece[:_phrase_end(piece, 0)]
            if len(phrase.split()) <= 6 and MARK not in phrase and _first_word(phrase) not in NOT_VALUES:
                found = found or any(_odd(w) for w in phrase.split())
                end = max(end, start + len(phrase))
        if found and end > start:
            out += [text[pos:start], MARK]
            pos = at = _cut_markup(text, start, start, end)
    out.append(text[pos:])
    return "".join(out)


def _listed(kind: str, word: str) -> bool:
    """Whether a word in a list is one of the secrets its label names."""
    word = word.strip(".,;:!?\"'“”‘’*_`~()[]{}")
    if kind in ("pin", "bare"):
        return re.fullmatch(r"\d{4,8}", word) is not None
    if kind == "spare" and re.fullmatch(r"\d{3,8}(?:-\d{3,8})*", word):
        return True
    return _odd(word) and (kind != "key" or KEY_LIKE.fullmatch(word) is not None)


def _in_item(kind: str, text: str, start: int, end: int, several: bool) -> list[tuple[int, int]] | None:
    """What goes from one item of a list: the secret, with a name before it too ("bank 4821"). Nothing from one that is
    something else, and None when that ends the list."""
    found = [(m.start(), m.end()) for m in re.finditer(r"\S+", re.sub(r"\([^()]*\)\s*$", "", text[start:end]))]
    said = [text[start + a:start + b] for a, b in found]
    if any(MARK in w for w in said):
        return []
    if len(said) > 1 and said[1].lower() in AFTER_ITEM and _listed(kind, said[0]):
        said = said[:1]  # "hunter2 and hunter3 are old"
    if len(said) > (6 if several else 1) or not several and any(map(LIST_FIELD.match, said)):
        return None  # {"password":"x","id":"a1"}: what follows is another field
    odd = [n for n, w in enumerate(said) if _listed(kind, w)]
    if len(said) > 1:
        plain = {w.strip(".,;:!?\"'()").lower() for w in said}
        if not SENTENCE.isdisjoint(plain) or not odd or odd[-1] != len(said) - 1:
            return []
    spans = []
    for n in odd:
        a, b = (start + x for x in found[n])
        if (field := LIST_FIELD.match(text, a, b)) is not None:
            a = field.end()
            if not _listed(kind, text[a:b]):
                continue
        while a < b - 1 and text[a] in "\"'`*(":
            a += 1
        while b > a + 1 and text[b - 1] in "\"'`*.,;:?)}":
            b -= 1
        spans.append((a, b))
    if kind == "password" and len(spans) == 1 and len(said) > 1 and not said[-2].endswith((":", "=", "-", "–")):
        spans = [(start + found[0][0], spans[0][1])]  # it may be one of several words
    return spans


def _lists(text: str) -> str:
    """Several secrets after one label: "passwords: hunter2, hunter3 and hunter4", or one on each line under it."""
    out, pos, at = [], 0, 0
    while (m := LISTED.search(text, at)) is not None:
        at, several = m.end(), m.group(1) is not None
        kind = next(k for k, v in m.groupdict().items() if v is not None)
        line = text[max(text.rfind("\n", max(0, m.start() - 200), m.start()) + 1, m.start() - 200):m.start()]
        if kind == "bare" and line.strip(" \t>#*_-").lower() not in ("", "the", "my", "our"):
            continue  # promo codes, error codes
        kind = kind.removesuffix("s") if kind != "passwords" else "password"
        spans: list[tuple[int, int]] = []
        below = LIST_BELOW.match(text, at)
        if below:
            if not below.group(1) and len(line.split()) > 4:
                continue
            at, bullets = below.end(), False
            while at < len(text) and (row := LIST_LINE.match(text, at)) is not None:
                bullet, end = row.group(1), row.start(2) + len(row.group(2).rstrip())
                if end - row.start(2) > 300 or not bullet and (
                        bullets or not several or len(row.group(2).split()) != 1 or text[end - 1] == ":"):
                    break
                bullets = bullet is not None
                spans += _in_item(kind, text, row.start(2), end, True) or []
                at = row.end()
        else:
            if several:
                begins = LIST_BEGINS.match(text, at)
                if kind == "bare" and not begins.group(1):
                    continue
                at, first, sure = begins.end(), True, begins.group(1) is not None
            else:
                done = text.find(MARK, at, at + 120)
                if done < 0 or any(ch in "\n,;" for ch in text[at:done]):
                    continue
                at, first, sure = done + len(MARK), False, True
            while True:
                if not first:
                    if (step := NEXT_ITEM.match(text, at)) is None:
                        break
                    at = step.end()
                stop = ITEM_ENDS.search(text, at, at + 300)
                got = _in_item(kind, text, at, stop.start(), several)
                if got is None or not got and not several or first and not sure and (not got or got[0][0] - at > 3):
                    break
                spans += got
                at, first = stop.start(), False
        for start, end in spans:
            out += [text[pos:start], MARK]
            pos = end
    out.append(text[pos:])
    return "".join(out)


def _above(m: re.Match) -> str:
    return f"{m.group(1)}{MARK}" if _odd(m.group(2)) and not m.group(2).endswith(":") else m.group(0)


def _first_word(value: str) -> str:
    """The word to look up when a value may be ordinary text. A value in backticks is never that, so it counts whole."""
    found = [value] if value.startswith("`") else value.split(None, 1) or [""]
    return found[0].strip(".,;:!\"'*_`~").lower()


def _secret_label(cell: str) -> bool:
    """Whether a table cell names a secret: Wifi password, **API key**, PIN:."""
    label = re.sub(r"\s*\([^()]*\)$", "", A_TAG.sub("", cell[:300]).strip(" \t*_`~:"))
    parts = label.split()
    if not 1 <= len(parts) <= 6:
        return False
    return (secret_name(parts[-1]) or ENDS_IN_LABEL.search(label) is not None
            or tuple(p.lower() for p in parts[-2:]) in PAIRS - {("session", "id"), ("key", "id")})


def _kind(cell: str) -> str:
    """What a cell with this name goes with: a password, a pin, a code, a key, or "" when that is no secret."""
    label = re.sub(r"\s*\([^()]*\)$", "", A_TAG.sub("", cell[:300]).strip(" \t\r\n*_`~:"))
    if label.endswith("?") or len(label.split()) > 6:
        return ""
    return next((kind for kind, names in KINDS if names.search(label)), "key" if _secret_label(label) else "")


def _in_cell(kind: str, cell: str) -> bool:
    """Whether a cell of that kind holds the secret itself, and not something about it."""
    bare = A_TAG.sub("", cell[:300]).strip(" \t\r\n*_`~")
    words = bare.split()
    if not words or bare.startswith("[") or not any(ch.isalnum() for ch in bare):
        return False
    if kind == "pin":
        return re.fullmatch(r"[#*]?\d(?:[ -]?\d){3,7}[#*]?", bare) is not None and ORDINARY.fullmatch(bare) is None
    if kind == "code":
        return re.search(r"\d.*\d", bare) is not None and any(map(_odd, words))
    if kind == "key":
        return len(words) == 1 and KEY_LIKE.fullmatch(bare) is not None and _odd(bare)
    first = _first_word(bare)
    if first in EITHER:
        return not _ordinary(bare, 0, 0, first)
    if first in ABOUT_ONE or ORDINARY.fullmatch(bare) or COUNT.match(bare):
        return False
    return len(words) == 1 or any(map(_odd, words)) or (ABOUT_ONE | SENTENCE).isdisjoint(w.strip(".,;:!").lower() for w in words)


def _put(text: str, spans: list[tuple[int, int]]) -> str:
    """The text with the mark in place of what is in these spans, the spaces around it kept."""
    out, pos = [], 0
    for start, end in spans:
        inside = text[start:end]
        start += len(inside) - len(inside.lstrip())
        out += [text[pos:start], MARK]
        pos = start + len(inside.strip())
    return "".join([*out, text[pos:]])


def _columns(text: str) -> str:
    """Markdown tables with a column of passwords: the cells under its heading."""
    if "|" not in text or "--" not in text:
        return text
    lines = text.split("\n")
    kinds: list[str] = []
    for n, line in enumerate(lines):
        after = lines[n + 1] if n + 1 < len(lines) else ""
        if "|" not in line:
            kinds = []
            continue
        edge = "" if line.lstrip(" \t>").startswith("|") else "|"  # a table may have no | at its sides
        cells = [(c.start(1) - len(edge), c.end(1) - len(edge), c.group(1)) for c in CELL.finditer(edge + line)]
        if "-" in after and "|" in after and not after.strip(" \t\r>|:-"):
            kinds = [_kind(cell) for _, _, cell in cells]
            if any(kind and (_odd(c) or MARK in c) for kind, (_, _, c) in zip(kinds, cells[1:])):  # no headings: | PIN | 4821 |
                kinds = []
        elif any(kinds):
            lines[n] = _put(line, [(a, b) for (a, b, cell), kind in zip(cells, kinds) if kind and _in_cell(kind, cell)])
    return "\n".join(lines)


def _html_tables(text: str) -> str:
    """The same in HTML, and the cell after a name: <td>Password</td><td>hunter2</td>."""
    spans: list[tuple[int, int]] = []
    kinds: list[str] | None = None  # of the table's columns. None: its first row is still to come
    row: list[tuple[int, int, bool]] = []

    def end_row() -> None:
        nonlocal kinds
        cells = [text[a:b] for a, b, _ in row]
        names = [_kind(c) for c in cells]
        headings = all(th for *_, th in row)
        # after its name, unless that is a heading in a row of them
        found = {n + 1 for n, kind in enumerate(names[:-1]) if kind and not names[n + 1]
                 and (_in_cell(kind, cells[n + 1]) if n == 0 and not headings else _odd(A_TAG.sub("", cells[n + 1][:300])))}
        if kinds is None:
            paired = found or any(kind and MARK in cell for kind, cell in zip(names, cells[1:]))
            kinds = names if headings else [] if paired else ["", *names[1:]]
        else:
            found |= {n for n, kind in enumerate(kinds[:len(cells)]) if kind and _in_cell(kind, cells[n])}
        spans.extend(row[n][:2] for n in sorted(found))
        row.clear()

    for m in HTML_TABLE.finditer(text):
        tag = (m.group(1) or "").lower()
        if tag in ("td", "th"):
            close = CELL_END.search(text, m.end())
            row.append((m.end(), close.start() if close else len(text), tag == "th"))
            continue
        if row:
            end_row()
        if not tag:
            kinds = None
    if row:
        end_row()
    return _put(text, spans)


def _row(m: re.Match) -> str:
    """A table row, with the cell after each secret name redacted. Among headings, and after other cells, where the name
    may be a heading itself, only a value that has a digit or a sign goes."""
    row, text = m.group(0), m.string
    above = text.rfind("\n", 0, max(0, m.start() - 1)) + 1
    body = m.start() > 0 and text[above:m.start()].lstrip(" \t>").startswith("|")
    heading = RULE.match(text, m.end()) is not None
    out, pos = [], 0
    after = sure = False
    first = True
    for cell in CELL.finditer(row):
        value = cell.group(1)
        bare = A_TAG.sub("", value).strip(" \t*_`~")
        word = _first_word(bare if "`" not in value else value.strip())
        if after and bare and not bare.startswith(MARK) and word not in NOT_VALUES and (
                sure or (_odd(bare) if heading else SIGNS.search(bare.replace(MARK, "")))):
            begin = cell.start(1) + len(value) - len(value.lstrip(" \t"))
            out += [row[pos:begin], MARK]
            pos = begin + len(value.strip(" \t"))
            after = False
        else:
            after = _secret_label(value)
            sure = not heading and (first or body)
        first = first and not bare
    out.append(row[pos:])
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


def _phrase_end(text: str, start: int, inner: int = 0) -> int:
    """Where a several-word value that begins at `start` ends, `inner` at the earliest. A closing bracket whose
    opener is inside the phrase belongs to it ("abc123 (expires tomorrow)"). Trailing spaces stay outside."""
    at = max(start + 1, inner)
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
    first = _first_word(m.group(2))
    if m.group(2).lstrip("*_`~").startswith(MARK) or first in SEED_PROSE or not m.group(2).strip(" \t\r*_`~"):
        return m.group(0)
    return f"{m.group(1)}{MARK}"


def _prose(text: str) -> str:
    """ "My password is x", "Password for the wifi: x y": one word after "is", and words after a colon."""
    out, pos, at = [], 0, 0
    while (m := PROSE.search(text, at)) is not None:
        at = m.end()
        start = _past_markup(text, m.end())
        v = LONG_WORD.match(text, start)
        if v is None:
            continue
        inner = _wrapped_end(text, start)
        plain = _plain(text, start, inner, v.group(0)).strip(".,;:!\"'*_`~").lower()
        if v.group(0).lstrip("*_`~").startswith(MARK) or v.group(0) == "|" or (
                _ordinary(text, start, inner, plain) if m.group(1) or m.group(2) else plain in NOT_VALUES):
            continue
        end = max(v.end(), inner)
        if m.group(1) or m.group(2):
            end = max(end, _phrase_end(text, start, inner))
        end = _cut_markup(text, start, inner, end)
        out += [text[pos:start], MARK]
        pos = at = end
    out.append(text[pos:])
    return "".join(out)


def _halves(text: str) -> str:
    """Finishes what an older redactor left half done: `**Password:[redacted] hunter2` is `**Password:** [redacted]`."""
    out, pos, at = [], 0, 0
    while (m := HALF.search(text, at)) is not None:
        at = m.end()
        if text.startswith(MARK, at) or text[at:at + 40].split()[0].strip(".,;:!\"'*_`~").lower() in NOT_VALUES:
            continue
        opened, label = m.groups()
        closing = f"</{opened[1:]}" if opened[0] == "<" else opened
        end = _phrase_end(text, m.end())
        if text[m.end():end].endswith(closing):  # **password:x y**
            out += [text[pos:m.start()], opened, label, MARK, closing]
        else:
            out += [text[pos:m.start()], opened, label, closing, " ", MARK]
        pos = at = end
    out.append(text[pos:])
    return "".join(out)


def _auth(m: re.Match) -> str:
    if m.group(2).strip("*_`~") == MARK:
        return m.group(0)
    value = m.group(2).strip("*_`~")
    if re.fullmatch(r"[a-z]+(?:\s+[a-z]+)?", value):  # "Authorization: pending from the bank" is prose
        return m.group(0)
    return f"{m.group(1)}{MARK}"


def text_of(data: bytes) -> str | None:
    """A file's content as text with plain line ends, whatever its name says: UTF-8, what Windows writes (UTF-16), or an old
    one-byte encoding. None when it isn't text."""
    text = _decoded(data)
    return text if text is None else text.replace("\r\n", "\n").replace("\r", "\n")


def _decoded(data: bytes) -> str | None:
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return data.decode("utf-32", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    start = data[:4096]
    if start.count(0) * 4 >= len(start) > 1:  # UTF-16 without its mark: every other byte of plain letters is a zero
        text = data.decode("utf-16-le" if start[1::2].count(0) >= start[::2].count(0) else "utf-16-be", "replace")
        begin = text[:2048]
        return text if sum(ch.isprintable() or ch.isspace() for ch in begin) >= 0.95 * len(begin) else None
    if 0 in start:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if exc.start >= len(data) - 3:  # only the start of a file was read, up to the middle of a letter
            return data[:exc.start].decode("utf-8-sig")
    odd = sum(b < 32 and b not in b"\t\n\r\f\x1b" for b in start)
    return None if odd * 50 > len(start) else data.decode("cp1252", "replace")


def redact(text: str) -> str:
    if not text:
        return text
    text = KEYS.sub(MARK, text)
    text = URL.sub(_url, text)
    text = AUTH_HEADER.sub(_auth, text)
    text = COOKIE_HEADER.sub(lambda m: f"{m.group(1)}{MARK}", text)
    text = BEARER.sub(lambda m: f"{m.group(1)} {MARK}", text)
    for command in COMMANDS:
        text = command.sub(lambda m: m.group(0) if m.group(2).lstrip("*_`~").startswith(MARK)
                           else f"{m.group(1)}{MARK}", text)
    text = FISH_SET.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MARK}"
                        if secret_name(m.group(2)) and not m.group(4).startswith(MARK) else m.group(0), text)
    text = ROW.sub(_row, _html_tables(_columns(text)))
    text = _values(_lists(text), NAME_SEP, VALUE)
    text = _values(text, FLAG_SEP, FLAG_VALUE, flags=True)
    text = SEED.sub(_seed, text)
    text = _spoken(_prose(text))
    text = PIN.sub(lambda m: f"{m.group(1)}{MARK}", text)
    text = _lists(ABOVE.sub(_above, text))
    text = BASE64.sub(MARK, text)
    text = SLASHED_KEY.sub(lambda m: m.group(0) if _wordy(m.group(0)) else MARK, text)
    text = RANDOM.sub(_random, text)
    return _halves(text)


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
