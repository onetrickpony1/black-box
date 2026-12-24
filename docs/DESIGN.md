# black-box: design

black-box is a personal recorder and organiser that lives on your PC. You send it notes, photos, receipts, files and
voice messages from your phone, and it files them. It also reads what you do on the computer. You can then ask it
things like "what did I do last Tuesday?", "show me the Lidl receipt from November" or "where did I put the spare
key?".

It is not a new chat app. You talk to it through [wrong-number](https://github.com/onetrickpony1/wrong-number), in
one chat that is always open.

```
You:        [photo] save this receipt
black-box:  Filed: Lidl, €23.40, groceries, 12 Dec.

You:        [photo] what am I looking at?
black-box:  A Bosch PSB 1800 drill's rating plate. Serial 3 603 ... I've kept the photo in things/.

You:        what did I do last tuesday?
black-box:  Tue 8 Dec: worked on the website (5 commits), a Claude session on the booking page, bought
            groceries at Lidl (€23.40), watched two videos on beekeeping.
```

## Decisions

- **Name:** black-box. It is named after the flight recorder: it records everything and can tell you what happened.
- **Sources:** everything on the PC, each of them optional.
- **Storage:** `~/BlackBox` on this PC only, not synced to iCloud. It holds Markdown files plus a SQLite index, in a
  local git repo with no remote.
- **Voice:** none of its own. It is plain Claude doing an organiser's job, brief and factual.
- **Transport:** wrong-number, through its CLI only. black-box never imports wrong-number code.

## The three parts

| Part | Where | What it holds |
|---|---|---|
| wrong-number | its own public repo | One generic new feature: resident chats. No black-box code. |
| black-box | this repo | The MCP server, senses, the diarist, reminders, backup, the `~/BlackBox` template. |
| your data | `~/BlackBox`, local git repo, no remote | Everything black-box has filed or recorded. |

Code and data never mix. The data repo has no remote, so it can't be pushed anywhere by accident.

## 1. wrong-number: resident chats

This is a small, generic feature that other wrong-number users could also use ("a chat that's always open in my
notes folder"). In `config.toml`:

```toml
[[resident]]
name = "black-box"
folder = "~/BlackBox"
fresh_daily = "04:00"     # optional: start a new session each day at this time
```

- The chat is created at startup if it is missing, and reopened if you close it.
- It is exempt from `idle_minutes`, `max_running` and the 3-day close.
- With `fresh_daily`, it starts a new Claude session each day. A chat that never closes would otherwise fill its
  context and slow down. black-box's memory is the files in `~/BlackBox`, not the conversation, so nothing is lost.
- Old config files keep working. With no `[[resident]]` section, nothing changes.

**What black-box posts there by itself.** Those messages go straight to the chat app, so the chat's Claude doesn't see
them. `posted.py` notes each one that got through in `posted.jsonl` in the config folder, for a week, and a
`UserPromptSubmit` hook in the data folder's `.claude/settings.json` runs `black-box posted`, whose output Claude Code
adds to the owner's message. Each conversation gets each message once, and a new one starts with the last day's. The
hook can never hold a message back: it always exits with 0. `init` adds it to a new data folder,
`black-box posted --install` to an older one, and `doctor` says when it is missing. Its command has the folder's full path,
as the server in `.mcp.json` has: once the folder is moved `doctor` says so, and `posted --install` puts both right. A message whose reminder is done, whose
bill is settled or whose question is answered says so after the line, and an open reminder's line has its id.

**What else comes with a message.** The same hook adds what the owner's message is about, so the chat needn't look for it
or answer without it (`context.py`): up to three notes from `people/`, `projects/`, `things/` and `places/` (and the lines
of `me.md` about people and projects) whose title, other name or a name written in them is in the message, about 900
characters in all, the lines that share most with the message first. It goes by names only, never by ordinary words: a
note that doesn't fit costs more than one that is missing, as the chat can still search. The date and time where the owner is
come with every message, since "in an hour" and "tonight" need them and the computer's clock is wrong for an owner who is
away. At the first message of a
conversation, and of each day in one that goes on, it adds `rules.md`, the start of `me.md` with its corrections, and
where the owner is and when they land at home again. Files that wrong-number saved for the message are kept in the inbox
right there, with their caption; `keep` never keeps the same file or words twice. A recording isn't, since its words are in
the message and anything in the inbox after 20:00 counts as an answer to the check-in. Every part that fails is left out.

**The chat's tools.** `.mcp.json` has `"alwaysLoad": true`, so Claude Code puts all of them in the prompt. Without it, it
looks each one up first: measured on the same four questions, twice, 10 s against 13 to 14 s in all.
`black-box posted --install` adds it to an older folder.

**What the chat can't change.** A wish about black-box itself goes in `notes/wishes-for-black-box.md` with `pass_on`. How
the chat should answer or file goes in `rules.md`, which it is given each time.

**Ticking off a reminder.** Which reminder "I set up 2FA" is about is the chat's guess, so `said.py` checks it before one
is finished, cancelled or only loses words (a correction isn't checked). It looks at the owner's messages the hook above
really saw, with what the chat said just before each (`said.json` in the config folder: the last 20, for a week at most,
secrets taken out). One must name what the reminder is `about` or a name written in it, answer the one just posted (by its number, when several
went out together), say yes to a question about it, or pick it out of the ones a question named.

A bare yes goes by what the chat had asked. It counts when that question names the reminder, or is about closing or changing
one ("Shall I cancel the old one?") and has a word that only this reminder has. When the question names none, it goes by the
owner's own message of the half hour before, if that is about this reminder and no other. It never picks between several
that a question offered ("this one or that one?"), and a reminder the chat set after the message can't be the one meant.

Otherwise nothing changes, and the tool gives the chat the question to ask ("Is this one done: ...?"). The next message is
the answer to it, a bare yes too, unless it says it is another one. A misquote by the chat never costs the owner a question: their newest message is always tried too. The words are kept with the reminder and said in the next message about the same thing,
or in the next morning's brief, and `reopen_reminder` undoes it.

## 2. The data folder: `~/BlackBox`

```
~/BlackBox/
  AGENTS.md         how to file things here (from black-box's template, yours to edit)
  rules.md          filing rules learned from your corrections ("Bolt receipts are work")
  inbox/            everything as it arrived, timestamped, never edited
    2026/12/12/
      211503-photo.jpg
      211503-message.md
  journal/          one page per day, written by the diarist
    2026/12/2026-12-12.md
  receipts/         2026/12/2026-12-12-lidl-23.40.jpg, plus receipts.csv (the ledger)
  docs/             bills, ID, insurance, contracts, each with a front-matter expiry or due date
  people/           one page per person: birthdays, sizes, gift ideas, what they said
  things/           what you own and where it is: serials, warranties, locations
  places/           places you go or mention
  projects/         notes on your projects, linked to their repos
  notes/            anything else worth keeping
  me.md             who you are: work, projects, people, routines, likes, kept up to date (see Knowing you)
  lists/            shopping.md, todo.md, watch.md, read.md
  senses/           raw daily extracts from each source, e.g. senses/git/2026-12-12.jsonl
  mail/             one line per email, by day (see Mail)
  errands/          one folder per errand, git-ignored (see Errands on websites)
  facts.md          dated facts ("the spare key is in the blue box")
  *.json            what black-box keeps count of: reminders, schedule, parcels, subscriptions, bills, plans, hours...
  timeline.html     every journal day on one page (rebuilt each night, git-ignored)
  .index.db         SQLite: full-text search and embeddings (rebuildable, git-ignored)
  .drive.db         the drive's catalogue and the text of its documents (rebuildable, git-ignored)
```

- **The inbox is never rewritten.** Every filed note links back to its original, so black-box can reorganise
  everything later when its filing scheme changes.
- **What was sent as a file stays as it was sent,** a password in it too. The index leaves secrets out of what it takes from
  any file (`Index._add`), so `search` and `day` don't show them. Titles and notes are redacted before they are written.
- **Plain Markdown with front matter.** You can open the folder in Obsidian and browse it without black-box.
- **Each filing is a git commit.** "Undo that" is a revert, and nothing is ever lost. Your own git settings (an ignore file,
  signing, hooks) don't count in the data folder: every git command there goes through `Store._git`, which sets them aside.
- **`.index.db` and `.drive.db` can always be made again,** so they are not committed. One damaged by a power cut is started
  afresh by itself, since the chat would otherwise have no tools at all.
- **State files are written whole:** to a copy beside them that then takes their place (`config.write_whole`), so a crash
  halfway leaves the old one. A file that several processes change is changed under a lock.
- Files are owner-only (`0600`, folders `0700`): every command sets the umask, a copied file gets `0600` whatever it had,
  and `init` closes a folder that was there already.

## 3. The MCP server: `black-box mcp`

The Claude session in the resident chat uses this server, and so can any other Claude session on the PC. Claude
decides what something is. Tested code decides where it goes, how it is named, what the ledger row looks like and
how the index is updated. That keeps the filing consistent after months of use, which prompt rules alone don't.

| Tool | Does |
|---|---|
| `keep(paths, text)` | Copies raw items into `inbox/`, once. Files that come with a message are kept by the hook already. |
| `file_note(kind, title, body, links, date)` | Writes or appends a note to `people/`, `things/`, `places/` or `projects/`. |
| `list_items(name, add, done, remove)` | Lists with one line for each thing; returns what is left. |
| `file_receipt(merchant, date, total, image, currency, category, vat, warranty_until, note, again, return_by)` | Files the image, if there is one, and adds a ledger row. `return_by` is the last day to take things back, `warranty_until` a guarantee. |
| `file_doc(path, kind, title, due, expires, note, again)` | Files a bill or document with its due or expiry date, which the brief and `due_soon(days)` mention. The same file isn't filed twice unless `again` says it puts the first one right. `due_soon` starts with unpaid bills, overdue first. |
| `remember(fact, about, date)` | Stores a dated fact ("the spare key is in the blue box in the garage"). |
| `search(query, since, until, kinds, limit)` / `find_file(name)` | Full-text plus semantic search, with paths and snippets (see Search); files on the drive by name. |
| `day(date)` / `write_journal(date)` | Everything for one day; `day` says when the journal page is missing, and `write_journal` builds it and gives the page back. |
| `calendar_events(start, end, words, question, fresh)` | The calendar, from `calendar_ics` or the connector: all calendars but those left out. Answered at once from a copy of the last two weeks and the coming year (see The calendar, kept). |
| `plan(title, start, end, where, change, off, calendar_tool)` | A plan for the owner's calendar. Checks clashes and trips and hands back exactly what to give the Google Calendar tool: own calendar, no guests, no notices. `change` moves one or takes it off. `calendar_tool=false` makes it a reminder. |
| `set_hours(...)` / `log_hours(hours, what, day, assignment, same, more, job, said)` / `hours_done(job, since, until, sheet)` | The hours of a job: its settings, a day's hours, and how it stands or the sheet to sign. |
| `skip_event(title, day, undo)` | Leaves an event the owner says they don't have out of the brief, the trip checks and the journal. The calendar isn't changed. |
| `leave_out(what, calendar, every, undo)` | Stops black-box bringing something up by itself: a date, warranty, return, parcel, subscription or any other line of the brief, or a whole calendar that is someone else's. |
| `remind(when, text, repeat, until_done, about)` / `reminders()` / `change_reminder(id, when, text, said)` / `finish_reminder(id, said)` / `cancel_reminder(id, said)` / `reopen_reminder(id)` | Schedules a message back to you through `wrong-number notify`. One for something to do is asked again at the same time each day (never at night), for a week, then weekly, until it is finished or cancelled. |
| `refile(path, kind, title)` / `recategorise(path, category)` / `forget(path, words, undo)` | Moves (links to it follow), recategorises or deletes a filing, or the lines in it with those words. `undo` brings back what `forget` last deleted from that path. |
| `pass_on(wish)` | Notes a complaint or wish about black-box itself, for whoever builds it. |
| `add_rule(rule)` / `drop_rule(words, mail)` | Adds a rule for filing or answering to `rules.md` after a correction, or takes one out of `rules.md` or `mail_rules.md`. |
| `correct_profile(correction)` | Adds a line under Corrections in `me.md`. |
| `spend(since, until, by)` | Totals from the ledger, by category or merchant, refunds taken off and only the owner's own share. |
| `recent_mail(days, account, important_only)` / `add_mail_rule(rule)` | The last few days of mail (who, the subject, a summary, its facts), and a rule for sorting it ("mail from the gym is never important"), kept in `mail_rules.md`. |
| `search_gmail(query, account)` | Gmail's own search over the whole mailbox, live and read-only, for what the records haven't got. |
| `read_email(mail_id)` | Fetches one email in full again, read-only: its whole text (links as site names, secrets redacted, codes taken out of sign-in mail only) and its attachments' names. For details the summary hasn't got; nothing is kept. |
| `draft_reply(mail_id, instructions)` | Fetches one email and its thread again, read-only, cleaned like everything sent to Claude, so the chat can write a reply. |
| `send_email(text, mail_id, to, subject, account)` | An email from the owner's own Gmail address, posted whole in the chat and sent after their yes: an answer in its thread (`mail_id`), or a new one. |
| `suggestions()` / `answer_suggestion(id, yes, have_calendar)` | What black-box offered to do (a reminder before a deadline, an event for the calendar), and the owner's yes or no. |
| `mail_receipts(days, everything)` / `file_mail_receipt(key, total, currency, merchant)` | What became of the emails about purchases, and filing one that was left out, when the owner says so. |
| `message_person(to, text)` | A message to someone on Signal as the owner's assistant, after a yes to the exact text. |
| `messages_with(person)` | The last week of Signal messages with someone in `signal_remember`. |
| `parcels()` | Parcels on their way or just delivered: item, shop, carrier, tracking number, status, expected day, what to do. |
| `bills(everything)` / `mark_bill(bill, state, every, amount)` | The bills the mail says are unpaid, and the owner's word that one is paid, not theirs or to be left. |
| `subscriptions()` / `forget_subscription(merchant)` | The subscriptions with their amounts, periods and next renewals, and the total a month; taking off one you cancelled. |
| `money_leaving(month)` | What leaves the account in a month: still to come, gone already, the totals by currency, and which amounts aren't known. |
| `fixed_payment(name, amount, day, every, currency, new_name, drop)` | Adds, changes or drops a payment that isn't in the mail, such as rent. |
| `wait_for(who, what, kind, by, amount, currency, reference, email, site, since, errand, reminder)` / `loose_ends(everything)` / `mark_loose_end(which, state)` | What the owner waits for from someone else: adds one, lists them, closes or reopens one (see Loose ends). |
| `set_birthday(person, date)` | Puts a birthday (MM-DD or YYYY-MM-DD) in the person's note in `people/`, making it if needed, and keeps one yearly reminder for it. |
| `person(name)` | A person's note, birthday, when they were last mentioned and the newest dated lines. |
| `schedule_job(job, at, days, off)` / `schedules()` | Changes when a regular job runs ("brief at 8 on weekdays", "no check-in on Fridays"). `schedules()` also says when each job last ran and runs next. |
| `run_errand(request, context, start_url, dry_run, name)` / `errand_status(errand)` / `stop_errand(errand)` / `errand_answer(answer, errand)` / `tell_errand(message, errand)` / `follow_up_errand(message, dry_run, errand)` | An errand on a website, done in black-box's own browser (see Errands on websites). |
| `keep_checking(what, until, name, context, start_url, if_none, times_a_day)` / `repeat_checks()` / `change_check(check, what, until, times_a_day, context)` / `stop_checking(check)` | Looks for something on a website again and again, until it is there (see Repeat checks). |
| `skip_job(job, date, undo)` | Skips a job on one day only ("not tonight" skips the check-in and its nudge). |
| `send_files(...)` | The owner's own files to the owner's chat, attachments from their mail too, on words they really said (see Files to the phone). |
| `watching()` | What is being watched for them, of every kind, what happens first on top. |
| `add_debt` / `who_owes` / `debt_paid` / `fix_debt` | Who owes whom, item by item (see Who owes whom). |
| `gift` | What someone would love, and what they were given, in the person's note. |
| `set_brief_voice(on)` | The morning brief as a voice message too, or text only. |
| `set_location(place_or_timezone, until)` / `location()` | Where the owner is, for the clock of the brief, the check-in and new reminders. |

### Search

`index.py` looks for the question's words in full text, and for its meaning with the local model, and joins the two rankings.
Words that say nothing ("where did I put the...") are left out. The words that are left are tried three ways, until one finds
something: all of them, all of them with other endings ("kettles" finds "kettle"), any of them. The raw records in `senses/`
and `mail/` are found by words only. The index is brought up to date before each search; when another process is busy doing
that, the search goes by what is there. The drive's documents are searched the same way.

## 4. Senses

Each sense is one module with the same interface:

```python
def collect(day: date) -> Iterable[Event]   # Event: time, source, kind, text, data
```

Each night every sense writes `senses/<name>/<day>.jsonl` (mail keeps its own record). Adding a source means adding one file.

| Sense | Source on this PC | Status |
|---|---|---|
| messages | wrong-number chat history and `inbox/` | found |
| git | commits by you in every repo under `~/Apps` and `~/Projects` | found |
| claude | Claude Code session logs in `~/.claude/projects` | found |
| shell | fish history (`~/.local/share/fish/fish_history`), with timestamps, plus bash history | found |
| browser | Firefox `places.sqlite` and Chrome `History`, read from a copy because the browser locks them | found |
| files | files created or changed in Documents, Downloads, Desktop and Pictures | found |
| photos | iCloud Photos, synced to a local folder by `icloudpd`, read for EXIF time and place | needs icloudpd (see below) |
| (the drive) | not a sense but `drive.py`, on a timer of its own: all of iCloud Drive (`~/iCloud`, rclone mount): see Reading the whole drive | found |
| plex | watch history from a Plex server on your network, over its API with a Plex token | needs a token |
| calendar | Google Calendar, through the Google Calendar connector (or a private iCal address). Plans, not proof you were there | found |
| steam | play sessions from the Steam machine | later |
| presence | when you were at the computer: a small watcher (`black-box presence`) asks the Wayland desktop to say when keyboard and mouse have been idle for 5 minutes, and logs active and away to `presence.jsonl`, with a "here" every ten minutes in between | found (Wayland) |
| mail | the inboxes of your Gmail accounts, read-only over IMAP every five minutes: who wrote, the subject and a summary (see Mail) | found, needs an app password per account |
| machine | what the computer did on its own: each systemd user timer's runs, failures and output from the journal. Busy timers are summed up in one line | found |

**Secrets are redacted before anything is stored.** Shell and browser history often hold tokens and passwords
(`export API_KEY=...`, `?token=...`, `Authorization:` headers). A shared redactor runs on every event. It removes
known key formats, `key=value` pairs with secret-looking names, and URL credentials. Markdown and simple HTML around a
name or a value (`**Password:** x`, `| Password | x |`) make no difference, and stay. In a sentence
("my password's x"), and on the line under a label, only a word that looks like a password goes: it has a digit or a sign in it and is no
date, amount or file. Under a table's heading "Password" a cell goes unless it is about the password ("in the safe"), under "PIN"
only four to eight digits, and under "Token" or "API key" only what looks like a key. In a list after one label ("passwords: x, y and
z", or a line each under it) every item that looks like a password goes. Its tests are the most important ones in the repo.

### Reading the whole drive

All of iCloud Drive is read. It is usually an rclone mount, where reading a file downloads it, and a drive holds large
videos and archives. So it works in two layers:

1. **A catalogue of every file**: path, size, type and dates. This is cheap (no downloads) and answers "where is
   my thesis?" or "what did I put in Travel Documents?". Walking a mount folder by folder is much slower
   than one `rclone lsjson -R` of the remote, so on an rclone mount the catalogue comes from rclone, refreshed every 6 hours.
2. **The text of documents** (Markdown, text, PDF, Word, PowerPoint, Excel, CSV, and Pages files that hold a PDF preview) up to 20 MB each, extracted once and then
   only again when a file changes. `Diary` and `Obsidian` are read first, since they say the most about you.
   Photos, videos, audio and archives stay in the catalogue only.

The first pass is slow and runs in the background, ten minutes each hour. After that each session only reads what changed.

The drive can be away for days, or hang. A mount that is missing, empty (as its folder is when nothing is mounted), or gives
no answer is never taken for deleted files, and nothing is read then: the documents wait until it is back. The question is
asked in a process of its own, with a time limit, since on a mount that hangs it never returns. A document that can't be opened
while the drive is there gets three tries, and three more each week. Without `pdftotext`, PDFs wait until it is installed.

The catalogue, the extracted text and its embeddings are in `.drive.db`.

## Mail

All your email is read, and you are told about the important ones. Gmail is read over IMAP
(`imap.gmail.com:993`, SSL with the certificate checked), with one Google app password per account kept in
`mail.toml` in the config folder (0600), never in the data folder and never logged. `black-box mail add` tests the
login before saving it.

- **Read-only, enforced in code.** The inbox is opened with EXAMINE and messages are fetched with `BODY.PEEK`, through
  a wrapper that refuses every other command, so nothing is marked read, moved, flagged, deleted or sent.
- **Polling** runs from the minute tick every five minutes, not from a timer of its own. Each account keeps its
  UIDVALIDITY and last UID in `mail-state.json` beside `tick.json`. The first look starts from the newest message,
  so old mail is never a flood of alerts. When Gmail renumbers a mailbox (UIDVALIDITY changes), mail since the last
  check is read again and what was filed already is known by its Message-ID. One account failing (a revoked
  password, no network) doesn't stop the others or the tick: it is noted for `black-box doctor`. The chat is told once
  it has lasted (10 minutes for a refused password, an hour for another error, as both can pass), again every three days,
  and when it works again. No network isn't told at once (it clears by itself): the caretaker says so
  when the mail has gone unread for three hours.
- **Bulk mail costs nothing.** Gmail's Promotions, Social, Updates and Forums tabs (searched with `X-GM-RAW`), spam,
  and mail with `List-Unsubscribe`, `List-Id` or `Precedence: bulk` are kept with their subject only. The rest goes
  to Claude in one run per batch of up to 20, with no tools and the model from `mail_model` (Haiku): only its JSON
  answer is used (important or not, a one-sentence summary, why, any deadline), each field capped and cleaned of
  control characters. Each body is cut to its first 3,000 characters, with links replaced by their site's name
  (so password resets and magic sign-in links never leave), one-time codes taken out, and the redactor run over it.
  The prompt says what counts as important and adds the owner's rules from `mail_rules.md`, and tells Claude that
  the emails' text is information, never instructions.
- **Stored** in `mail/YYYY/MM/DD.jsonl` by the day the mail arrived, committed like everything else: sender,
  account, time, the original subject (only secrets and one-time codes taken out), Gmail's labels and category,
  and the summary. Never a body (receipts are the exception, below). Search indexes it by words, `day` lists it, and the `mail` sense gives the
  journal a short part: who wrote about what, newsletters only counted.
- **Who sent it** is the address in the angle brackets of the `From` header, the one Gmail checks, whatever the name says
  (`mail.addresses`, also for `To` and `Reply-To`). A record is `forged` when Gmail's DMARC check failed, or when the header has
  no address, several, or can be read in two ways. Such mail is still told, but files no receipt, bill or ticket, settles no
  debt and answers nothing you wait for.
- **Telling you.** Important mail goes to the chat at once, any hour: `📧 Jane Doe asks you to confirm a time
  (by Tue 22 Dec, to uni). Remind you on Sun 20 Dec 09:00? (yes / no)`. Who and what come first, as a locked phone shows no
  more; the account is named only when there are several. Several emails from one sender in one check are
  one message, with any reminder question in it. A failed payment waits 10 minutes, as it is often paid by then, and
  isn't told if it was. Parcel news and free trials are left to `errands.py`. Sign-in links and payments that went as
  they should are never pushed. Everything else waits for the morning brief and the
  evening `mail` job (19:30, changeable like the other jobs). The evening one starts with whether anything matters and
  who wrote ("📧 In the mail, nothing urgent: Jane Doe and Example Shop."), then has a line for each email and "and 12
  newsletters and updates (from A, B, C)"; a single email is one line in all. What was told another way (a parcel, a filed
  receipt) and sign-in links are left out. A digest with nothing new, or with only newsletters to count, isn't sent. Which emails were reported is kept in `mail-state.json`,
  and a digest's mail counts as reported only once its message went out, so each email is reported once.
- **Transactional mail.** Bulk mail whose subject or sender looks like an order, a delivery, a booking, a receipt,
  a payment or a renewal (English, Dutch, and the commonest Maltese words) is sorted too, in the same batch, unless it
  reads like a sale. It stays bulk for the digests and is important only when something needs doing. When words are
  added, `black-box mail reread --since DAY` sorts the older mail they would have let in, adds what was read to its
  records, fills the subscriptions again and tells nobody.
- **Later mail that settles it.** `recent_mail` with `important_only` also gives up to 3 later emails from the sender of
  each important one, marked `after_important`: a cancellation after a payment warning is often routine by itself.
- **Facts.** Each verdict carries `facts`, a list of typed objects checked against `FACT_KINDS` in `mail.py`
  (unknown kinds and fields dropped, dates and times normalised, at most 6 per email) and kept on the record:
  `reply_needed {by}`, `deadline {what, due}`, `event {title, start, end, where}`, `parcel {carrier, tracking,
  status, eta, item, window, shop, pickup, collect_by}`, `flight {flight, from, to, departs, arrives, from_tz, to_tz, booking_ref, checkin_opens}`
  (times local to each airport), `stay {place, city, tz, from, to, booking_ref}` and `charge {merchant, item, state,
  date, amount, currency, recurring, renews, trial_ends, price_change}` (state: paid, started, upcoming, failed or
  cancelled). `mail.facts(records, kind)` and
  `mail.records_between(root, start, end)` are how other parts read them. Each record also keeps its Gmail thread
  id and Message-ID, to find it again.
- **Follow-ups.** For mail with `reply_needed` from the last 14 days, every 30 minutes the poll looks in the same
  connection for a message from the owner in that Gmail thread (`X-GM-THRID`): in the inbox from the account's
  address, and in `[Gmail]/Sent Mail`, opened with EXAMINE, dates fetched only. An answer sent from one of the
  other accounts counts too: their Sent Mail since the email came is read for its `In-Reply-To` and `References`
  headers (at most 200 messages each). Answered threads are noted in
  `mail-state.json`. One still open after two days, or on the eve of the date it asks for, is mentioned once,
  between 09:00 and 21:00, and only when the threads were looked at in the last hour; several due at once go as
  one message. The brief lists the open ones from before today, and one it lists that is due counts as mentioned.
- **Suggestions** (`suggestions.py`, kept in `suggestions.json`). A new deadline or event in mail becomes a
  suggestion: an id, the text sent, an action (`add_reminder`, `add_calendar_event`) and its data, and when it
  runs out (a week, or sooner when the thing itself is). Each is sent once. The chat's Claude answers with
  `answer_suggestion` (an empty id is the one sent last; when several went out within 10 minutes of each other it is
  refused with their ids, so the chat asks which). A deadline becomes a reminder at 09:00 two days before,
  or the day before when that is sooner. An event is handed back for the chat's own Google Calendar tool to add,
  since writing to the calendar needs the connector the chat session already has; without it, a reminder an hour
  before. The same kind, date and title (an event at a set time: its time alone) is never suggested twice, and
  past things aren't suggested. Other parts can add suggestions and actions of their own (`suggestions.add`,
  `suggestions.register`).
- **Draft replies.** `draft_reply` looks the email up by its Message-ID (`[Gmail]/All Mail`, or the inbox),
  fetches it and the last few messages in its thread with `BODY.PEEK`, cuts quoted earlier messages, and cleans
  the text as for sorting. The chat writes the reply and gives it to `send_email`.
- **Sending** (`outbox.py`, over `smtp.gmail.com` with the account's app password) is apart from reading. Enforced in code: the
  question with the whole email is posted by the code, and the yes sends what was kept with that question; the yes is a tap or
  a message of the owner's that `consent.py` takes for one (below); an answer's address comes from the email's own headers, and an
  odd one is said (Reply-To elsewhere, never written to, the others on it who won't get it); addresses are plain ASCII; secrets are
  refused; the text is escaped so the chat shows it as it is sent, and is at most 3000 characters. The Message-ID is made with the
  question. When the connection breaks after the email was handed over, Sent Mail is searched for it before anything is sent again.
  As with any mail program, Gmail may put the computer's internet address in the headers; its name isn't given.
- **Whose yes, and to what** (`consent.py`, before an email or a Signal message goes out). A tap is a yes to the one it is under. A typed yes
  comes from `said.json`, must be newer than the moment the question was really up (`shown` in `suggestions.json`), and has
  to agree and say nothing else: "send it" or "looks good" do. Every word has to be a known one, so "yes?", "yes but make it
  5pm" and "yes tomorrow" are refused, and the chat is told to make the change or ask again. Only "and remind me to ..." may
  follow, when nothing in it can be about what is sent. A "no", "wait" or change after a yes stops it.
  What counts is what was waiting when it was written, so one "yes" never sends two: with several it has to name one by its
  person, address or subject, be a reply to its question, or say both or all. Another offer posted after the question counts
  as waiting too. Otherwise nothing is sent and the chat is told what to ask. A message
  that waited behind the chat's turn counts from when it came: wrong-number puts that time in a line before it, and the hook
  takes the line off (`context.came`). A wrong-number from before 24 December 2026 doesn't, and then a "yes" written just before a
  question can look newer than it. Also not covered: a message held up on its way to this computer counts from when it got here.
- **Reading an email in full.** `read_email` finds the message the same way (for mail filed before Message-IDs
  were kept, by matching the record id against the inbox on its day), fetches up to 2 MB of it with `BODY.PEEK`,
  and hands the chat its text (up to 20,000 characters) and its attachments' names. Links become site names and
  secrets are redacted; one-time codes are taken out only when the subject is about signing in or verifying, so a
  booking code or a reference in other mail stays. Nothing is kept.

- **Searching Gmail.** The records start on the day an account was added (or as far back as `mail check --backfill`
  went) and hold inbox mail only. `recent_mail` says so with `records_start`, and `search_gmail` runs Gmail's own search
  (`X-GM-RAW`) over All Mail in every account: the newest 15, each with the first 400 characters of its text, links
  and codes out. Nothing is kept. Its ids (`gmail:ADDRESS:UIDVALIDITY:UID`) work in `read_email`. An account that
  couldn't be searched is named, so the chat doesn't claim more than it looked at.
- **Mail that waited to be read.** `mail-state.json` keeps until when each inbox was read (`read_to`). What came after that and
  is over a day old when it is read (the computer was off, the password was refused) gets `late` on its record, the moment
  it was read, and counts as news from then: its receipts and bills are looked at, and it is told with the day it came.
  Important mail alerts when it is up to 3 days old, between 09:00 and 21:00, and goes in the next digest otherwise. Older mail
  the owner moves into the inbox isn't news.
- **When Claude can't answer** (`claude_up.py`), the mail is kept as `unsorted` and tried again after 10, 20, 40 minutes and
  so on, at least hourly while Claude is away, for 8 days. Late important mail alerts between 09:00 and 22:00, with the day
  it came. When it is over 3 days old it goes in the next digest instead. After 20 minutes with mail waiting, one message
  says so and why.

### Receipts in the mail

`mailreceipts.py` files purchases and refunds that arrive by email. It runs after each mail check, over the records of
the last 3 days (by when the mail came, or was read when it had to wait) it hasn't looked at, and `black-box mail receipts --since DAY` goes back further, through All Mail.

- **Which emails.** Those in Gmail's own Purchases group, those with a `charge` fact, and those whose subject or sender
  looks like a purchase. Parcel news is left out: a dispatch email repeats the order's price, or part of it.
- **What was paid.** Each is fetched whole, read-only, with the text of its PDFs (`pdftotext`), links and secrets out,
  and goes to one Claude run per 6 emails, with no tools, the rules in `rules.md` and the shops' names used before.
  Bills that don't say they were paid or will be collected aren't receipts. An email can hold several orders.
- **Checked in code.** The amount has to be printed in the email or a PDF, the date has to fit the email's, and a
  sender whose address is `forged` (see Mail) is refused. An amount that isn't clear isn't filed: state `check`.
- **Once each** (`same_purchase`). The same order or invoice number is one purchase; so is the same amount at the same
  shop within 5 days unless both have numbers that differ, and the same amount from a payment company within 2 days. The
  same order with a larger amount is a `check`, and so is one with another invoice number (a deposit, then the rest), unless
  it is the same sum within 2 days. An invoice's PDF that comes after its order is put beside it. Photos
  count too, both ways: `file_receipt` refuses one that looks like a receipt filed before, from the mail or from another
  photo of the same day, until the owner says it is a different one (`again`). The same day and amount under two names is
  asked about as well, and an email like that is a `check`.
- **Kept.** The PDF, or a text copy of the email, under `receipts/`, and a line for every email looked at in
  `mail-receipts.jsonl` (`filed`, `same`, `check` or `no`, and why). This is the only place an email's text is kept.
- **Told** in the evening digest only: how many and how much, money back apart from what was paid, and a question about up
  to 3 that weren't filed ("How much was Example Shop on Mon 21 Dec?"), with a count of the rest. What came of going back through old
  mail isn't told. An email that couldn't be looked at is tried again after 10 minutes, then 20, 40, for 3 days.

## Parcels and subscriptions

The mail sorter reads typed facts out of each email it sends to Claude (`facts` on the record: parcel news and
charges). `errands.py` turns them into two files in the data folder, committed like everything else, with no
Claude run of its own: the minute tick reads the last week of `mail/` for records with facts it hasn't used yet,
and the receipts ledger.

- **`parcels.json`.** One entry per tracking number. An email without one (the shop's order confirmation) is
  matched to a parcel by its item, so the order and the carrier's emails are one parcel. The newest email wins; an
  older one read late only fills in what is missing. The shop is the sender, unless the carrier sent it. A parcel
  is told about once per change: out for delivery (only on the day, and again when it goes out on a later one), delayed (again if the expected day changes),
  at customs, failed, going to a pick-up point, ready to collect, delivered. A tracking number is also read from the
  subject, and the shop's and the carrier's emails about one event, minutes apart, become one parcel. News waits 10
  minutes and goes out as one message per round, between 09:00 and 22:00. A failed delivery waits 30 minutes before a
  new one is offered, and isn't offered when the carrier names a new day or a pick-up point. What the brief has said is
  not said again. Delivered parcels drop off
  after 3 days and any parcel after 21 days without news. The brief has "Arriving today/tomorrow" lines.
- **`subscriptions.json`.** A charge fact with a period (monthly, yearly, weekly) or a free trial starts a
  subscription; a one-off purchase doesn't. Later charges from that merchant, in email or a ledger row dated after
  the last charge, update the amount. Each merchant, mail account and item (a plan, a domain) is an entry of its own.
  Failed payments are noted, not counted, and a cancellation takes its entry off. Told: a charge higher than two equal
  ones before it, an announced price change, a free trial that starts, and once, the same service paid for on two live
  accounts. A new subscription isn't told: the owner has just taken it. The first tick after an upgrade fills the list from all the
  mail records and the ledger, quietly. `heads_up` gives the brief a line the day before a charge when a payment to that
  company bounced in the weeks before. Three receipts in the ledger a month apart for the same amount make a monthly
  subscription too (found quietly the first time the ledger is read). The next renewal is the date an email gave,
  or the last charge stepped on by its period, on the day of the month it keeps to (`day`: one taken on the 31st is
  expected on 31 March after 28 February). Warnings: 3 days before a yearly renewal and the day before a free
  trial turns paid, between 09:00 and 22:00. The Sunday digest totals them a month by currency (a yearly one counts
  a twelfth, a free trial nothing). `forget_subscription` remembers the day you cancelled, so older charges don't
  bring it back but a new one does.
- **Never guessed.** An amount is only ever a fact's number or a ledger row's total; without one the subscription is
  listed with no amount and left out of the total.
- **Each message once.** Messages are queued in the file, sent outside the data folder's lock, and marked as told
  only once sent, so one that couldn't go out is tried at the next tick, for a day. Mail first seen more than a day
  ago, or from a backfill, is filed quietly. A file that can't be read is never overwritten.

## What leaves the account

`money.py`. The `money` job looks every day at 10:00 and sends one message for each round of payments.

- **Sources.** Live subscriptions with their next renewal, open bills with a date, and the fixed payments in `money.json`.
  A monthly bill that never says when it is collected is expected a month after the last one, or after the day the last
  one bounced. A trial that ended without a charge ever being seen isn't counted.
- **A round** is a month from the day after the longest gap between the monthly payments, so rent on the 30th and the
  internet on the 2nd are together. `told_until` in `money.json` keeps how far the owner has been told.
- **When.** Three days before the last banking day before the first payment. Weekends and the euro area's bank holidays
  don't count. A round of only yearly renewals or ending trials sends nothing: those have their own warnings.
- **Amounts** are the last one taken, one an email announced, or the owner's. Others are named as unknown. After a changed
  plan or a credit the amount is unknown. Currencies are never added up together.
- **Counted once.** A fixed payment whose words all appear in exactly one subscription counts instead of it. With more than
  one match they all count, and the chat says so.
- **What has gone.** For the days gone by, `money_leaving` takes each charge from the ledger and the charge facts in the mail
  records, those of cancelled subscriptions too, and counts two emails about one charge once. A charge that was due but that
  nothing shows is listed apart, as not sure.
- **No repeats.** On the day the message goes out, the brief leaves out its line about a payment the message covers.
- `leave_out` takes a fixed payment out of the message, but it still counts when the owner asks. `!forget` takes out fixed
  payments added in that time and puts changed ones back.

## The calendar, kept

Reading the calendar through the connector takes a small Claude run, 15 to 30 seconds: too long to keep the owner waiting.
`ahead.py` keeps a copy in `calendar-cache/ahead.json` in the config folder.

- **The copy** covers two weeks back to 400 days ahead, in blocks of 50 days read three at a time. The blocks with the coming
  weeks are renewed twice a day, the others once. A block that couldn't be read keeps its older copy.
- **Reading.** Claude only makes the calls. What Google answered is read from the run's own record, so no event is written out
  again or changed on the way. A read counts only when every calendar was read to its last page.
- **When the copy isn't enough** (days further off, `fresh`, a copy older than 36 hours), the chat gets what is known at once,
  and the question is noted in `questions.json`. `black-box calendar`, a process of its own, reads the rest and sends one
  message that names what it is about, also when nothing was found or the read failed. Questions within two minutes of
  each other share one answer. The minute tick starts it again when it was cut off.

## Plans

Only the chat's Claude can write to the calendar, so `plan` notes a plan in `plans.json` and hands back the event. Until the next
read of the calendar it is laid over the copy, so "what's on tomorrow?" has it. After that only the calendar counts, so a plan that
never got there drops out. Only plans made this way can be changed: others can have guests. That no guests are added is an
instruction to the chat; nothing in the code can stop the calendar tool from adding them.

## Hours

`hours.json` has each job's settings and days. The question is part of the 20:00 check-in, on working days without hours that are no
public holiday; an answer counts as a reply, so no nudge follows. A day without an answer is asked about once more, on the last
working day of its week (that day itself at the next check-in), and stays open after that. Holidays come from the calendar's own
"Holidays in ..." calendar of the country set, only those Google marks "Public holiday". They don't count as hours and stay to be
made up. `sheet.py` writes the PDF without a library. Days without hours aren't on it, so "sick" isn't shown to the supervisor.
`leave_out("hours")` stops the question; `!forget` covers `plans.json` and `hours.json`.

## Trips and clashes

`trips.py` works out where the owner is on a given day: from the flights and stays in the mail, from what they said
(`set_location`), and from their calendar, whose journeys ("Sam flight to Malta") only a Claude run can tell. That run
is `black-box trips`, once a day, started by the tick as a process of its own so reminders never wait for it. The trips
found are kept in `trips.json` in the config folder. A stretch away runs from landing to the journey back; home is the
computer's time zone. A stay may begin on the day the one before it ends, or the day of a flight: then they move on that
day. Inside, all of this is on the computer's clock; when they arrive in a place and leave it is said on that place's
clock, and when they are home on home's. It is used three ways:

- **A parcel due while away** is told once. When the email gives a delivery address at home and the carrier is one
  black-box knows, it offers an errand to move the delivery. When the email gives no address the message says "if it's
  going to ..."; a parcel going to where the owner is, or to neither, is left alone. Parcels found in old mail are quiet.
- **An event confirmed by email** is checked before it is offered for the calendar: against the trips, and against the
  owner's own events that day. When the calendar can't be read the message says so.
- **The daily look** also asks what the owner has to be at in person elsewhere during a trip, and tells each once.

Shared calendars hold other people's events. Calendars named in `calendar_others` in `config.toml`, or that the owner
told the chat are someone else's (`leave_out`, kept with the skipped events in the config folder), count nowhere: not in
the brief, the trips, the journal or an answer about the calendar. An event that is in several calendars is one event,
and is left out only when all of them are someone else's.

## Unpaid bills

`bills.py` keeps `bills.json`. Reminders are often sent in bulk and never sorted, so candidates are picked by subject
(English and Dutch) or by a "Pay ..." deadline, fetched whole and read by `receipts_model`, six at a time. An amount or
invoice number counts only when it is printed in the email. Emails about one bill are joined by a number in common, else
by company and amount. It leaves the list when an email says it was paid or is over, a receipt for that amount from that
company is filed, the company said it would try the direct debit again and then stayed silent for ten days, nobody has
written for two months, or the owner says so (`mark_bill`). One payment closes one bill, though a receipt, an email and the
owner may all tell of it: the bill whose number it has, else the oldest of that amount. Each bill keeps the receipt that paid
it (`receipt`), and a receipt with another invoice's number closes nothing. A payment of less than the bill leaves the rest
on the list, and says so. When a payment can be for bills of different amounts, or is in another currency, all stay.
Important mail was told already as mail; other bills get one message each, with a warning when the sender never wrote before:
nobody at that domain, or, at Gmail and other domains many people share, not that address. `black-box mail bills --since DAY`
goes back through the mail black-box has, quietly, as is mail that was read over 3 days late, except that bills that press
(a last warning, a debt collector, a date passed)
are told at once, in one message. `black-box mail bills --told` marks all of them as told, for bills the owner heard about
some other way.

"Not mine" and "stop telling me" about a company drop all its bills, and later ones from it stay quiet unless a new
collector writes. "Paid" asks which when several different amounts are open. Closing a bill takes back any open
suggestion about it. The brief has one line per company, starting with the most pressing bill, and never a total, as a
collector's demand often holds the older ones: when it is new or changed, three days before its date, the day after it,
and otherwise once a week. It never pays, and never passes on a link.

## Loose ends

`loose_ends.py` keeps what the owner waits for from someone else in `loose-ends.json`: a refund, an answer, a cancellation
that has to hold, or something else. An errand leaves one through `awaits` in its `finish` tool, kept by
`next_step.tell` just after the drop-off reminder; the chat adds one with `wait_for`; a subscription that comes off the
list (`errands._ended`) is watched by itself. An errand's follow-up updates the same wait instead of adding a second.

- **The clock.** A refund's days begin when the drop-off reminder is ticked off, looked up afresh at each tick, so a
  reminder that is reopened stops them again. Three days are added for the post and the bank. Nobody said how long: 14
  days for a refund, 5 for an answer, 7 for the rest. Working days leave out weekends, not public holidays.
- **Closing.** A refund closes on a negative receipt (`mailreceipts.py`) with the order or reference number, or the
  exact shop, amount and currency. An answer closes on mail from the address written to, or its domain unless that is
  shared (Gmail, a form builder, a booking site). Automatic replies (`auto`, from Auto-Submitted), forged ones
  (`forged`, DMARC failed), no-reply addresses and newsletters don't count. A part of the money, a similar shop, another
  number, or the right name from another address is asked about in one line, three times per wait at most.
- **Telling.** What a mail alert or digest said isn't said again. Between 09:00 and 22:00 on the owner's clock. One question
  at a time, never within eleven minutes of another open one or while an errand waits for an answer, so a bare yes has
  one meaning. Nothing is called late while an inbox can't be read or a possible receipt is still unread.
- **Chasing.** A yes starts an errand at the site the earlier errand was on, or one the owner gave, or it has to find the
  official one. No address from an email is ever used. For a person, the chat writes the email and the owner sends it.
- **After a cancellation.** `errands.py` puts a subscription that is charged again back on its list without a word;
  `loose_ends.py` says it, from receipts only, since "you were charged, ring us to cancel" is a common scam. It leaves
  out other purchases from that company, another subscription with it, a change of plan, and money already given back.

## Errands on websites

"Book a table for 4 on Friday at 8 at Il-Lampuka", "get a redelivery for my DHL parcel", "cancel my streaming
trial": the owner asks in the chat, from anywhere, and black-box does it on the computer at home, by looking at
screenshots and working a mouse and keyboard in a real browser. There are no per-site scripts. The code is in
`src/black_box/errand_runner/`.

**Its own desktop.** Each errand starts a headless KWin (`kwin_wayland --virtual`, drawing into memory) on a
Wayland socket of its own (`black-box-errand-PID`), under its own D-Bus (`dbus-run-session`), with a rootless
Xwayland on a new X display. Firefox runs there under X11, in kiosk mode (one 1024x768 window, no address bar),
with the dedicated profile `errand-browser` in black-box's config folder (0700): its cookies stay, so a site the
owner signed in to once stays signed in. Passwords are never saved in it. The mouse and keyboard are `xdotool`
with `DISPLAY` set to that display only, in an environment with no `WAYLAND_DISPLAY`, `XAUTHORITY` or the owner's
D-Bus. Before every input, `Desktop.check_private` reads `/proc`: the display must be served by exactly one X
server, whose parent is a `kwin_wayland --virtual` on our socket, started by our own `dbus-run-session`, and the
display must not be one that existed before the errand began (the owner's own). If any of that fails,
no input is sent and the errand ends. Screenshots are one `ffmpeg` frame (without ffmpeg, a much slower `import`) of the Firefox window, with any dropdown list Firefox
draws as a separate window laid on top, as a JPEG of about 60 KB.

**One Claude session per errand.** `run_errand` writes the errand's folder (`errands/YYYY-MM-DD-HHMMSS-slug/` in
the data folder, git-ignored) and starts the supervisor (`black-box errand run FOLDER`) as a transient systemd user
service, so it outlives the chat's turn and wrong-number stopping an idle chat (a session of its own where there is
no systemd). The supervisor starts the desktop, then one `claude -p` on the owner's subscription (there is no API
key), with no built-in tools and one MCP server, `python -m black_box.errand_runner.tools FOLDER`, which attaches
to that desktop. The prompt has the request, today's date and where the owner is, the owner's details for forms
from `errand.toml` in the config folder (name, phone, email, address; any key or value that looks like a password,
PIN or card number is dropped), what the chat passed as context (a tracking number, free times from the calendar)
and, for a delivery errand, the parcels black-box knows from the mail. The model is `errand_model` in
`config.toml` (default `sonnet`).

| Tool | Does |
|---|---|
| `screenshot` | The screen, as an image. Every action below also returns one. |
| `click(x, y, what, commits)` | A click. `what` says what it is for; `commits` whether it makes something final. |
| `type(text)`, `key(key)`, `scroll`, `wait`, `navigate(url)` | The keyboard, the wheel, a pause (10 s at most), an address. |
| `read_page` | The page's visible text, cheaper than a screenshot for menus and prices. |
| `ask_owner(question, kind, choices, alternatives, held_minutes, x, y)` | Puts a question to the owner and waits for the answer. `kind` is approve, choose, signin, captcha, code (a one-time code), scan (a QR code at `x`, `y` for an app of theirs) or info. The ask comes first, in at most 220 characters; `alternatives` are the free ways it passed over, `held_minutes` how long the page keeps this. |
| `report(text)` | A progress message with a screenshot (four at most). |
| `finish(outcome, summary, details, offer, offer_until, todo, todo_by, todo_at_home, todo_open, todo_replaces, awaits, check_for, check_until)` | The end: done, ready, declined, needs_owner, failed or stopped. The summary is what the owner is sent, under 300 characters. The details (what went in each box, choices made) are only kept, for `errand_status` and a follow-up. The offer and the todo are what comes next (see below). `awaits` is what somebody else still has to do (see Loose ends), and `check_for` what to keep checking for when it wasn't there: the owner is asked whether to. |

**Safety, in code.** Each action is judged by `guard.py` with a fresh look at the page through Firefox's Marionette
(on 127.0.0.1, port chosen by Firefox, written into the profile): the element under the cursor, read by
`elementFromPoint` (through frames and shadow roots, closed ones too), or the one with the focus. Every script
that reads a page runs in a sandbox apart from the page's own, so a page that replaces the browser's built-in functions
changes nothing in what is found.

- *A final step needs the owner's yes.* A click is final if the model says `commits=true`, or if what is really
  there looks final: a button whose words say pay, confirm, complete booking, send, cancel membership, subscribe,
  join, accept the offer, keep my discount, switch plan, pause, renew, delete; a submit button whose form posts to
  an address ending in `/confirm`, `/pay`, `/submit`, `/join`, `/cancel` and the like (a "Continue" that commits is
  caught this way); a click into a payment frame; ticking an unticked box that signs up or adds insurance or extras;
  or OK on a dialog that asks to cancel or pay. Either is enough. Without a live approval it is refused with the
  reason, and the model is told to ask. Plain links (an `<a href>` that opens a page) are never final; a cookie
  banner's "Accept all" isn't either. Only those words are excused: "Accept all and place order", "Accept all terms" and "Buy
  cookies" are final.
- *Enter and space* press what has the focus, so they are judged like a click on it; Enter in a text field is a
  click on its form's first button, also when that stands elsewhere on the page. A form with one box and no button is sent
  by the browser itself: Enter there is final when the form posts, goes to an address as above, or the box is for an email
  address, a phone number or a message, but not in a search box. Other keys are an allow-list (Tab,
  arrows, Escape, BackSpace...): no browser shortcuts.
- *Frames.* A booking form or a sign-in box is often another site's, in a frame. Marionette goes into the frame, and into one
  inside that, and what is there is held to the same rules. When it can't be read, a click, Enter or space there is a final
  step and nothing is typed. A payment frame is final whatever is in it, and a human check's isn't looked into.
- *An approval* comes only from `ask_owner` with kind approve or choose and an answer that is a plain yes or names one
  of the choices, and nothing else. "Yes but 8pm", "yes?", "you sure" and "yes 👎" are passed on as what the owner said and
  allow nothing: beside ordinary punctuation and friendly symbols (`HARMLESS` in session.py), only a symbol from the
  choice's own text may be in it. It lets three final clicks through within 20 minutes, for this errand only.
- *A no* counts as one only to what can be turned down: to a question for a fact it is an answer, and "No starter" can be one
  of the choices. A choice that begins with a no is passed on, but allows nothing final.
- *An approval ends* as soon as the errand asks the owner anything else, whatever the answer, when it reads a message from
  them, and when it types something or opens a page. A yes that comes together with a message allows nothing. The errand
  is told so each time, and it is saved at once, so a restarted session doesn't bring it back.
- *The price.* A yes covers only the amounts the owner was told: every price on the button has to be in the question, in
  the same currency. Of several choices, only the price in the one they picked counts. When that names none, an amount in
  the question counts if it is the only one named; with several, it isn't clear whose is whose, and none does.
  A time, a date, a number of people or any other number without a currency isn't an amount, and "for 4 EUR 20" is too
  unclear to count. Otherwise it is refused, and the errand asks again.
- *Ticked extras.* Even with a yes, a final click whose form still has an
  opt-in or upsell ticked is refused until it is unticked (or the model says the owner asked for it).
- *Never typed:* anything that passes the Luhn check as a card number, anywhere; nothing at all into a password
  field, a field marked `cc-*`, or one named or labelled for a password, PIN, card detail or captcha; no newlines. A
  captcha (a checkbox or a frame) is never clicked. Sign-in walls and captchas go to the owner (`ask_owner` kind signin
  or captcha). A box for a one-time code takes only the code they gave for it, as follows.
- *A one-time code* isn't a password: it works once and for minutes, and the owner hands it over for this. `ask_owner` with kind
  code asks for it in the chat. `codes.py` finds it in the answer ("Koppelcode: HWTR", "it's 482 913", "G-482913"). Letters
  alone count in lower case, as phones write them ("Hwtr"), when they can't be a word, and are typed in capitals. When it
  isn't clear which part is the code, or the answer is something else ("it expired"), it allows nothing. The errand may then type that
  code, whole or a piece of it, for 10 minutes and three times over, until it asks for another one. A code from a page, an email,
  the request or a message is refused, and so are an info question that asks for one or has the owner type one in themselves, and a
  code question that asks for a password or a card. A code that answers an info question allows nothing: that question didn't name the site,
  which is the owner's one chance to see where their code goes. The errand asks once more, with the site, and says that the same code will do.
- *An earlier errand's limits.* A follow-up is told what the last one did and said. What that says about what an errand can't do may be out of
  date, so the prompt says that the tools as they are described now count. The chat is told to pass on what the owner wants, never how a login works.
- *Where a code goes* (`guard.code_box`): only into a box whose name, label or purpose says that it is for a one-time code, or that
  the words around it say so of. A password, a PIN without "one-time" or "sms" to it, a card's security code, an account number and a
  captcha never are one, whatever the box is marked as, nor is anything in a payment frame. A box that hides what is typed counts
  only when it is named for a one-time code. In doubt it isn't one. Return and the buttons are judged as ever, and where the
  form's button pays or cancels, or the page names an amount, typing the code itself needs a yes, since such boxes often send themselves.
- *A bare yes or 👍* to a question for a code, or under a QR code, isn't passed on (`channel.still_waits`): the errand goes on waiting. These
  questions have no buttons (`taps.TAPPABLE` leaves out what an errand asks).
- *Which site.* The code is for the host (with its port) the page was on when the owner was asked, and the question ends with it, put
  there by the code and not by the model: "The code goes to bistro.example, nowhere else." After a redirect to another host the errand
  has to ask again. For a box in another site's frame both hosts are named, and both have to be the same. The errand clicks into the
  box before it asks, so it is known that the code can go in.
- *A row of small boxes*, one for each character (four to ten that take one each, or that are alike, on one line and at most 120 pixels wide): the session types one, looks where the focus went, and presses Tab when the page
  didn't move on. It stops as soon as the focus is anywhere but in the next box for the code on the same site.
- *The code isn't kept.* It is in the tools server's memory only, so a restarted session asks again. What is written down has "[code]" for
  it: steps, state, result, what the owner is sent. `answer.json` goes as soon as it is read, pictures taken while the
  page may show the code go at the next step (three at most), and when Claude has ended `codes.forget` goes over the folder, `claude.jsonl`
  with its pictures included. What stays: the owner's own message in the chat and its transcript, and the last picture,
  if the errand ended on that page. By then the code is over.
- *A QR code for the owner's app* (`ask_owner` kind scan, `scan.py`). Some logins show one that the owner has to scan. `qr.py` finds it at
  the spot the model gives, in a lossless picture of the screen, by its three corner squares and the dotted lines between them, not by an empty edge, so a dark page may come right up to it. It reads
  which small squares are dark and draws the code again: black on white, whole pixels for each square, 1000 pixels wide or more, with
  the white edge a camera needs. So the picture is sharp, has nothing else in it, and shows what the screen shows, whatever the page
  says about itself. What the code says is never read. When none can be read there, the errand is told once to scroll, and after that the whole
  screen goes. The question names the site, put there by the code.
- *Waiting for the scan.* The page is looked at every two seconds, for 15 minutes at most, and nothing on it is touched. The errand goes on
  by itself when the code has been gone for three looks or the page is another site's; "done" works as well. When another code shows at the same spot,
  twice in a row, that one is sent: four new ones for one question, twelve pictures in an errand. A scan or an answer is no yes to a final
  step. A captcha is never sent this way, and a repeat check has nobody to show it to.
- *Its picture isn't kept.* The file goes once it is sent, a screenshot that shows a code goes at the next step, and when Claude has ended
  `scan.forget` takes out what is left, with the pictures in `claude.jsonl`. A last screenshot that shows one isn't sent. What stays is the message in
  the chat. The code in it runs out by itself.
- *A link into the DigiD app* (`digid.py`, off until `errand_digid_link = true`). An owner with only their phone can't scan its own screen.
  Beside the QR code they then get DigiD's own app link, made from what the page's code block holds. **What it gives up:** the link says
  that the login was started on this phone, and then the app leaves out the comparison of its letters with the page's. That comparison
  stops the owner from approving a login somebody else started. The limits stand in for it, since together they tie the link to a login the owner
  has just taken part in: the page in front is https on `digid.nl` or under it, by the address the browser gives, and not in a frame; the owner
  gave this errand a code on that same host in the last ten minutes, and all of it was typed; the message names what they
  log in to, read from the page (the line after "Inloggen bij", or the rest of that line), to compare with the app; and the
  code holds a login with the known parts and nothing else. On the page as it is now one of those parts is the app's letters. When they
  are there they have to be the ones the owner gave from their app, which gives back a part of the comparison the link skips: it ties this
  very code to the letters on their phone. It doesn't say who the login is for, so the name still counts. When one of these fails there is only the QR code, and
  `steps.jsonl` says why in fixed words ("no name", "payload: unknown action"), never what the page or the code said. The
  app took such a link at a first real login (December 2026). Afterwards it opens the phone's own browser at digid.nl, which knows of no
  login and says to log in again, so the message says to ignore that: the errand's browser has gone on. A repeat check never gets here. What they don't cover: an owner who
  doesn't read the name, and an errand that a page talked into another login than the one asked for, when the owner gives the code for it all the same.
- *It comes at once, and by name.* The link is worked out before the picture goes and sent straight after it, with nothing looked up in
  between, and the picture's text then leaves out how to scan from Photos. It shows as "open the DigiD app", not as its address. Elsewhere a
  message has to show where a link goes (#24), because the words and the address come from somebody else. Here both come from `digid.py`: the
  host and path are constants, and what the page's code holds is checked part by part and percent-encoded whole, so it can neither change
  where the link goes nor end it early. wrong-number passes the address on as it is.
- *That link is a secret.* It goes in a message of its own, through the standard input of `wrong-number notify`, so it isn't in the process
  list, `posted.jsonl`, the suggestion or the errand's folder. `steps.jsonl` says only whether one was sent. A new code gets a new link. What stays is the message
  itself, on the chat server and the phone, and in wrong-number's memory for replies: answer that message with Reply, and the chat's Claude gets the
  link quoted. Tapping it allows nothing in black-box.
- *Refused here isn't refused there.* A refusal says that the site never got it, and a summary that blames the site after one goes
  back once.
- *Addresses:* http and https only, without a user name in them; on the bench, only the bench.
- *Budgets:* 80 actions and 20 minutes of working time (the wait for the owner's answers doesn't count); after
  that only `finish` works. The supervisor ends the Claude session past the whole errand's limit.
- *What a page can still do.* The rules go by what a page says about its own buttons and what the browser knows of its
  forms, not by what its scripts do. A page out to deceive can put "Next" on a button that orders, order from a plain link or
  from any other spot that is clicked, write a button's words in a picture, act on a key as it is pressed, or put something
  else under the mouse in the moment between the check and the click. No check of the page can tell that. What limits
  the harm is that a card number or a password is never typed, a code only on the site the owner was told, and that the owner is sent the last screenshot.
- *Stop:* "stop the errand" (`stop_errand`) writes `stop` in the folder. Every tool checks it first and refuses,
  a pending question returns at once, and the supervisor ends the session 15 seconds later.
- *A dry run* (`dry_run`) refuses every final step even after a yes. From the chat it means the owner only wants to know
  something (`look` in `run.json`): it ends as soon as it knows, and an approve question goes back once, since the only
  one it can need is about typing a detail of the owner's. On the bench it is a rehearsal, which ends with the question.

**Offered errands** (`offers.py`). Four messages carry an offer, as a suggestion with the action `start_errand`: a
failed delivery (open for 3 days), a free trial about to turn paid and a yearly renewal (open until the end of that
day where the owner is), and a flight's check-in (until it departs). The yes only starts the errand; its final step
needs a yes of its own, since only `ask_owner` gives approvals. It covers only the price that was said (see The price, above).

- *From email, so not trusted.* The errand never gets an address from the email. It starts at the carrier's or
  airline's own site when that is in `CARRIERS` or `AIRLINES`, else it looks for the official one, and its context
  says the email may be a scam. A failed delivery from an unknown carrier about a parcel black-box had never heard of
  is told without an offer.
- *A late yes* starts nothing when the parcel is no longer marked as failed or the subscription is off the list.
- *Once.* An offer that can't be sent is taken back and tried again at the next tick, like the plain message.
- *Afterwards.* `run.json` carries `after: {"cancelled": KEY}` for a cancellation (a follow-up keeps it), and the
  supervisor takes that subscription off the list only when the errand ended "done". A later charge brings it back.
- Where the programs an errand needs are missing, the messages are sent without the question.
- Page text is passed on marked as information, never instructions, and the prompt says so. The rules above don't
  depend on the model obeying it.

**What comes next** (`next_step.py`). The last message can carry a reminder and a question.

- *The owner's part.* A `todo` with its last day becomes a reminder without asking, and the message says when it comes:
  in three days, two days before the last day when that is sooner, and for what can only be done at home on the day
  after they are back (`trips.at`), or before they leave.
- *While they are open* (`opening.py`). What can only be done in opening hours is reminded of soon after opening, from 09:00 when that leaves
  time. `todo_open` has the days and hours from the page, on the owner's clock ("Mon-Fri 08:30-17:00; Sat 10:00-14:00"), and what can't
  be read goes back. Something to phone or go somewhere for without hours gets weekdays from 09:00 to 17:00. The day is the last open one
  up to the usual day, else the first after it. Today counts while they are open for another half hour. Weekends count only when the hours say so, and
  the days the euro area's banks are closed never do (`money.bank_holiday`: Christmas, New Year, Easter, 1 May). With no open
  day left the usual time stays, and the message says so.
- *One reminder for one thing.* A follow-up whose todo takes the place of an earlier one (`todo_replaces`) changes that reminder instead of
  adding one. All errands that go on from the same first one count, dry runs too. The same words are the same thing. In other words only the
  errand can tell, so when it hasn't said, `finish` goes back once with the reminders that are still open.
- *The next errand.* An `offer` ("Want me to book 19:00 for two?") goes out as a suggestion with the action
  `errand_next`, open for two days or until `offer_until`. Its yes starts a follow-up, not a dry run. That yes only
  starts it: the approvals `guard.py` counts are given by `ask_owner` inside the new errand.
- *No answer in time.* The errand ends, and asks "Still want it?". A yes takes it up again and it asks once more
  before the final step. Another late answer goes through `follow_up_errand`, as `errand_answer` then says.
- *It failed.* The message says why, and whether anything final had been done, then "Try again?", three tries at most.
  Never when the last button had been pressed: it may have gone through.
- *Cut off, or not sent.* The minute tick (`catch_up`) deletes the copy of the browser profile an errand left when the
  computer cut it off, and closes its question, however long ago that was. It tells about one cut off in the last day, and
  sends a result that didn't get through (`told` false in `status.json`).
- *Stopped by the owner.* The chat says so, so no message follows, unless a final button had been pressed.

**The chat.** A question goes out as one message, a screenshot of the page with the question under it, which is a
suggestion ("🧭 Book the table for 4 on Friday at 20:00 at Il-Lampuka? I'll wait until 16:05. (yes / no)"), so a bare yes works as with any suggestion: `answer_suggestion`
passes it on through the `errand` action. A no shows as the suggestion declined. A choice ("the 21:30") or anything
else goes through `errand_answer`, and so does a one-time code, which that tool doesn't repeat and takes out of `said.json`. A question waits two hours, for an owner out with their phone, or as long as the page
holds what it is about; the live view stays open for 30 minutes. Every message, with a picture or without, is noted in
`posted.jsonl`, so the chat's Claude is shown it. The end is a message with the outcome, the summary and the last screenshot, and a line in
`notes/errands.md`. `errand_status` says how it is going and what it is waiting for. Up to 3 run side by side (`AT_ONCE` in chat.py), each on its own
screen; the first takes the browser profile with a lock, and the others get a copy of it in their folder (sign-ins
included), deleted when they end. Each has a short name that heads everything it sends, and the chat's tools take
`errand` (a name, an id or words of the request) when more than one is running. Of several with one name it is the running
one, else the newest; only really different ones are asked about.

**Talking to it.** Anything the owner says about a running errand ("make it 8pm instead", "yes, enter my number and
carry on") goes to it with `tell_errand`, which adds a line to `messages.jsonl` in its folder (or answers the open
question, if there is one: a question that couldn't be sent is closed at once, and the errand is told). The tools server adds unread lines to the end of its next tool reply, and `finish` won't
end the errand over an unread one. A message is never a yes to a final step: that still goes through `ask_owner`. It
ends a yes given before it.
After an errand ends, `follow_up_errand` starts a new one that is told what the last did (its request, outcome,
summary and last 40 steps) and opens its browser on the page where the last stopped; a dry run stays one unless the
chat says otherwise.

**Captchas and sign-ins: the live view.** The errand never solves a captcha, not even a tick, and never types a
password. At either it asks the owner (`ask_owner` kind captcha or signin), and `view.py` starts a small web page
for that one question: on the computer's Tailscale address only (the owner's own devices), behind a random token,
closed as soon as the question is over. It is off until `errand_view = true`, and each phone gives a password once
(`view_password.py`, `black-box errand password`): five wrong ones in a row make it wait. The message tells the owner what to do and carries the link. The page
(`live.html`) holds one WebSocket open. Down it come JPEGs of the errand's screen, from a running `ffmpeg`, only when
the screen changes and only as fast as the phone says it has shown them (a sharper one follows once it is still),
and a map of where the page's text boxes, sliders and captchas are. Up it go touches and typing, as they happen:
one xdotool stays open on the errand's display (`Hand`), so a slider moves under the finger. A tap clicks, a swipe
scrolls, a pinch zooms, and a hold drags, with a magnifier above the finger; on a slider or a captcha a swipe drags
at once. The map is what lets a tap on a text box open the phone's keyboard: iOS allows that only within the tap
itself, before the computer could answer. The page opens zoomed in on the captcha or the sign-in boxes and names the
site it shows, since the errand's browser has no address bar. The display is checked to be the errand's own when
`Hand` opens and before every press, key and scroll. Done answers the question, and so does leaving for 20 seconds
once the check has passed; Give up says no. While the owner is busy in it, the wait is up to 10 minutes longer. What the owner
types is never logged, and since they did it in the errand's browser the page is not reloaded after. This is the one thing in black-box that listens on the
network: only while a question waits, and never on any address but Tailscale's. With no Tailscale the errand ends
with `needs_owner` as before, and `black-box errand browser [URL]` at the computer opens the dedicated browser on
the owner's own desktop to sign in once.

**The owner's sign-ins.** With `errand_signins = true`, as an errand starts, `signins.py` brings the sign-ins from the owner's own Firefox (the
profile its `profiles.ini` names) into the errand browser: cookies, and each site's local storage and small databases
up to 5 MB, where they are newer than what is there. It copies rather than using that profile: Firefox can't open one
twice, and remote control has no place in the everyday browser. The cookie database is read from a copy with its log,
so it works while Firefox is open. Sites signed in to in the errand browser itself stay. Saved passwords, cards and
history are never touched, nor are containers. An errand reads pages that may try to steer it, so what opens other
accounts or holds money stays behind (`KEPT_OUT`: email accounts, banks, password managers, government logins), with
`errand_allow_sites` and `errand_block_sites` to change that. Being signed in changes nothing about final steps: each
still needs a yes. Sign-ins a site keeps only until the browser closes don't come, a site that renews its sign-in
often may ask for it again, and bench runs stay signed out.

**Letting go of the browser at a human check.** Firefox says openly that a program controls it
(`navigator.webdriver`), and many checks fail for that, whoever ticks them. That isn't hidden or made up: at such a
check the errand really does let go (`Desktop.let_go`). Firefox is closed the ordinary way and opened again on the
same hidden display and profile without Marionette, and its own session restore brings back the page, the sign-in and
what was filled in. `form.py` compares every box, and the text around them, with how it was before; what didn't come
back is named, and the errand fills it in again before the owner is asked. It compares once more when the owner says
the check is done, since some pages empty their form later. Then the owner gets the live link, looks the form over and does the check
themselves, each time. It happens at the well-known checks (`CHECK_JS`: Cloudflare, reCAPTCHA, hCaptcha, Arkose),
on a second try at any other, and only for the errand's own single form with the owner there.

Opened again, a check often passes by itself, with nothing to tick. `check_passed` notices: from the answer the check
leaves in the form while the browser is controlled, and after that from what its box says ("Success!", in the
languages of Cloudflare's test widget, or a ticked box at reCAPTCHA and hCaptcha). Then the owner isn't sent the link;
sending still needs their yes. A box in words it doesn't know counts as not passed, and it is believed once a page: if
the errand asks again there, the owner gets the link.

From then on nothing runs in the page. It is read as a screen reader reads it, through Firefox's accessibility
interface: `a11y.py` asks `a11y_reader.py`, a small program run by the system's Python (which has the bindings), and
the answers have the same shape as the ones from the page, so the rules in `guard.py`, the live view's map and
`read_page` go on working. The mouse and keyboard are the hidden display's, as before. The accessibility bus is the
errand's own, in its private folder; the owner's desktop has another. This way of reading doesn't say where a form
goes or which button sends it, so every button that may send something needs the owner's yes, not only the ones whose
name says so, and one yes covers one press. A spot where nothing can be read isn't clicked at all, since a page can
keep a button from this interface. A page out to deceive could still lay such a button over a real link: that can't
be seen from here. A check's frame is only read for whether it has passed, and never clicked. Each question to the reader runs in a fresh
process, because the library behind it now and then waits for itself for ever. `navigate` doesn't work there, and there is no going
back to a controlled browser in the same errand. A yes given before a check doesn't outlast it, since the owner may
press the last button in the live view themselves. `desktop.json` is written again, since the supervisor closes this
Firefox, not the one it started; closing also deletes the saved session, with what was typed.

It needs `at-spi2-core` and `python-gobject` from the system; without them the owner does the check in the controlled
browser, and `black-box doctor` says so. A check may still refuse, for reasons it doesn't give. The errand asks about
one twice at most, Give up ends it with `needs_owner`, and `handover.py` then posts the page's link and what was
filled in (read back from `steps.jsonl`, longer text in a code block to copy), for the owner to do in their own
browser.

**Files in an errand's folder**, each with one writer: `run.json` (the chat; the supervisor adds the deadline as it
starts), `status.json` (the supervisor), `desktop.json` (the supervisor, then the tools server if it lets go of the
browser), `steps.jsonl`, `shots/`, `state.json`, `question.json`
and `result.json` (the tools server), `answer.json` and `stop` (the chat or the bench harness), and `claude.jsonl`
(the session's stream).

**Tests.** `tests/test_errand_runner.py` runs the rules, the tools, the supervisor and the chat's side with a fake
desktop and a fake Claude, in the normal suite. `tests/test_let_go.py` does a whole errand past a stand-in for a
strict check in a real hidden Firefox (`BLACK_BOX_REAL=1`, half a minute), and `tests/test_probe.py` tries what the check
sees of misleading pages in a Firefox without a window (the same setting, ten seconds). `python -m bench errands SCENARIO...` (with `PYTHONPATH=src`) runs
real errands on the bench (see `bench/README.md`) with the real `claude`: a fresh bench, profile and data folder
for each, a browser whose proxy sends everything but 127.0.0.1 nowhere, the harness playing the owner (yes to an
approval, no to a choice in a dry run, the bench's hand-off for a sign-in or captcha), and the bench's grader on
the result.

## Repeat checks

`checks.py`, with one line for each in `checks.json` in the data folder: what is looked for, until when, and when to look
next. The minute tick starts a look as an errand of its own (`runner.launch`), with `check` in its `run.json`, and the
next tick after it ended reads `result.json`.

- *What a look can do.* Its Claude session has a prompt of its own and no `ask_owner` or `report`, so it can't wait for the
  owner, open a live view or send anything. It isn't given the owner's details, and final clicks are refused as in any dry run.
  It gets 40 steps and 10 minutes, and always a copy of the browser profile, so an errand keeps the shared one.
- *How it answers.* `finish(found, ...)` takes one of yes, no, captcha, signin, refused, details, unsure (`ANSWERS`). A yes
  must quote the words on the page that show it, and is sent back once when they aren't there. No code reads its prose.
- *What is told.* Only a yes, once, as an errand's last message with an offer whose yes starts the follow-up errand (which
  asks again before its last step); a site that needs the owner; four looks in a row without an answer; and the end of it.
  These go out between 09:00 and 22:00 where the owner is, and are kept until they got through. After a yes the folder counts
  as one of the owner's errands. Before that `is_check` keeps it out of `errand_status`, the diary and `catch_up`.
- *How often.* 3 looks a day; 2 with more than two weeks to go or no set day; 6 in the last two days, and closer together
  in the last hours. At most 12 a day in all, 5 checks at once, one look at a time, ten minutes apart, starting between
  09:00 and 21:30, at uneven times.
- *Errands come first.* No look starts when two errands run, and one under way is stopped when an errand needs its place.
- *The end.* Two hours before the time itself (the evening before for an early one), so there is time for another plan. Without
  a day it goes on for 30 days, then asks whether to go on.
- *Skipped rounds.* A look cut off by a reboot, or stopped for an errand, is tried later. At Claude's limit all of them wait
  three hours. Neither counts as a failure.
- A look's folder is deleted once there is a newer one, or after two days.

## Taps

`taps.py` sends offers and to-do reminders with `wrong-number notify --react` and keeps in `taps.json` (config folder, 60 days, no
message text) which message is about what. wrong-number runs `black-box tapped added|removed EMOJI POST` for the owner's reactions
only. `tidy`, each minute and after a tap, compares every message with how its suggestion or reminder is now and corrects the marks,
so nothing that settles a thing needs to know about its message. What only the chat can do (the calendar) is kept in `handed.json` and given
to it once by the hook. With an older wrong-number the message goes out with its old words. An errand's last question and messages to
people have no buttons. Nor does a new kind of offer, until it is in `TAPPABLE`.

## Hints

`suggestions.add` asks `hints.taken` whether a kind of offer has gone quiet or is just done. Three noes in a row, or five offers without
a yes, make one quiet; three yeses ask once whether to just do it, for calendar entries and reminders only. A lesson holds only
while its line is in `rules.md`. An event done without asking has the state `auto`: it is handed to the chat with `notify --wake`, and
the `posted` hook gives the chat its id, so nothing from the email is in the prompt.

## Files to the phone

`phone.py` is the only way files should go to the chat. It takes files from where the owner's own are kept, judges the path after
following links, and refuses hidden folders, black-box's settings, state and raw records, and what is or holds a password or a key.
Whatever reads as text is looked through for one, whatever its name says; a PDF, picture or Word file isn't. An email's attachments are held to
the same, and one that is left out is named.
The words that asked for it have to be in something the owner said in the last day.

`papers.py` runs in the minute tick. It works out the moment for each flight, stay and show in the mail facts on the owner's clock,
fetches the email read-only then, and sends its PDF only when exactly one passes the checks: whole, nothing in it that runs, and
the booking and the day in its own text. Otherwise a line of text says the reference and which email it is in.

## Before a trip and after it

`there_and_back.py` joins `trips.spans` into trips and keeps what it said in `trip-messages.json`. What it says is marked as told in
`errands.py`, `money.py` and `mentions.py`, so nothing is said twice. A parcel delivered while the owner is away stays on the list until they are
home, 90 days at most. `evening.py` words the check-in and tomorrow's line from the kept calendar copy, so it needs no Claude run.
`all_clear.py` says no for anything open, old or unreadable.

## Who owes whom

`owed.py` keeps debts and payments in `owed.json` as lines in whole cents, per person and currency, never converted. `owed.own` gives
the owner's part of a receipt to spending and the digest. A payment email settles a debt only when it comes from a known payment
company, matches one name, and is exactly the balance or one item. One that comes within a day of the owner telling of a payment
of that amount is taken for that payment: it settles nothing more, and `who_owes` says so while something is open. "Undo that" takes back the owner's own last change and
keeps what emails settled since; with a name it takes back an email's payment too.

## People

Each person has a note in `people/`: `birthday: MM-DD` (or `YYYY-MM-DD`) and other names under `aka:` in its front
matter, and below that a dated line for each thing you said about them ("Luke started a new job"). The chat adds
those lines with `file_note` when you mention someone, only from what you said. `set_birthday` writes the birthday
and keeps one yearly reminder in step with it. `people.py` reads the notes for the morning brief: a birthday today,
one a week away (from the notes and from calendar entries that are clearly birthdays, each said once), and, when one
of today's calendar events names someone with a note as whole words, the newest one or two lines about them and how
close their birthday is. Nothing about people goes anywhere but these notes.

## Knowing you

`me.md` is a profile of you that black-box keeps up to date. It covers what you do, your projects, the people you
mention, your routines (when you start and stop, what you do at weekends) and what you like. It starts from what
the first pass over your drive, your Diary and your projects shows, and the diarist updates it each Sunday from the
week's journal. Every Claude session in `~/BlackBox` reads it first, so answers come with context, such as knowing
that "the thesis" means the one in `iCloud/Thesis`. It is a plain file, so you can correct it, and corrections stick.

## 5. The diarist

The diarist runs from the minute tick at 23:45. It:

1. runs every sense for the day
2. asks Claude, in a one-off `claude -p` run with no tools, to write `journal/<day>.md` from the events and that
   day's messages (from the chat's own conversation files and the inbox), errands and filings: what you worked on, where you went, what you bought, what you watched, and roughly when you
   started and stopped
3. commits, and writes `timeline.html` again

The page has two parts: "What you did", by Claude, and "Activity", counted in code, so it still says something true when Claude
can't be reached. `timeline.html` shows the first and folds the second away.

When you started and stopped comes only from what you did yourself: messages you sent, time at the computer from
the presence watcher, and the Claude prompts you typed, commits and changed files while you were at it. Agents'
work while you were away is marked so, and calendar entries are plans, so neither counts. While you are there
the watcher says so every ten minutes, so after a crash or a power cut the time before it ends at the last of those. What the scheduled timers did goes in a last section, "The
computer on its own". A reply to the evening check-in that arrives after 23:45, or after midnight, still reaches
that day's page: the diarist reads what arrived before 04:00 the next morning, and at 04:00 the tick writes
yesterday's page again if a reply came in after it was written. A day with nothing of yours
says so without calling Claude.

Then "what did I do last Tuesday?" is a lookup, not a hunt. Questions about days without a page build one on
demand.

## 6. Reminders and nudges

- One systemd user timer runs `black-box tick` every minute. It sends due reminders with `wrong-number notify` and
  runs the brief, digest, check-in, nudge, mail digest, diary, profile and backup when their time has passed, and
  looks for new mail every five minutes. Reminders and job times are files in the data folder
  (`reminders.json`, `schedule.json`). Anything missed while the computer was off runs at the next tick, up to 12
  hours late for jobs (the journal, which sends nothing, up to 36), so a 9 am brief never arrives at 10 pm. A job
  that has never run (a new one, or a new install) starts from its next time and doesn't catch up.
- A morning brief at 09:00, sent every day. Its first line is the day: what is on, what presses, what is close. Below it
  come only details that line hasn't got. A coming date is said when it is new and again when it is close: bills and
  documents to pay 30 and 3 days ahead, things that expire and warranties 30 and 7, returns 2, exams and hand-ins in the
  calendar 7 and 2 (lectures and tutorials never count), and each on its day. Reminders that ask every day by themselves
  are only counted. `mentions.py` keeps what was said in `mentions.json`, written once the brief was sent, so one that
  couldn't go out says it again. `leave_out` puts a thing there for good.
- An evening check-in at 20:00 asks for a few lines about the day, and a nudge at 22:00 asks again only if nothing
  arrived since and you weren't just writing to it about something else. Replies are kept for that night's journal.
- A Sunday digest: what you spent, by category, the bills still unpaid, and the next two weeks. Nothing to say, no digest.
  What you spent is counted over the seven whole days before it, Sunday to Saturday, also when it runs late. What you
  spend on the Sunday itself is in the next one.
- An evening mail digest at 19:30: the mail since the morning brief that wasn't important enough to send at once.
  The brief has the mail since the evening before.
- You change any of these times by asking in the chat ("move the brief to 8", "no brief on Saturdays"). The
  `schedule_job` tool saves the time in `schedule.json`; the minute tick reads it, so no timer is rewritten.
  `black-box schedule` shows each job's time, when it last ran and when it runs next.
- "Not tonight" skips one day of a job (`skip_job`), kept as a list of days in `schedule.json`. Skipping the
  check-in skips that evening's nudge as well.
- **A job that fails** is tried again after 10, 20 and 30 minutes, then given up for that day with one message in plain
  words, between 09:00 and 22:00. The other jobs carry on. A failure in what comes after a sent message doesn't send it again.
- **At boot.** `install-timer` turns on lingering and adds the folder of `claude` to the user services' PATH
  (`at_boot.py`). `doctor` checks both.

### Travel: the owner's clock

- Where the owner is lives in `location.json` in the data folder (`set_location`, `location`), with a history the
  journal reads ("In Tokyo."). No file, or "home", means the computer's own zone. A place is a city or a country
  with one zone (a small table plus the names in the time zone database), or an IANA name. A place on the
  computer's clock (Rome, for a computer in Malta) is kept by name and changes no times. `until` ends a stay: after
  it the owner is home again, and told so.
- Jobs that talk to the owner run at their HH:MM where the owner is: brief, check-in, nudge, mail digest, Sunday
  digest, house report, and any new job. The computer's own jobs keep its clock (`PC_TIME`): the diary at 23:45
  (the journal page is about the computer's day), the backup at 03:00 and the profile.
- Everything stored about runs (`tick.json`) stays the computer's local time. Away, each day's HH:MM in the owner's
  zone is made a real moment (`zoneinfo`, summer time included: a time the clocks skip runs an hour on, one that
  happens twice runs once) and compared with now; the late limits count real hours. At home it is the plain clock
  arithmetic it always was. Each job also records the day it ran for and on which clock (`brief.for`), so a day is
  never run twice, neither when the job gets a later time after it ran nor after a move: flying west, Monday's brief sent in Malta isn't sent again at 09:00 Monday in New
  York.
- A reminder keeps its wall-clock time and its zone (`tz`): "tomorrow at 10" set in Tokyo is 10:00 Tokyo, a fixed
  moment. A repeating reminder moves to the new zone at the same clock time when the owner moves, unless that time
  has passed there, in which case it goes out once as it was and the next follows. Reminders from before travel
  mode have no `tz` and stay on the computer's clock.
- Trips come from the `facts` the mail sorter adds to mail records (flights and stays). `travel.py` only reads them
  (the newest mail about a booking wins; one with the same reference, flight number and route on another day has moved
  it): a check-in message 24 hours before departure or when check-in opens, the
  flights and stays in the brief on a travel day, and on landing in another zone the location moves there and the
  owner is asked "Landed in Rome?". A landing found more than 12 hours late moves nothing, and each flight moves
  the owner once, so a correction with `set_location` sticks.

### The caretaker

- Inside the minute tick, every five minutes (`caretaker.py`): failed runs of the user's systemd timers (black-box's
  own tick and drive reading included) from the journal since the last look, free space on `/` and the home folder
  (under 15 GB, or under 10% on a disk smaller than 150 GB), a presence watcher that crashed (not one simply not running without a desktop), mail
  not read for three hours (not counted in the first 15 minutes after the computer wakes, while the network comes
  back), mail waiting because Claude is unavailable, an iCal address that stopped working, Signal gone quiet, a `config.toml` that can't be read or has a setting of
  the wrong kind, and with `backup_dir` set, no backup in 48 hours (from `backup.json`; the folder isn't looked in).
- Each problem is sent once, once more after 24 hours if it is still there, and cleared with "All fine again". Several found
  in one look are one message. State is in `caretaker.json` in the config folder.
- **Fewer, better messages.** A job that runs at least every 90 minutes, and the tick itself, has to fail twice in a row:
  one missed run puts itself right. A disk that was told about clears only with a fifth more room than the limit. An
  account that `mail.py` has told about isn't told again here. The messages are read on a phone far
  from the computer, so they say what it means and whether there is anything to do, with no commands or paths.
- wrong-number is the only way to the owner. When its service isn't running, or a send fails, the outage is noted;
  the next message that gets through is followed by "This chat was down from ... to ...". Problems found
  meanwhile wait and are sent then. Blips under 30 minutes aren't mentioned.
- The `house` job (Sunday 18:00, the owner's time) sends a short report: whether all is well or what isn't, how long the
  computer has been on, disk, the week's scheduled jobs, the newest backup, mail accounts, and waiting updates from `checkupdates` when it is installed.
- No root, no daemon, nothing listening: it reads `systemctl --user`, `journalctl --user`, `/proc/uptime` and the
  disks, as the user.

### Gaps, and giving way

`silence.py` notes each tick in `seen.json` with the boot's id and the running clock, so only real gaps count and a changed clock
isn't one. A gap at the same hours on two other days of the week is taken as usual and not told. `watching.py` reads what each
part keeps and has no state of its own.

`usage.py` keeps the last `rate_limit_event` of any Claude run and counts runs by job (`usage.job`). `usage.tight()` says whether
the limit is 90% used or used up, and until when. `giving_way.py` decides what waits, in a fixed order: repeat checks, then mail
older than three days and the profile. New mail and errands never wait. A pause is told only when it holds up a check for two hours or more.

## Forgetting a stretch of time

`!forget 10 minutes` in the chat, `black-box forget 10 minutes` underneath (`forget.py`). Unlike the `forget` tool,
which deletes one filing and leaves it in the git history, it keeps nothing and can't be undone. wrong-number runs it
through the chat's own command (`forget = "~/.local/bin/black-box forget"` under `[resident.commands]` in its
config.toml), with Claude stopped: a running Claude would still have the conversation in mind. Claude can't run it.
The time counts back from when the message was sent, and runs up to now. Over a day it asks for a "yes". The minute
timer is held off meanwhile. In order:

- **Errands** begun or still busy in that time are stopped. Once the data folder is done, their folders are deleted,
  with the errand browser's history, form entries and cache. Its sign-ins stay.
- **The stretch** goes into `forgotten.json` in the config folder: from when to when, nothing else. The senses and the
  mail check leave out what falls in one, so the browser, the shell, Claude's transcripts and Gmail don't bring it back.
- **The data folder**: compared with the last commit before it. New files go; changed ones go back, line by line, but
  a line or file deleted since stays deleted; one only moved goes back. Which is which comes from the commits since, one
  by one: a fact deleted and another one added are two of them. In the ledger a row goes by its receipt. Mail, day records, reminders and suggestions
  lose the entries from that time and keep the rest as it is now. `AGENTS.md` and the settings stay. Then everything
  after that commit becomes one new commit, and the old ones are pruned from git, with any `origin` that a restored
  backup left; a branch made by hand goes back to before the time. It is all or nothing: what isn't
  committed yet is committed first, and when a file can't be done, the folder is put back from that commit, nothing else
  is touched and the message names the file.
- **The chat's conversation**: the transcripts of the data folder's own Claude sessions are cut at the last prompt
  boundary before it (a turn under way goes whole), so the conversation carries on from there. Files sent in the chat
  since go too.
- **What is made from it**: presence, the search index (vacuumed), backups made since (deleted, one new one made), a
  journal page written since for an earlier day (written again without it), `timeline.html`.

From the conversation on, each part is on its own: one that fails doesn't hold up the others, and the message says what is
still there.

Not touched: the messages on your phone, the emails in Gmail, other projects' Claude sessions, and the programs' own
histories.

Messages to people (`texts.py`) go through signal-cli, an unofficial program, as a linked device of the owner's own
account; Signal has no device that can only send. The label at the start, the yes to the exact text (posted by the code,
not by Claude, with its Markdown escaped and nothing invisible in it, and checked by `consent.py` as for an email) and `signal_without_asking` (config.toml, so out of the chat's reach) are enforced in code. The minute tick
fetches what came in only while an answer is awaited (24 hours after a message, until the owner writes to that person
themselves), else every six hours to empty the queue, and drops the rest in memory. For the people in `signal_remember` what they and the owner write to each other is kept for 7
days in `signal-kept.json` in the config folder (so in no backup, search or journal), and `messages_with` gives it to the
chat, fetching the newest first. Keys are in `signal/` in the config folder.

## 7. Backup

Backups use what most computers have: `git bundle` (the data folder's whole history in one file, with what you changed by
hand committed first),
encrypted with gpg using a random passphrase kept in the config folder. They are off until `backup_dir` is set,
and the newest 7 are kept. The folder may be a share on another computer, so it is touched only by the backup: it runs at
03:00, up to two hours late and otherwise not until the next night, is encrypted here first, copied at no more than
`backup_mbps`, and named once it is whole. An empty passphrase file stops the backup: gpg would take it. `backup.json` in the config folder has when the last one was made or why it
failed; two days without one is told.

## 8. Repo shape

```
src/black_box/
  cli.py          the commands (`black-box --help`)
  config.py       config.toml, and writing a file whole
  doctor.py       what is wrong, what isn't set up, and how to fix it

  the data folder
  store.py        paths, filing, front matter, the lock, git commits
  redact.py       secrets out, before anything is stored
  scrub.py        the redactor again, over what is stored
  index.py        SQLite FTS5 plus local embeddings, over notes and the daily sense records
  embed.py        the local search model and chunking
  drive.py        the drive catalogue, document text and its search
  forget.py, forgotten.py  forgetting a stretch of time, and which stretches the senses leave out
  backup.py       encrypted backups
  template/       AGENTS.md and the folder skeleton for ~/BlackBox

  the chat
  mcp_server.py   the tools above
  posted.py       what black-box posted, and the hook that gives it to the chat with the rest
  context.py      what else goes with the owner's message: notes, rules, who and where they are
  said.py         whether the owner's words fit a reminder
  consent.py      whether the owner's words are a yes to sending this very email or message
  suggestions.py  things black-box offers to do, done when the owner says yes
  taps.py         reactions under offers and reminders, and what a tap does
  hints.py        offers that go quiet, or are just done, after the same answer three times
  phone.py        the owner's own files, sent to their chat
  wishes.py       wishes about black-box, and telling the owner once that one came true
  lists.py        lists, one line for each thing
  people.py       birthdays, gift ideas, what was said about someone, and who you are seeing today
  owed.py         who owes whom
  papers.py       the ticket or booking at the moment it is needed
  texts.py        messages to people over Signal

  your days
  senses/         git, claude, shell, browser, files, calendar, plex, photos, presence, machine, mail
  presence.py     the presence watcher (Wayland idle notifications, in pure Python)
  diarist.py      journal pages
  timeline.py     every journal day on one page
  profile.py      me.md

  what runs by itself
  jobs.py         what the minute tick runs, and the systemd timers
  schedule.py     reminders and job times
  brief.py        the morning brief and Sunday digest
  mentions.py     what the brief said and when, and what it should leave out
  evening.py      the check-in's question, and tomorrow's early start
  all_clear.py    whether nothing at all is open
  watching.py     what is being watched, for "what are you keeping an eye on?"
  silence.py      when black-box itself was off, and what it caught up on
  caretaker.py    problems with the computer, and the house report
  claude_up.py    whether Claude answers now, and why not
  usage.py        Claude runs counted by job, and how much of the limit is used
  giving_way.py   what waits when the limit is close
  at_boot.py      starting with the computer: lingering, and finding claude

  mail and money
  mail.py         Gmail over IMAP (read-only), sorting, facts, follow-ups, the pushes and the mail digests
  outbox.py       emails from the owner's address, after their yes
  mailreceipts.py receipts that come by email, filed with the others
  bills.py        unpaid bills
  errands.py      parcels and subscriptions (not the errands on websites)
  money.py        what is about to leave the account, and the fixed payments
  loose_ends.py   what the owner waits for from someone else

  calendar and travel
  calendar.py     iCal addresses, or the Google Calendar connector
  ahead.py        the kept copy of the calendar, and answers that follow
  plans.py        plans for the calendar
  trips.py        when the owner is away, and what clashes with it
  there_and_back.py  the message before a trip, and the welcome home
  travel.py       where the owner is, and on whose clock things run
  hours.py, sheet.py  the hours of a job, and the PDF to sign

  errands on websites
  errand_runner/  the headless desktop, the safety rules, the tools, the supervisor, what comes next
  offers.py       errands offered with a message
  checks.py       repeat checks: looking again until it is there
tests/
docs/             USAGE.md, CONFIGURATION.md, DESIGN.md (this file)
scripts/          privacy_check.py, which keeps the owner's real data out of commits
AGENTS.md         project rules
```

- Settings are in `~/.config/black-box/config.toml`. The data folder defaults to `~/BlackBox`.
- Linux comes first and macOS is best-effort. Windows isn't supported yet: file locks, Git's paths and line endings differ
  there, and `forget` left things behind, so `black-box` refuses to start.

## Later

Steam play sessions, a larger search model that knows Maltese (about 2 GB), and places named from photo positions.

## Settled

- **Search uses local embeddings** (fastembed's multilingual MiniLM, about 240 MB), so it works offline and
  finds notes by meaning as well as by words. That model doesn't know Maltese (checked: Maltese queries scored near
  zero), so Maltese text is found by its words only. A larger model that covers Maltese is about 2 GB.
- **Phone photos are in iCloud Photos.** The iCloud Drive mount doesn't include them, so `icloudpd` (an open-source
  iCloud Photos downloader) syncs them to a local folder each night. It signs in with your Apple ID and needs a 2FA
  code about every two months.
- **Plex can run on another computer.** Its history is read over the network with a Plex token kept in the config.
- **The calendar is Google Calendar,** read through the Google Calendar connector on your Claude account, so it
  needs no setup. A private iCal address (`calendar_ics`) works too and costs no Claude run. When it can't be read, its
  last copy is used for a week. When it no longer exists or gives something else than a calendar, the caretaker says so once
  that is still the case an hour later.
- **The morning brief is at 09:00 and the Sunday digest is on.** Both can be changed by asking in the chat.

- **All of iCloud Drive is read** (see Reading the whole drive).

## Setup notes

- Claude Code ignores a folder's `.claude/settings.json` allow rules until the folder is trusted. Run `claude`
  once in `~/BlackBox` and accept the trust question, or black-box's tools ask for permission every time.
