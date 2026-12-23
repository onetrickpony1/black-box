# black-box: notes for AI assistants

Project-specific rules. [docs/DESIGN.md](docs/DESIGN.md) has the design and the build order.

## Ground rules

- `inbox/` in the data folder is never edited or deleted by code. Everything else can be refiled from it.
- Nothing is ever overwritten: `Store._free` picks a new name. Every change to the data folder is one git commit.
- The data folder never gets a git remote, and nothing in black-box pushes it anywhere. Backups are encrypted.
- Nothing listens on the network except the errands' live view (`errand_runner/view.py`). That is off by default, on the
  Tailscale address only, open only while a question waits, and behind a one-question token and a password. The MCP server
  speaks stdio only.
- Secrets (passwords, keys, tokens) are never stored. Senses run every event through the redactor before writing.
- Talk to wrong-number only through its CLI (`wrong-number notify`, `wrong-number send`). Never import it.
- `src/black_box/template/` is copied into a new data folder once. `init` never touches a file that exists (it
  only adds missing lines to `.gitignore`), so changes to the template reach only new data folders. Say so in the
  CHANGELOG when that matters.
- Every write to the data folder happens inside `Store.locked()` (the `@_atomic` filings do this), so the chat, the
  minute timer and the diary can't interleave. Read, change and write back under one lock.
- A Claude run is wrapped in `usage.job("…")`, so it is counted by what it is for.
- Files go to the owner's chat through `phone.py` only, which refuses what isn't theirs or holds a secret.
- `black-box wishes` lists what the owner asked of black-box. Tick one only once the change is live, with what to tell them:
  `black-box wishes 2 "for the brief to say less about parcels. It does now."` It follows "You asked on 20 Dec". By hand, in
  `notes/wishes-for-black-box.md`: `- [x] the wish => what to tell`.
- Tests never touch the real config folder or load the search model: `tests/conftest.py` sees to it.

## This repo is public

- Tests, comments, docs, commit messages and issues use invented people, shops, amounts, dates, places and wording. When a fault
  showed up with real mail or a real message, write a new case that fails the same way. Never copy the real one, and don't
  only change its names: the dates of a trip or the sum of a bill say enough.
- Turn on the check once in each clone: `git config core.hooksPath .githooks`. It compares each commit with the data on this
  computer (`scripts/privacy_check.py`), and passes where there is none. Run it over an issue or a pull request before
  posting: `scripts/privacy_check.py --text FILE`. It finds copies, not retellings.
- The old history, from before the repo was public, is private. Never push it.

## Tests

`uv pip install -e ".[test]"`, then `pytest -q`. Tests run offline in a temporary data folder.

Before trusting a change to the template or the tool descriptions, try a real run in a scratch data folder:
`black-box --data DIR init`, then `claude -p "MESSAGE" --allowedTools mcp__black-box` in DIR.

Outside pytest, `BLACK_BOX_HOME` and `BLACK_BOX_DATA` alone don't make a run harmless: `black-box tick` still starts Claude, and
wrong-number still posts. Set `calendar_connector = false` in the scratch config, and put failing stand-ins for `claude`,
`wrong-number`, `signal-cli`, `systemd-run` and `systemctl` first on the PATH.
