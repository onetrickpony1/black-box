"""The redactor is the one thing standing between your shell history and a stored secret."""

import pytest

from black_box.redact import MARK, redact, redact_url

LEAKS = [
    "export ANTHROPIC_API_KEY=sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345",
    "curl -H 'Authorization: Bearer abcdefghijklmnop1234567890' https://api.example.com",
    "git clone https://sam:hunter2hunter2@github.com/x/y.git",
    "gh auth login --with-token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
    "mysql -u root --password=CorrectHorse9",
    "PGPASSWORD=s3cr3t psql",
    "token: glpat-abcdefghijklmnop1234",
    "aws configure set aws_access_key_id AKIAABCDEFGHIJKLMNOP",
    "https://example.com/reset?token=abc123&user=me",
    "https://maps.googleapis.com/x?key=AIzaSyA1234567890abcdefghijklmnopqrstu",
    "matrix access_token: syt_Y2xhdWRl_abcdefghijklmnopqrst_1a2b3c",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    "secret = 'Xk9#pL2$'",
    "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----",
    "wg set wg0 private-key Gk2zYoJ5Qx8vR3mNpL7tW1aB4cD6eF9hJ0kM2nP5qS8=",
    "tailscale up --authkey tskey-auth-kABCDEF1234-abcdefghijklmnop",
]
SECRETS = ["sk-ant-api03", "abcdefghijklmnop1234567890", "hunter2hunter2", "ghp_abc", "CorrectHorse9", "s3cr3t",
           "glpat-", "AKIAABCDEFGHIJKLMNOP", "abc123", "AIzaSy", "syt_", "dozjgNryP4J3", "Xk9#pL2$",
           "b3BlbnNzaC1rZXktdjEAAAAA", "Gk2zYoJ5Qx8vR3mNpL7tW1aB4cD6eF9hJ0kM2nP5qS8", "tskey-auth"]


@pytest.mark.parametrize("line,secret", list(zip(LEAKS, SECRETS)))
def test_secrets_are_removed(line, secret):
    out = redact(line)
    assert secret not in out, out
    assert MARK in out


@pytest.mark.parametrize("line", [
    "git commit -m 'Resident chats: a table keeps a chat open'",
    "cd ~/Apps/black-box && pytest -q",
    "git show 4e180f7a9c1d2b3e4f5a6b7c8d9e0f1a2b3c4d5e",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "uv tool install --editable ~/Apps/black-box",
    "systemctl --user restart wrong-number",
    "The spare key is in the blue box in the garage.",
])
def test_ordinary_lines_stay_as_they_are(line):
    assert redact(line) == line


def test_secret_looking_query_values_go_and_the_rest_stays():
    out = redact_url("https://shop.example/cart?item=42&session_id=abcd&sig=zzz")
    assert "item=42" in out and "abcd" not in out and "zzz" not in out


def test_flags_with_a_secret_name_lose_their_value():
    assert redact("restic --password-file ~/.pw backup") == "restic --password-file ~/.pw backup"  # a path
    assert "hunter2" not in redact("app --token hunter2 --verbose")


@pytest.mark.parametrize("line,secret", [
    ('password = "correct horse battery"', "correct horse"),
    ("app --password 'my secret pass' --go", "my secret"),
    ("sshpass -p hunter2 ssh pi@host", "hunter2"),
    ("mysql -u root -phunter2 shop", "hunter2"),
    ("curl -u bob:hunter2 https://x", "hunter2"),
    ("pin: 1234", "1234"),
    ("my bank PIN is 482913", "482913"),
])
def test_more_shapes_of_secret(line, secret):
    assert secret not in redact(line), redact(line)


def test_authors_and_spinners_are_not_secrets():
    assert redact('{"author": "me"}') == '{"author": "me"}'
    assert redact("spinning: yes, pinned: 12") == "spinning: yes, pinned: 12"


def test_long_runs_stay_fast():
    import time

    text = ("a.b-c" * 4000) + " token=x"
    start = time.monotonic()
    redact(text)
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("line,secret", [
    ("curl -H 'Authorization: lin_api_abc123def456' https://api", "abc123def456"),
    ("curl -H 'Authorization: 5f3c9a1b2e7d' x", "5f3c9a1b2e7d"),
    ("authorization=Zm9vOmJhcg", "Zm9vOmJhcg"),
    ("export AUTHORIZATION=hunter2hunter2", "hunter2"),
    ("Authorization: Token abc123", "abc123"),
    ("docker login -u bob -p hunter2 registry", "hunter2"),
    ("redis-cli -a hunter2 ping", "hunter2"),
    ("smbclient //nas/share -U bob%hunter2", "hunter2"),
    ("unzip -P hunter2 secret.zip", "hunter2"),
    ("htpasswd -b .htpasswd bob hunter2", "hunter2"),
    ("My password is hunter2", "hunter2"),
    ('password = "unterminated secret', "unterminated"),
    ("npm config set //registry/:_authToken npm_abcdefghijklmnopqrstuvwxyz0123456789", "npm_abc"),
    ("curl -H 'Cookie: sid=abc123; theme=dark' x", "abc123"),
    ("accessToken=abc123 refresh", "abc123"),
    ("aws_secret_access_key = wJalrXUtnFEMI", "wJalrXUtnFEMI"),
    ("ssh_key: AAAAB3NzaC1yc2E", "AAAAB3NzaC1yc2E"),
    ("KEY=abc123", "abc123"),
])
def test_leaks_found_in_the_second_review(line, secret):
    assert secret not in redact(line), redact(line)


@pytest.mark.parametrize("line", [
    "Renew passport: book an appointment",
    "Keynote: send slides",
    "Hockey: practice at 18:00",
    "Car keys: in the drawer",
    "Spare key: blue box in the garage",
    "Bus pass: in my wallet",
    "Signal: +35699123456",
    "Compass: north",
    "Design: final",
    "assignment: due Friday",
    "Secretary: Maria",
    "Cookie: chocolate chip",
    "KeyError: 'name'",
    "TokenError: invalid",
    "PasswordField: required",
    "mysql -u root -p shop",
    "mysqldump -h db -P 3306 -p mydb",
    "sshpass -f ~/.pw ssh -p 2222 me@host",
    "docker run -u 1000:1000 image",
    "podman run --user 0:0 image",
    "date -u +%H:%M:%S",
    "pytest tests/test_A_long_snake_case_name_with_a_Capital_and_2_digits",
    "git checkout fix-Login-2fa-redirect-when-the-session-is-stale",
    "https://www.google.com/search?q=a+b%26c&client=firefox",
])
def test_ordinary_text_found_in_the_second_review_stays(line):
    assert redact(line) == line, redact(line)


@pytest.mark.parametrize("line,secret", [
    ("Router admin: password=hunter2", "hunter2"),
    ("Note:password=hunter2", "hunter2"),
    ("a=b,password=hunter2", "hunter2"),
    ("database:\n  password: hunter2", "hunter2"),
    ("services:\n  db:\n    environment:\n      POSTGRES_PASSWORD: hunter2", "hunter2"),
    ("Wifi:\npassword: hunter2", "hunter2"),
    ("https://x.com/cb#access_token=abcdef&token_type=bearer", "abcdef"),
    ("PASSWORD2=hunter2", "hunter2"), ("password1: hunter2", "hunter2"), ("DB_PASSWORD_1=hunter2", "hunter2"),
    ("API_KEY_V2=hunter2", "hunter2"), ("TOKEN_PROD=hunter2", "hunter2"), ("GITHUB_TOKEN_RO=hunter2", "hunter2"),
    ("OPENAI_API_KEY_2=hunter2", "hunter2"), ("password_confirmation=hunter2", "hunter2"),
    ("secret_key_base: hunter2", "hunter2"), ("dbpass=hunter2", "hunter2"), ("DBPASS=hunter2", "hunter2"),
    ("privkey=hunter2", "hunter2"), ("sessionid=hunter2", "hunter2"), ("JSESSIONID=hunter2", "hunter2"),
    ("csrftoken=hunter2", "hunter2"), ("rootpw=hunter2", "hunter2"), ("PHPSESSID=hunter2", "hunter2"),
    ("connect.sid=hunter2", "hunter2"), ("creds=hunter2", "hunter2"), ("pass-phrase: hunter2", "hunter2"),
    ('subprocess.run(["mysql", "--password=hunter2"])', "hunter2"), ('command: ["--api-key=abc123"]', "abc123"),
    ("x;--password=hunter2", "hunter2"), ("--password hunter2", "hunter2"),
    ("openssl enc -pass pass:hunter2 -in f", "hunter2"), ("openssl rsa -passin pass:hunter2", "hunter2"),
    ("curl --cookie 'session=abc123' x", "abc123"), ("curl -b 'session=abc123' x", "abc123"),
    ("wifi pass: hunter2", "hunter2"), ("PASSWORD := hunter2", "hunter2"), ("My password is: hunter2", "hunter2"),
    ("password for gmail: hunter2", "hunter2"), ("Il-password hija hunter2", "hunter2"),
    ("Password tal-email: hunter2", "hunter2"), ("redis://:hunter2@host", "hunter2"),
    ("nmcli dev wifi connect Home password hunter2", "hunter2"),
    ("aws configure set aws_secret_access_key hunter2", "hunter2"),
    ("CREATE USER bob IDENTIFIED BY 'hunter2';", "hunter2"), ("ALTER ROLE x WITH PASSWORD 'hunter2'", "hunter2"),
    ('{"pin": "1234"}', "1234"), ("PIN 4821", "4821"), ("door code: 4821", "4821"),
    ('password = "ab\\"cd efg"', "efg"), ("mnemonic: abandon ability able", "abandon"),
    ("seed_phrase: abandon ability able", "abandon"),
    ("https://a.com/login?redirect=https://y.com/cb?token=abc123", "abc123"),
    ("https://0123456789abcdef0123456789abcdef@o1.ingest.sentry.io/1", "0123456789abcdef"),
    ("https://shop.com/cart;jsessionid=ABC123XYZ?x=1", "ABC123XYZ"),
])
def test_leaks_found_in_the_third_review(line, secret):
    assert secret not in redact(line), redact(line)


@pytest.mark.parametrize("line", [
    "https://github.com/someone/BlackBox/blob/main/src/Redact2.py",
    "cd /home/someone/Documents/Photos/Lisbon2024/Summer",
    "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit",
    "docker login --password-stdin registry",
    "Password: change it on Monday",
    "Token: bring two for the bus",
    "Credentials: in the drawer",
    "Signature: needed on page 3",
    "Password was changed",
    "password is wrong",
    "pin is the blue one",
    "Authorization: pending from the bank",
    "PRIMARY_KEY=id",
    "sort_key=name",
    "PWD=/home/x",
    'data = {"credentials": {',
    "The bus pass: in my wallet",
])
def test_ordinary_text_found_in_the_third_review_stays(line):
    assert redact(line) == line, redact(line)


def test_long_lines_with_commands_stay_fast():
    import time

    for text in (("curl x " + "y" * 193) * 1000, "set cookie: none, " * 10000, "a: b " * 40000):
        start = time.monotonic()
        redact(text)
        assert time.monotonic() - start < 1.5, text[:20]


@pytest.mark.parametrize("line,secret", [
    ("https://accounts.youtube.com/accounts/SetSID?ssdc=1&sidt=ALWU2cs9YpQNpBrhKoHbDd9lnC+abcDEF123", "ALWU2cs9"),
    ("https://a.com/x?sidt=ALWU2cs9YpQNpBrhKoHb+[redacted]&ssdc=1", "ALWU2cs9"),
    ("token blob jZJNb9swDIbv/RWG7v6Q4ziOkLjLFhQL0G1B4+6wyyDLVKIhljxRSov++x=", "jZJNb9sw"),
])
def test_random_values_in_urls_and_base64_with_slashes_go(line, secret):
    assert secret not in redact(line), redact(line)


def test_redacting_twice_changes_nothing():
    for line in ("PASSWORD=hunter2 and https://x.com/?token=abc#k=1", "curl -u bob:pw https://a", "ok text"):
        once = redact(line)
        assert redact(once) == once


@pytest.mark.parametrize("line,secret", [
    ("https://a.com/?redirect_uri=https://app.com/cb%3Fcode%3Dabc123def", "abc123def"),
    ("https://a.com/?next=%2Fverify%3Ftoken%3Dabc123def", "abc123def"),
    # invented, and in two parts: secret scanners take it for a real one
    ("https://hooks.slack.com/serv" "ices/T04ABCD1E/B05FGHI2J/aBcDeFgHiJkLmNoPqRsTuVwX", "aBcDeFgHiJk"),
    ("https://discord.com/api/webhooks/123456789012345678/AbCdEfGhIjKlMnOpQrStUvWxYz_12345", "AbCdEfGh"),
    ("https://api.telegram.org/bot6012345678:AAFk3xAbCdEfGhIjKlMnOpQrStUvWxYz123/getUpdates", "AAFk3x"),
    ("aws_secret wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "wJalrXUtnFEMI"),
    ("MYSQL_PWD=hunter2", "hunter2"), ("DB_PWD=hunter2", "hunter2"), ("Uid=bob;Pwd=hunter2;", "hunter2"),
    ("$db = ['password' => 'hunter2'];", "hunter2"),
    ("//registry.npmjs.org/:_authToken=abcdef123456", "abcdef123456"), ("_password = \"hunter2\"", "hunter2"),
    ("__API_KEY__ = 'abc'", "abc"), ("-Djavax.net.ssl.keyStorePassword=hunter2", "hunter2"),
    ('os.environ["API_KEY"] = "abc123"', "abc123"), ("$config['db_password'] = 'hunter2';", "hunter2"),
    ("define('DB_PASSWORD', 'hunter2');", "hunter2"), ("set -gx GITHUB_TOKEN abc123", "abc123"),
    ("https://example.com/#/callback?code=4/0AbCdEf", "0AbCdEf"),
    ("password: correct horse battery staple", "horse"),
])
def test_leaks_found_in_the_fourth_review(line, secret):
    assert secret not in redact(line), redact(line)


@pytest.mark.parametrize("line", [
    "if password == confirm:",
    "see [the docs](https://ex.com/a?page=2)",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLx0sYbCqOb8TBPRdmBHs5Iftvv9TPboYG",
    "openssl enc -pass file:/tmp/pw -in a",
    "set -gx EDITOR nvim",
    "https://github.com/someone/BlackBox/blob/main/src/Redact2.py",
])
def test_ordinary_text_found_in_the_fourth_review_stays(line):
    assert redact(line) == line, redact(line)


def test_markdown_links_keep_their_bracket_and_sql_is_idempotent():
    assert redact("[x](https://ex.com/a?token=abc)").endswith(")")
    once = redact("ALTER USER bob WITH PASSWORD 'hunter2';")
    assert once.endswith(";") and redact(once) == once


def test_nested_redirects_stay_fast_and_never_crash():
    import time

    start = time.monotonic()
    redact("https://a/?r=" * 20 + "https://a/?token=abc")
    deep = "https://a/?r=" + "%25" * 0 + "https%3A%2F%2Fa%2F%3Fr%3D" * 500 + "x"
    redact(deep)
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("line,want", [
    ("Token: 3 left", "Token: [redacted]"),  # after a colon the value runs on: the price of catching phrases
    ("token: abc123, expires: 2025-01-01, user: bob", "token: [redacted], expires: 2025-01-01, user: bob"),
    ("{password: hunter2, user: bob}", "{password: [redacted], user: bob}"),
    ("password: correct horse battery staple # do not commit", "password: [redacted] # do not commit"),
    ("token := getToken(ctx); x := 1", "token := [redacted]; x := 1"),
    ("set -e GITHUB_TOKEN\nls -la", "set -e GITHUB_TOKEN\nls -la"),
    ("set -gx API_KEY\nrm -rf build", "set -gx API_KEY\nrm -rf build"),
    ("set -l token (cat file)", "set -l token (cat file)"),
    ("pwd=$(pwd)", "pwd=$(pwd)"),
    ("local pwd=$PWD; cd /tmp", "local pwd=$PWD; cd /tmp"),
    ("Driver=x;Uid=bob;Pwd=hunter2;", "Driver=x;Uid=bob;Pwd=[redacted];"),
    ("ls Photos2026/HolidayInMaltaWithFamily/Day1", "ls Photos2026/HolidayInMaltaWithFamily/Day1"),
])
def test_cases_from_the_fifth_review(line, want):
    assert redact(line) == want


def test_the_fifth_review_s_idempotence_and_speed_cases():
    import time

    for line in ("https://a.com/?next=code=abc", "https://x.com/?sidt=ALWU2cs9+[redacted]&a=1"):
        once = redact(line)
        assert redact(once) == once and "abc" not in once and "ALWU" not in once
    start = time.monotonic()
    redact("https://a.com/" + ")" * 200000)
    redact("[x](https://a.com/(" + ")" * 200000)
    assert time.monotonic() - start < 2


@pytest.mark.parametrize("line,secret", [
    (("https://login.example.com/authorize?redirect_uri=https%3A%2F%2Fapp.example.com%2Fcb%3Fcode%3DSplxlOBeZQQYbYS6"
      "WxSbIA%26gh%3Dghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123"), "SplxlOBe"),
    ("https://a.com/?next=%2Fcb%3Fpassword%3Dhunter2%26k%3Dghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123", "hunter2"),
    ("password: P@ss|w0rd!", "w0rd"), ("password: abc;def", "def"), ('password: abc"def ghi', "def"),
    ("password: correct horse,battery staple", "battery"),
    ("secret: correct horse battery staple", "horse"), ("auth: bob hunter2", "hunter2"),
    ("credentials: bob hunter2", "hunter2"), ("PIN: 1234 5678", "5678"), ("WIFI_KEY: aa bb cc", "bb"),
    ('{"user":"bob","pwd":"hunter2"}', "hunter2"), ("mysql --pwd hunter2", "hunter2"),
    ("Seed phrase: abandon ability able", "ability"), ("recovery phrase is abandon ability", "abandon"),
    ("set --export TOKEN abc123", "abc123"),
])
def test_leaks_found_in_the_sixth_review(line, secret):
    assert secret not in redact(line), redact(line)


def test_the_sixth_review_s_brackets_and_speed():
    import time

    assert redact("api_key=x-ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123").endswith("[redacted]")
    once = redact("https://a.com/?token=abc=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123")
    assert redact(once) == once and not once.endswith("]]")
    assert redact("{password=hunter2}") == "{password=[redacted]}"
    start = time.monotonic()
    redact("uid=a " * 33000)
    redact("type=SYSCALL uid=0 gid=0 " * 8000)
    assert time.monotonic() - start < 2


@pytest.mark.parametrize("line,want", [
    ("https://www.google.com/search?q=token:abc&x=1", "https://www.google.com/search?q=token:[redacted]&x=1"),
    ("token:abc user:bob status:200", "token:[redacted] user:bob status:200"),
    ("token: abc123 (expires tomorrow)", "token: [redacted]"),
    ("INFO token: refreshed in 120ms (cache miss) at 10:00", "INFO token: [redacted]"),
    ("My recovery phrase is stored in the safe", "My recovery phrase is stored in the safe"),
    ("backup words: none written yet, ask Maria", "backup words: none written yet, ask Maria"),
    ("The seed phrase is: abandon zoo", "The seed phrase is: [redacted]"),
    ("| token: abc | other |", "| token: [redacted] | other |"),
    ('os.environ["PWD"] = "/home/x"', 'os.environ["PWD"] = "/home/x"'),
])
def test_cases_from_the_seventh_review(line, want):
    assert redact(line) == want
    assert redact(want) == want


@pytest.mark.parametrize("line,secret", [
    ("seed phrase: also abandon ability able about above", "abandon"),
    ("recovery words: check zoo zebra wrap", "zebra"),
    ("Password:Tr0ub4dor&3", "&3"), ("password:hunter2;rest", "rest"), ("PASSWORD:abc|def", "def"),
    ('{"Pwd": "hunter2"}', "hunter2"), ('{"PWD": "hunter2"}', "hunter2"), ("--Pwd hunter2", "hunter2"),
    ("https://x.com/?x=AKIAIOSFODNN7EXAMPLE.tail", "tail"),
])
def test_leaks_found_in_the_eighth_review(line, secret):
    out = redact(line)
    assert secret not in out, out
    assert redact(out) == out


@pytest.mark.parametrize("line,secret", [
    ("seed phrase: safe salad salmon salon salt", "salad"),
    ("https://x.com/a?key=Tr0ub4dor:ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123", "Tr0ub4dor"),
    ('"pwd": "$ecretPass1"', "ecretPass1"),
])
def test_leaks_found_in_the_ninth_review(line, secret):
    out = redact(line)
    assert secret not in out and redact(out) == out, out


@pytest.mark.parametrize("line,want", [
    ('echo "token:abc" > f; ls', 'echo "token:[redacted]" > f; ls'),
    ("token:abc | grep x", "token:[redacted] | grep x"),
    ("{token:abc,user:bob}", "{token:[redacted],user:bob}"),
    ("(password:abc) next", "(password:[redacted]) next"),
    ("token:abc&user=x status=ok", "token:[redacted]&user=x status=ok"),
    ('os.environ["PWD"] = os.getcwd()', 'os.environ["PWD"] = os.getcwd()'),
    ("env['PWD'] = cwd", "env['PWD'] = cwd"),
    ('"PWD": "C:\\Users\\me"', '"PWD": "C:\\Users\\me"'),
])
def test_damage_found_in_the_ninth_review(line, want):
    assert redact(line) == want


def test_url_context_check_is_linear():
    import time

    start = time.monotonic()
    redact("x?/token:z9;" * 17000)
    assert time.monotonic() - start < 1


@pytest.mark.parametrize("line,secret", [
    ("password:Tr0ub'4dor", "4dor"), ('password:Tr0ub"4dor x', "4dor"),
    ('{"pwd": 123456}', "123456"), ("'pwd': Hunter2", "Hunter2"),
])
def test_leaks_found_in_the_tenth_review(line, secret):
    out = redact(line)
    assert secret not in out and redact(out) == out, out


def test_tenth_review_speed_and_prose():
    import time

    start = time.monotonic()
    redact("token:x," * 25000)
    redact("a apiKey:e, " * 5000)
    assert time.monotonic() - start < 6  # a second here, more on a busy build machine, minutes when it goes wrong
    assert redact("seed phrase is lost") == "seed phrase is lost"
    assert redact('os.environ["PWD"] = os.getcwd()') == 'os.environ["PWD"] = os.getcwd()'


@pytest.mark.parametrize("line,want", [
    ('He said "my wifi password:hunter2". Then left.', 'He said "my wifi password:[redacted]". Then left.'),
    ('Is it "password:hunter2"? yes', 'Is it "password:[redacted]"? yes'),
    ('<input value="password:abc"/>', '<input value="password:[redacted]"/>'),
    ("echo 'password:abc'&& ls", "echo 'password:[redacted]'&& ls"),
])
def test_damage_found_in_the_eleventh_review(line, want):
    assert redact(line) == want


@pytest.mark.parametrize("label", ["pin", "password", "password:", "password for x", "password\n", "Password\nx", "password: old"])
@pytest.mark.parametrize("rest", [" ", "\t", "\n ", "1a", "a.", "**"])
def test_a_long_line_after_a_label_stays_fast(label, rest):
    import time

    start = time.monotonic()
    redact(label + rest * (100_000 // len(rest)))
    assert time.monotonic() - start < 4  # a tenth of a second here


def test_a_very_long_value_goes_whole():
    assert redact("password=" + "ab12" * 1250 + " next") == "password=[redacted] next"
    assert redact("password:" + "ab12" * 1250 + " next") == "password:[redacted] next"


def test_twelfth_review_long_quoted_values_and_quotes_before_symbols():
    out = redact('password="' + "ab12 " * 1000 + '" next')
    assert out == "password=[redacted] next" and redact(out) == out
    out = redact('token="' + "aB3" * 1400 + '" user=bob')
    assert redact(out) == out and "aB3" not in out
    assert redact('password:ab"-cd') == "password:[redacted]"
    assert redact('password:Tr0ub"#3x') == "password:[redacted]"


# Markup around a name or a value. VALUE stands for the secret.
@pytest.mark.parametrize("secret", ["hunter2x9", "correct horse hunter2x9", "*hunter2x9", "#hunter2x9!", "&hunter2x9",
                                    "(hunter2x9", "-hunter2x9", "$hunter2x9", "`a, hunter2x9`", "**ab, hunter2x9**",
                                    "_hunter2x9_", '"ab hunter2x9"', "**`hunter2x9`**"])
@pytest.mark.parametrize("line", [
    "**Password:** VALUE", "**Password**: VALUE", "**Password** : VALUE", "Password: VALUE", "__Password:__ VALUE",
    "__Password__: VALUE", "***Password:*** VALUE", "`Password`: VALUE", "`Password:` VALUE", "~~Password:~~ VALUE",
    "**`Password:`** VALUE", "<b>Password:</b> VALUE", "<b>Password</b>: VALUE",
    '<strong class="a">Password:</strong> VALUE', "<b><i>Password:</i></b> VALUE", "<li><b>Password:</b> VALUE</li>",
    "<td>Password:</td><td>VALUE</td>", "Password: <code>VALUE</code>", "<b>PIN:</b> VALUE<br>ok",
    "- **Password**: VALUE", "* **Password:** VALUE", "> **Password:** VALUE", "1. **Password:** VALUE",
    "- [ ] **Password:** VALUE", "| Password | VALUE |", "| **Password** | VALUE |", "| Password: | VALUE |",
    "| **Password:** | VALUE | old |", "|PIN|VALUE|", "| Wifi password | VALUE |", "| `API key` | VALUE |",
    "| Password (example.com) | VALUE |", "| a | **Password:** VALUE |", "**PIN:** VALUE", "**API key:** VALUE",
    "**API key**: VALUE", "_API key:_ VALUE", "_API key_: VALUE", "API key: VALUE", "**API_KEY:** VALUE",
    "**Access token:** VALUE", "**Secret:** VALUE", "**OTP:** VALUE", "**Passphrase:** VALUE",
    "**Wifi password:** VALUE", "**Wi-Fi pass:** VALUE", "**Door code:** VALUE", "**Password for example.com:** VALUE",
    "**Password** for example.com: VALUE", "**My password is:** VALUE", "My **password** is: VALUE",
    "**Seed phrase:** VALUE", "**Seed phrase**: VALUE", "_Recovery words:_ VALUE",
])
def test_markup_around_a_name_or_a_value(line, secret):
    out = redact(line.replace("VALUE", secret))
    assert "hunter2x9" not in out, out
    assert MARK in out
    assert redact(out) == out


@pytest.mark.parametrize("line,want", [
    ("**Password:** hunter2x9", "**Password:** [redacted]"),
    ("**Password:**hunter2x9", "**Password:**[redacted]"),
    ("**Password: hunter2x9**", "**Password: [redacted]**"),
    ("<li>Password: hunter2x9</li>", "<li>Password: [redacted]</li>"),
    ("*PIN:* 4821", "*PIN:* [redacted]"),
    ("**PIN** 4821", "**PIN** [redacted]"),
    ("Password: `hunter2x9`", "Password: [redacted]"),
    ("My password is **hunter2x9** now", "My password is [redacted] now"),
    ("run `app --token hunter2x9` first", "run `app --token [redacted]` first"),
    ("write `password: correct horse` on it", "write `password: [redacted]` on it"),
    ("**Password: correct horse** (old)", "**Password: [redacted]** (old)"),
    ("run `API_KEY=hunter2x9 app`", "run `API_KEY=[redacted] app`"),
    ("**User:** bob **Password:** hunter2x9 **PIN:** 4821 **Room:** 3",
     "**User:** bob **Password:** [redacted] **PIN:** [redacted] **Room:** 3"),
    ("| Field | Value |\n|---|---|\n| User | bob |\n| Password | correct horse |\n| 3 | Door code | 4821 |",
     "| Field | Value |\n|---|---|\n| User | bob |\n| Password | [redacted] |\n| 3 | Door code | [redacted] |"),
    ("| Password | `ab|hunter2x9` | shared |", "| Password | [redacted] | shared |"),
    ("| Password | hunter2x9 |\n|---|---|\n| User | bob |", "| Password | [redacted] |\n|---|---|\n| User | bob |"),
    ("**Authorization:** Bearer abc123", "**Authorization:** [redacted]"),
    ("**Cookie**: sid=abc123", "**Cookie**: [redacted]"),
])
def test_the_mark_takes_the_place_of_the_value_and_the_markup_stays(line, want):
    assert redact(line) == want
    assert redact(want) == want


@pytest.mark.parametrize("line", [
    "**Password:** change it on Monday",
    "**Password**: required",
    "**Password: required**",
    "**Token:** *bring two*",
    "**Password:**",
    "<b>Password:</b>",
    "**Password:** \n\nnext",
    "Password: ****",
    "**Bus pass:** in my wallet",
    "**Spare key:** blue box in the garage",
    "**Car keys:** in the drawer",
    "**API key:** in the drawer",
    "**Key:** C minor",
    "**Seed phrase:** stored in the safe",
    "**Authorization:** pending from the bank",
    "**Cookie:** chocolate chip",
    "**Signal:** +35699123456",
    "*Author:* Sam",
    "put it in `config.toml` (`API_KEY=`), then restart",
    "token *= 2",
    "cat password | sort",
    "| Key | Action |\n|---|---|\n| Ctrl+S | save |",
    "| Password | Notes |\n|---|---|",
    "| Site | Password | Changed |",
    "| Password | changed in May |",
    "| Bus pass | wallet |",
    "| Password | |",
    "scan_pin_4821.jpg",
])
def test_ordinary_text_with_markup_stays(line):
    assert redact(line) == line


@pytest.mark.parametrize("line,want", [
    ("**Password:[redacted] hunter2x9", "**Password:** [redacted]"),
    ("- **Wifi password:[redacted] correct horse", "- **Wifi password:** [redacted]"),
    ("*PIN:[redacted] 4821", "*PIN:* [redacted]"),
    ("<b>Password:[redacted] hunter2x9", "<b>Password:</b> [redacted]"),
])
def test_what_an_older_redactor_left_half_done_is_finished(line, want):
    assert redact(line) == want
    assert redact(want) == want


# invented, and in two parts: secret scanners take them for real ones
@pytest.mark.parametrize("key", ["sk_li" "ve_51HabcDEF0123456789xyzAB", "sk_te" "st_abcdefghijklmnopqrstuvwx",
                                 "rk_li" "ve_51HabcDEF0123456789xyzAB", "rk_te" "st_51HabcDEF0123456789xyzAB"])
@pytest.mark.parametrize("line", ["stripe listen {} now", "**Stripe:** {}", "https://a.com/?x={}"])
def test_stripe_keys_go(line, key):
    out = redact(line.format(key))
    assert key[-12:] not in out and MARK in out and redact(out) == out


def test_a_name_that_only_looks_like_a_stripe_key_stays():
    line = "pytest -k task_te" "st_internationalisation"
    assert redact(line) == line
    assert redact("printf 'a\\nsk_te" "st_51HabcDEF0123456789xyzAB'") == "printf 'a\\n[redacted]'"


# secret words in what is left: hunter, 4821, 482159
LEFT = ("hunter", "4821", "monkey", "horse")


@pytest.mark.parametrize("line", [
    "passwords: hunter2x", "pw: hunter2x", "pwd: hunter2x", "Passwort: hunter2x", "Passwort ist hunter2x", "alarm code: 4821",
    "password hunter2x", "wifi password hunter2x thanks", "my password's hunter2x", "my password’s hunter2x.",
    "door code 4821", "the alarm code is 4821", "OTP 482159", "Your OTP is 482159", "otp code: 482159",
    "the PIN for my card is 4821", "The PIN for **my card** is 4821", "the password of the wifi at home is hunter2x",
    "the password for my old laptop at work is now hunter2x", "password is now hunter2x", "I changed the password to hunter2x",
    "password: changed to hunter2x", "Password for the wifi at home: correct horse hunter2x", "**Password** hunter2x",
    "Password\nhunter2x", "Password:\nhunter2x", "**Password:**\n\nhunter2x", "## Wifi password\n\nhunter2x",
    "Username:\nsam\nPassword:\nhunter2x\n", "PIN:\n4821", "API key\nabc123def456", "password: old horse battery hunter2x",
    "password: old horse battery staple hunter", "password: new york hunter2x rain", "password: new york 1987 hunter",
    "password: the purple monkey hunter", "pw: correct horse hunter", "password hunter!2x", 'password "hunter2x"',
    "password: my dog hunter2x", "Password\thunter2x", "my pin's 4821",
])
def test_a_password_after_other_labels_in_a_sentence_or_on_the_next_line_goes(line):
    out = redact(line)
    assert MARK in out and not any(w in out for w in LEFT), out
    assert redact(out) == out


@pytest.mark.parametrize("line", [
    "I forgot my password again!", "the password manager is Bitwarden", "Change the password for the wifi at 18:00",
    "password reset for room B204 at 9", "Reset the password 2026-12-14", "The password page shows error E1234",
    "password 1Password", "my password's length is fine", "the password's strong", "grep password notes.txt",
    "the door code is on the fridge", "promo code 4821", "code: 4821", "discount code 482159", "the code of conduct 2026",
    "Password: in the drawer at home", "Password: change it on Monday", "Password: ask Sam tomorrow morning",
    "Password: the same as always", "Password: the one Sam knows", "Password: new one next week",
    "Password: old one still works", "Token: the blue card", "Password: my usual one with a star", "pwd: /home/sam",
    "pwd: too many arguments", "pwd: invalid", "No passwords: only the owner signs in", "pw = getpass2()",
    "passwords: 3 weak, 2 old", "Rent pw: 250", "{pwd: cwd}", "password protected", "password 24hrs",
    "Password\nForgot it? Click here", "Password\nsam@example.com", "Forgot password\n24/7 support",
    "password:\n  secretKeyRef:\n    name: db", "Change password\n2026-12-14", "I sent the password to sam99",
    "set up a password to use on iphone15", "password sam@example.com", "password https://a.example/x2", "WPA2 password WPA3",
    "the lock code runs 2 times", "msg SG.internal.module", "pypi-publish-Action-2 in ci", "Passport 1234567",
])
def test_ordinary_sentences_about_passwords_stay(line):
    assert redact(line) == line

@pytest.mark.parametrize("text", [
    "passwords: a1b2c3d4, x9y8z7w6", "Passwords: a1b2c3d4; x9y8z7w6", "passwords: a1b2c3d4 and x9y8z7w6",
    "passwords: a1b2c3d4 / x9y8z7w6", "passwords: a1b2c3d4, x9y8z7w6, and q5w6e7r8",
    "passwords: sunshine, x9y8z7w6 or q5w6e7r8", "passwords: a1b2c3d4, sunny, x9y8z7w6",
    "passwords a1b2c3d4 and x9y8z7w6", "my passwords are a1b2c3d4 and x9y8z7w6.",
    "the passwords for the wifi are a1b2c3d4, x9y8z7w6", "password: a1b2c3d4, x9y8z7w6",
    "password: a1b2c3d4; x9y8z7w6", "password a1b2c3d4 and x9y8z7w6", "password a1b2c3d4, x9y8z7w6 or q5w6e7r8",
    "my password is a1b2c3d4 or x9y8z7w6", "my password's a1b2c3d4 / x9y8z7w6",
    "passwords: bank a1b2c3d4, shop x9y8z7w6", "passwords: bank: a1b2c3d4, shop: x9y8z7w6",
    "passwords: correct horse battery staple a1b2c3d4, x9y8z7w6", "**Passwords:** a1b2c3d4, x9y8z7w6",
    "**Passwords:** `a1b2c3d4`, `x9y8z7w6`", '"passwords": ["a1b2c3d4", "x9y8z7w6"]',
    "passwords: [a1b2c3d4, x9y8z7w6]", "passwords=a1b2c3d4, x9y8z7w6", "PINs: 4821, 5930", "PINs 4821 and 5930",
    "PIN 4821/5930", "PIN: 4821, 5930", "the PIN for my card is 4821 or 5930", "PINs: bank 4821, shop 5930",
    "door codes: 4821, 5930", "door codes 4821 / 5930", "door code 4821 and 5930", "Codes: 4821, 5930; 6042",
    "my codes: 4821 and 5930", "backup codes: 1234-5678, 8765-4321", "recovery codes: ab12-cd34 ef56-gh78",
    "API keys: abc123def456, x9y8z7w6v5", "Passwords:\n- a1b2c3d4\n- x9y8z7w6\n- q5w6e7r8",
    "Passwords:\n* bank: a1b2c3d4\n* shop x9y8z7w6\n* old one\n* q5w6e7r8",
    "## Passwords\n\n1. a1b2c3d4\n2. x9y8z7w6", "Passwords:\r\n- a1b2c3d4\r\n- x9y8z7w6\r\n",
    "Passwords:\na1b2c3d4\nx9y8z7w6", "Password:\n- a1b2c3d4\n- x9y8z7w6",
    "**Passwords:**\n- `a1b2c3d4`\n\n- `x9y8z7w6`", "Door codes:\n- front 4821\n- back 5930", "PINs:\n- 4821\n- 5930",
    "Backup codes\n1234-5678\n8765-4321", "passwords a1b2c3d4 and x9y8z7w6 are old",
    "PIN 4821 and 5930 for the other card", '{"passwords":["a1b2c3d4","x9y8z7w6"]}',
    '{"passwords":{"bank":"a1b2c3d4","shop":"x9y8z7w6"}}',
])
def test_every_password_in_a_list_goes(text):
    out = redact(text)
    left = ("a1b2", "x9y8", "q5w6", "4821", "5930", "6042", "1234", "8765", "ab12", "ef56", "abc123", "horse")
    assert not any(w in out for w in left), out
    assert redact(out) == out


@pytest.mark.parametrize("text", [
    "passwords: 3 weak, 2 reused", "passwords: 12 strong, 3 weak and 2 reused",
    "Two passwords are weak, see locker B204", "the passwords are in Bitwarden, room B204",
    "passwords, tokens and keys", "my passwords and 2 cards", "Promo codes: SAVE2026X, WELCOME15",
    "Error codes: 4041, 5003", "postal codes 1234, 5678", "codes 4821 and 5930 are products",
    "the codes: see page 12", "Tokens: 120000 in, 340000 out", "PINs: GPIO21, GPIO22", "Pins: 4, 5 and 6",
    "Passwords:\n- change them by 2026-12-14\n- never share one\n- 12 characters",
    "Passwords:\nThey were changed in room B204.\n- B2045", "I changed all of my passwords today\nB2B2025",
    "Passwords must have:\n- 1 digit\n- 12x3 signs", "passwords are kept 90 days, then changed",
    "API keys: one each for dev, prod", "door codes: ask Sam, he has 2",
])
def test_ordinary_lists_after_such_a_label_stay(text):
    assert redact(text) == text


@pytest.mark.parametrize("text,want", [
    ("passwords: hunter2, 3 weak ones and hunter3", "passwords: [redacted], 3 weak ones and [redacted]"),
    ('{"password":"hunter2","id":"a1b2c3","n":5432}', '{"password":[redacted],"id":"a1b2c3","n":5432}'),
    ("password=hunter2, id=a1b2c3, user=sam81", "password=[redacted], id=a1b2c3, user=sam81"),
    ("PIN: 4821, 12 May 2026", "PIN: [redacted], 12 May 2026"),
    ("Password: hunter2, room B204", "Password: [redacted], room B204"),
    ("door code 4821, flat 1203", "door code [redacted], flat 1203"),
    ("Passwords:\n- wifi: hunter2\n\nShopping:\n- B2045", "Passwords:\n- wifi: [redacted]\n\nShopping:\n- B2045"),
    ("Passwords:\n- hunter2\nShopping:\n- B2045", "Passwords:\n- [redacted]\nShopping:\n- B2045"),
])
def test_what_follows_a_password_and_is_none_stays(text, want):
    assert redact(text) == want
    assert redact(want) == want


@pytest.mark.parametrize("table", [
    "| Site | Password |\n|---|---|\n| shop.example | hunter |\n| Bank | hunter2x |",
    "| Site | Password | Changed |\n|:--|--|--:|\n| a | hunter2x | May |",
    "Site | Password\n--- | ---\na | hunter2x",
    "> | Site | **Password** |\n> |---|---|\n> | a | `hunter2x` |",
    "| Site | Password |\r\n|---|---|\r\n| a | hunter2x |\r\n",
    "| Door | Door code |\n|---|---|\n| front | 4821 |",
    "| Card | PIN |\n|---|---|\n| blue | 4821 |",
    "| Service | API key |\n|---|---|\n| a | abc4821def |",
    "| Site | Password |\n|---|---|\n| a | correct horse battery hunter |",
    "| Site | Password |\n|---|---|\n| a | old horse battery hunter |",
    "<td>Password</td><td>hunter2x</td>",
    "<tr>\n<td>Password</td>\n<td>hunter</td>\n</tr>",
    "<table><tr><th>Site</th><th>Password</th></tr><tr><td>a</td><td>hunter2x</td></tr><tr><td>b</td><td>hunter</td></tr></table>",
    "<table><tr><td>Site</td><td>Password</td></tr><tr><td>a</td><td><b>hunter2x</b></td></tr></table>",
    "<tr><th>PIN</th><td>4821</td></tr>",
    "<tr><td>User</td><td>sam</td><td>Password</td><td>hunter2x</td></tr>",
])
def test_a_column_of_passwords_and_the_cell_after_a_name_go(table):
    out = redact(table)
    assert MARK in out and not any(w in out for w in LEFT), out
    assert redact(out) == out


@pytest.mark.parametrize("table", [
    "| Site | Password | 2FA |\n|---|---|---|\n| Bank | strong | yes |\n| Shop | in Bitwarden | no |",
    "| Key | Action |\n|---|---|\n| Ctrl+S | save |",
    "| Token | Price |\n|---|---|\n| BTC2x | 40000 |",
    "| Token | Meaning |\n|---|---|\n| identifier | a name |\n| number | 12 |",
    "| Signal | Pin |\n|---|---|\n| SDA | GPIO21 |\n| SCL | 22 |\n| INT | A5 |",
    "| Test | Pass | Fail |\n|---|---|---|\n| login2 | 12 | 3 |",
    "| Secret | Used by |\n|---|---|\n| my_token_name | release |",
    "| App | Password | Fingerprint |\n|---|---|---|\n| A | ✓ | ✗ |\n| B | optional | - |",
    "| Rule | Password |\n|---|---|\n| Length | 8 characters |\n| Age | at least 90 days |\n| Min | Minimum 12 |\n| Last | 2026-12-14 |",
    "| Site | Password? |\n|---|---|\n| a | needed |",
    "| Signature | Date |\n|---|---|\n| Sam Borg | 2026-12-14 |",
    "| Promo code | Off |\n|---|---|\n| SAVE2026X | 10% |",
    "| Site | Password |\n|---|---|\n| a | |\n| b | - |\n| c | [[vault]] |",
    "| Name | Passport |\n|---|---|\n| Sam | 1234567 |",
    "| Password | |",
    "<td>Password</td><td>change in May</td>",
    "<table><tr><th>Token</th><th>Count</th></tr><tr><td>word</td><td>12</td></tr></table>",
    "<table><tr><td>Name</td><td>Sam</td></tr><tr><td>Token</td><td>Transformer</td></tr></table>",
    "<tr><td>Site</td><td>Password</td><td>Changed</td></tr>",
    "<tr><td>Forgot your password?</td><td>Click2here</td></tr>",
])
def test_ordinary_tables_stay(table):
    assert redact(table) == table


@pytest.mark.parametrize("line,want", [
    ("| Site | Password | Changed |\n|---|---|---|\n| Bank | hunter2x | May |\n| Shop | in the safe | June |\n\nafter",
     "| Site | Password | Changed |\n|---|---|---|\n| Bank | [redacted] | May |\n| Shop | in the safe | June |\n\nafter"),
    ("| Site | Password |\n|---|---|\n| a | hunter2x |\n\n| Site | Visits |\n|---|---|\n| a | 4821 |",
     "| Site | Password |\n|---|---|\n| a | [redacted] |\n\n| Site | Visits |\n|---|---|\n| a | 4821 |"),
    ("<table><tr><td>User</td><td>sam</td></tr><tr><td>Password</td><td> hunter2x </td></tr><tr><td>Room</td><td>3</td></tr></table>",
     "<table><tr><td>User</td><td>sam</td></tr><tr><td>Password</td><td> [redacted] </td></tr><tr><td>Room</td><td>3</td></tr></table>"),
    ("<table><tr><td>Password</td><td>hunter2x</td></tr><tr><td>User</td><td>sam</td></tr></table>",
     "<table><tr><td>Password</td><td>[redacted]</td></tr><tr><td>User</td><td>sam</td></tr></table>"),
])
def test_only_the_password_goes_from_a_table(line, want):
    assert redact(line) == want
    assert redact(want) == want


# invented, and in two parts: secret scanners take them for real ones
@pytest.mark.parametrize("key", ["SG" ".abcDEF0123456789ghiJKL." + "aB3dE5fG7hI9" * 4, "py" "pi-AgEIcHlwaS5vcmcCJDEyMzQ1Njc4",
                                 "wh" "sec_abcDEF0123456789+/ghiJKL=",
                                 "AGE-SECRET-" "KEY-1" + "QPZRY9X8GF2TVDW0" * 3])
@pytest.mark.parametrize("line", ["use {} now", "**Key:** {}", "https://a.example/?x={}"])
def test_keys_of_more_services_go(line, key):
    out = redact(line.format(key))
    assert key[-8:] not in out and MARK in out and redact(out) == out


@pytest.mark.parametrize("end", ["\n-----END PGP PRIVATE KEY " "BLOCK-----\nbye", ""])
def test_a_pgp_private_key_goes_whole(end):
    block = "-----BEGIN PGP PRIVATE KEY " "BLOCK-----\n\nlQOYBGabcd\nEFgh/ijkl\n=mnop"
    assert redact("hi\n" + block + end) == "hi\n[redacted]" + ("\nbye" if end else "")
    public = block.replace("PRIVATE", "PUBLIC")
    assert redact(public) == public


@pytest.mark.parametrize("piece", [
    "**Password:** x ", "**password", "password:*", "password: *x ", "password:`x ", "<b>password", "password</b>",
    "*", "_a", "*a ", "`", "<b ", "</b>", "password: <b>", "api key: ", "password is ", "pin**", "**a:[redacted] ",
    "|", "|`", "\\", "| password ", "| password | x ", "\n| password | x", "\n|", "password: x **a", "token*",
    "password: &1", "sk_te" "st_", "sk_te" "st_a", "-----BEGIN PRIVATE KEY " "BLOCK-----", "-----BEGIN ",
    "password for a ", "password's ", "password: old a ", "password\n", "pin for a ", "password a.a.", "pypi-", "whsec_",
    "\n| a | password |\n|---|---|\n| b | x1y2 |", "\n|-|", "<tr><td>password", "<td>password</td><td>x1y2</td>",
    "passwords: x1y2, ", "passwords ", "password: x1y2, ", "passwords:\n- x1y2\n", "api keys: ", "codes: 4821/", "x1y2 and ",
])
def test_long_lines_with_markup_stay_fast(piece):
    import time

    start = time.monotonic()
    redact(piece * (200_000 // len(piece)))
    assert time.monotonic() - start < 4  # half a second here, more on a busy build machine, minutes when it goes wrong
