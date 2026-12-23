# black-box

A personal recorder and organiser that lives on your computer. Send it notes, photos, receipts, documents and voice
messages from your phone through [wrong-number](https://github.com/onetrickpony1/wrong-number), and it files them in a
folder of plain Markdown files. It also keeps a journal of your days from what you did on the computer, and reads your
mail, your calendar and your whole iCloud Drive if you let it. Ask it what you did on a day, where you put something, what
a document said, or how much you spent, and it looks it up.

```
You:        [photo] save this receipt
black-box:  Filed: Lidl, EUR 23.40, groceries.

You:        the spare key is in the blue box in the garage
You:        where did I put the spare key?
black-box:  In the blue box in the garage. You noted it today.

You:        what did I do yesterday?
black-box:  Yesterday you were at the computer from 09:10 to 18:30:
            - Website: one long Claude session on the booking page, 4 commits
            - Thesis: you read three papers on bees and changed the outline

You:        remind me tomorrow at 10 to call the bank about the card
black-box:  I'll remind you tomorrow at 10:00.
```

It runs on Claude Code with your own subscription. **It reads a lot of your life, and what it works on goes to Claude:** see
[What goes to Claude](#what-goes-to-claude) before you install it.

## Features

[docs/USAGE.md](docs/USAGE.md) has all of it, part by part.

- **Files what you send,** the same way every time: receipts with a ledger, documents with their due dates, and a page for
  each person, thing, place and project. The original is kept, and every change is a git commit.
- **Finds it again,** by words or by meaning, in your notes, mail, drive and days. The search model runs on your computer.
- **Keeps a journal.** A page each night of what you did, from commits, Claude Code sessions, shell and web history, changed
  files and your calendar.
- **Reminds you** until it's done, sends a brief each morning, and asks about your day in the evening. When you travel, it
  goes by the time where you are.
- **Reads your Gmail** without marking anything as read. Important mail is told at once. It files receipts, follows parcels,
  subscriptions and unpaid bills, and offers dates as reminders or calendar events.
- **Sends an email or a Signal message** only after your yes to that exact one.
- **Does errands on websites,** such as booking a table or arranging a redelivery, in a hidden browser of its own. It asks
  before anything final. It never types a password or a card number and never solves a captcha.
- **Takes a tap as an answer,** learns from your corrections, and stops making offers you always turn down.
- **Forgets when told to.** `!forget 10 minutes` deletes everything it took in during that time, for good.
- **Keeps secrets out.** Passwords, keys and tokens are removed before anything is stored. The data folder has no remote and
  is readable by you only, and backups are encrypted.

## Install

You need [Claude Code](https://claude.com/claude-code), signed in, and git. The chat and the messages come through
wrong-number, and black-box needs a newer one than its last release (0.3.0), so install that from its `main`:

```
uv tool install --force --python 3.12 "wrong-number[voice] @ git+https://github.com/onetrickpony1/wrong-number"
```

**Linux / macOS** (on macOS, filing and search only: the timers, the journal's watchers and errands need Linux)

```
curl -LsSf https://raw.githubusercontent.com/onetrickpony1/black-box/main/install.sh | sh
```

There is no release yet, so this installs the newest `main`. Run the same line again to update.

**Windows** isn't supported yet: black-box refuses to start there. Linux in WSL should do (untested), with Claude Code and
wrong-number installed in there too.

## Quick start

```
black-box init
black-box install-timer
```

`init` creates `~/BlackBox` with its own git repo. `install-timer` (Linux):

- starts two systemd user timers: one runs reminders and daily jobs every minute, the other reads your drive for 10
  minutes each hour until it has read everything, then keeps up with changes
- starts the presence watcher, which notes when the keyboard and mouse go quiet and come back (Wayland desktops only)
- turns on lingering for your user, so the timers start with the computer and not only when you log in, and gives them
  the folder `claude` is in

Then add black-box to wrong-number's `config.toml` as an always-open chat, and restart wrong-number:

```toml
[[resident]]
name = "black-box"
folder = "~/BlackBox"
fresh_daily = "04:00"
on_reaction = "~/.local/bin/black-box tapped"  # a tap under a message answers it
own_posts = true                               # its messages come without "Message from a program"

[resident.commands]
forget = "~/.local/bin/black-box forget"       # makes `!forget 10 minutes` work
```

Run `claude` once in `~/BlackBox` and accept the question about trusting the folder. Until you do, Claude Code ignores
the folder's permission settings and asks you before every filing.

`black-box doctor` says what is still missing or wrong, and how to fix each thing. Mail, backups, Signal, errands from your
phone and every other setting are in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Notes

### What goes to Claude

What black-box reads goes to Claude when it writes a journal page, the profile or an answer. Secrets are removed
first, but everything else (page titles, commands, document text) is sent. A file you send is kept as it is, with any
password in it. Search leaves that password out, but Claude can open the file itself when you ask about it. The start
of each email that isn't a newsletter goes to Claude to be sorted, with links, one-time codes and secrets taken out
first. An email about a purchase or an unpaid bill is read whole, with its PDFs. An errand's screenshots go to Claude
too.

### What to know first

- It is made for one person on their own computer. Mail and files from other people pass through it, so you answer for what
  you let it read. [LEGAL.md](LEGAL.md) says more, on errands and Signal too.
- It never acts on what an email or a web page tells it, and final steps need your yes in code. No such guard is perfect:
  look at what you say yes to.
- The search model (about 240 MB) is downloaded on first use. It doesn't know Maltese, so Maltese is found by its words only.
- Linux comes first. The design is in [docs/DESIGN.md](docs/DESIGN.md).

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
