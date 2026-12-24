# Using black-box

What it does, part by part. Talk to it in its chat, in plain words. The [README](../README.md) has the short version
and the installation, [CONFIGURATION.md](CONFIGURATION.md) the settings.

## What you send

- **Filed the same way every time.** Receipts go under `receipts/YEAR/MONTH` with a ledger row, documents under
  `docs/` with their due or expiry dates, and people, things, places and projects get a page each, added to by date.
  Claude decides what something is. black-box's own code decides where it goes.
- **The original is kept,** untouched, in `inbox/`. Nothing is overwritten, and every change is a git commit, so any
  filing can be undone.
- **Lists.** "Add milk", "got the milk", "what's on my list".
- **It learns from corrections.** "No, that's work" refiles it and adds a rule to `rules.md`.
- **And from your answers.** An offer you always turn down stops coming, and one you always accept can just be done from then
  on. It says so once, and one line in `rules.md` holds it. Never for bills, money or failed deliveries.
- **Answer with a tap:** 👍 or 👎 under an offer, ✅ or 💤 under a reminder. Take the tap away to undo it. An errand's last step
  and messages to people still want a typed yes.
- **Gone when you want it gone.** `!forget 10 minutes` in the chat deletes everything it took in during that time, for
  good: files, history, errands, and its own memory of the conversation.

## Asking

- **Search by words or meaning.** "grant money" finds a note about a scholarship. The search model runs on your
  computer.
- **Your whole iCloud Drive.** Every file is catalogued, and the text of documents (PDF, Word, PowerPoint, Excel,
  Markdown, text) is read, so search finds what is inside them. Only documents are downloaded. Videos and archives
  stay in the catalogue.
- **Any email.** What its own records haven't got, it looks for in Gmail itself, archived and sent mail too. "When is
  my piano tuning?" works for an email that came before black-box did.
- **It knows what you mean.** Answer one of its messages in your own words ("I passed that exam", "done 2"): the chat
  is shown what black-box posted before it reads yours, along with your notes on whoever or whatever you name.
- **It knows you.** `me.md` is a profile of you, built from your projects, documents, notes and journal, updated each
  Sunday. Every conversation starts with the gist of it. Write under "Corrections" to fix it.

- **Files on your phone.** "Send me the contract" sends it to the chat. While you're away, what you have saved on the computer
  comes to your phone as well. It only sends files of yours, never one that is or holds a password or a key.

## Your days

- **A journal page each night:** what you did, and when, from the day's commits, Claude Code sessions, shell history,
  web history, changed files, calendar and Plex history. Asking about a day with no page builds one.
- **It knows when you were at the computer** (keyboard and mouse in use). Calendar entries count as plans, and what
  the computer did on its own (scheduled jobs) is listed apart from you.
- **`timeline.html`** has all your days on one page, to read in a browser.

## Reminders and the day

| When | What |
|---|---|
| any time | Reminders, once or repeating. One to do something comes back each day for a week, then weekly, until you say it's done |
| 09:00 | The brief, every day. Its first line says what matters: what is on, what presses, what is close |
| 19:30 | The mail digest, when there is something in it |
| 20:00 | The check-in asks about your day, by what was on, and says if tomorrow starts early. It asks again at 22:00 if you haven't answered. Your reply goes into that night's journal |
| Sunday 18:00 | The digest: what you spent from last Sunday to Saturday, and the next two weeks. The [house report](#the-computer) comes at the same time |

- **Each thing at the right moment.** A coming date is mentioned when it is new and again when it is close, not every
  day; exams and hand-ins in your calendar about a week and two days ahead. "Stop telling me about that warranty"
  takes anything out of the brief.
- **Change the times by asking.** "Not tonight" skips the check-in for one day.
- **Your hours.** For a job or an internship: it asks in the evening check-in, asks once more about a day you missed,
  leaves out public holidays, says each week how you stand, and makes the sheet to sign.

## Calendar and travel

- **Plans go in your calendar.** Mention one in passing ("the plumber's coming Thursday at 3") and it's there, with a
  word when it overlaps something or you'll be away. It goes in your own calendar and black-box adds no guests.
- **It puts two and two together.** It knows your trips from your calendar and your flights, so it says when a parcel
  is due at home while you're away, when a new appointment overlaps something, and when your calendar has an exam at
  home in the middle of a trip.
- **It travels with you.** "I'm in Tokyo" moves the brief, the check-in, the digests and new reminders onto Tokyo
  time, and repeating reminders keep their clock time there. "I'm home" puts it all back. The journal says where you
  were.
- **Flights and hotels found in your mail** give a check-in message a day before departure and a travel section in
  that day's brief. On landing in another time zone the switch happens by itself.

- **Before a trip and after it.** Three days before you leave, one message with the payments, parcels and papers that fall in
  it. When you're back, what is waiting for you.
- **The right paper at the right moment.** The ticket, boarding pass or booking from your mail arrives in the chat when you need
  it, and only when it is surely the right one. Otherwise you get the reference and which email it is in.

## Mail

It never marks anything as read, and an email goes out only after your yes to that exact one.

- **Important mail at once, any hour:** a person writing to you, university or work, bills, deadlines, a delivery gone
  wrong, a security alert, anything asking you to act. It looks every five minutes, in the inbox of each Gmail account
  you add. "Mail from the gym is never important" teaches it.
- **The rest in the brief and the evening digest,** newsletters only as a count. Each email is reported once.
- **What it keeps:** who wrote, the original subject and a one-line summary, never the body (except a receipt's).
- **Dates and answers.** A deadline or an appointment is offered as a reminder or a calendar event ("Add it to your
  calendar? (yes / no)"). Mail someone wants an answer to is mentioned once after two days, and listed in the brief.
  "Draft a reply to Jane" gets a draft in the chat.
- **Emails you ask for.** "Reply to Jane that Tuesday works" or "email the landlord about the boiler": the whole email is posted in
  the chat, with the address it goes to, and goes out from your own Gmail address when you tap 👍 or say yes. It says so when
  answers would go to another address than the email came from, or when you've never written to someone. One person at a
  time, without attachments. It uses the app password the account already has, and the email is in your Sent Mail.
- **When Claude is unavailable,** such as when your usage limit is used up, mail waits and is sorted once it is back.

## Money

- **Receipts in your mail are filed** with the ones you photograph: receipts, paid invoices, orders and refunds, each
  with its PDF, or a copy of the email when it has none. The order, the invoice, the PayPal note and your own photo of
  one purchase count once. A refund is a minus. An amount is filed only if it is printed in the email or its PDF; one
  that isn't clear is left for you to decide. The evening digest has one line: "Filed 2 receipts, EUR 43.20 (Zara,
  Bolt)".
- **"How much did I spend?"** By category or by shop.
- **Unpaid bills** it finds in your mail stay in sight, one line per company, until something shows you paid or you
  say so. One that can't wait (a last warning, a debt collector) is told at once.
- **Subscriptions,** from emailed receipts and your ledger. It warns 3 days before a yearly renewal and the day before
  a free trial turns paid, and tells you about a price rise or a service you pay for on two accounts. The Sunday
  digest says what they cost a month. "I cancelled Netflix" takes it off the list. Amounts are only ever what a
  receipt said.
- **What leaves your account.** Once a month, a few days before the first payment, one message says what is about to
  be taken, how much in all, and until when you can top up. It comes from your subscriptions, monthly bills and unpaid
  bills in the mail, and from what you tell it: "rent is 700 on the 1st". It never sees the account itself.

## Parcels and waiting

- **Parcels** are followed from your mail. It tells you when one is out for delivery, held up (delayed, at customs, a
  missed delivery), waiting at a pick-up point or delivered, in one message when several come together. The brief says
  what arrives today or tomorrow.
- **What others still owe you.** After an errand arranges a return or sends an enquiry, black-box notices when the
  money or the answer comes, and asks once whether to chase it when it is late. "I'm waiting for the landlord to
  answer about the boiler" adds one yourself; "they did" or "forget that one" closes it.
- **What isn't there yet.** "Keep checking the bistro for Friday at 8", or for something to be back in stock: it looks
  a few times a day, says nothing, and tells you once it is there, with the offer to book it.

## Errands on websites

"Book a table for 4 on Friday at 8 at Il-Lampuka" or "get a redelivery for my DHL parcel": black-box does it on the
computer at home, in a browser on a desktop of its own that you never see, by looking at the screen and using the
mouse and keyboard like a person.

- **It asks before anything final** (paying, booking, confirming, cancelling, signing up), with a screenshot, and a
  plain yes or no answers. That rule is in its code, which checks what is really under the mouse before each click,
  not only in what the model is told. It waits two hours for you, and asks once more if you were too late.
- **A login code goes through the chat.** When a site asks for a one-time code from your app, an SMS or an email, the errand asks
  you for it, says which site it goes to, types it in and carries on. Only send one for a site you expect.
- **A QR code to scan with an app comes to you as a picture**, with the name of the site. Scan it from another screen, or on the same phone save it
  to Photos and press and hold the code, which some apps allow. You get a new one when it changes, and the errand carries on
  by itself. Only scan one for a login you asked for.
- **It never types a password, a PIN or a card number, and never solves a captcha.** It fills in the form, opens the
  page again in an ordinary browser that no program controls, and sends you a link to tick the box yourself.
- **Signing in.** With `errand_signins = true` it starts with the sign-ins from your own Firefox (not email accounts, banks,
  password managers or government logins). Where a site still wants you to sign in, it sends you a link to do it from
  your phone. Both are off until you [turn them on](CONFIGURATION.md#errands-from-your-phone).
- **Talk to it while it runs.** "Make it 8pm" is passed on, "stop the errand" stops it, and once it has ended "carry
  on" picks it up where it stopped. When something fails it says why, and "again" tries again.
- **Only looking.** "Check whether they have a table" ends as soon as it knows, and offers to book it.
- **Your part.** What you have to do yourself by a date ("hand it in by 1 April") becomes a reminder, on a day you're
  home if it has to be done there.
- **It offers errands itself.** When a delivery fails, a free trial is about to turn paid, a yearly subscription is
  about to renew or a flight's check-in opens, the message ends with an offer ("Want me to cancel it? (yes / no)").
  The errand still asks you before its final step.

Your details for forms (name, phone, email, address) go in `errand.toml` in the config folder.

## People

- **Birthdays.** "Luke's birthday is 4 March" goes in Luke's note in `people/` with a yearly reminder. The brief says
  so on the day and a week before, and reads birthdays from your calendar too, without saying one twice.
- **What you mention** about someone ("Luke started a new job") is added to their note with the date. When today's
  calendar names someone you have talked about, the brief reminds you: "You're seeing Luke today: started a new job (3
  Dec); birthday was last week."
- **Messages for you.** "Ask Luke if Friday works" goes out over Signal from your own number, always headed as your
  assistant's and only after your yes to the exact text. What Luke answers arrives in the chat.
- **What it sees of your Signal.** As a linked device it is given all your messages. It drops everything but the
  answers of who it has just written to, and for the people in `signal_remember` it keeps a week of your messages with
  them, read only when you ask about them.
- **Who owes whom.** "Split it with Nina" or "I owe Luke 20" is kept item by item and mentioned on the day you see them. Only your
  own share counts as spending.
- **Gift ideas.** "Nina would love a pasta machine" comes back in your own words three weeks before her birthday, once.

## The computer

- **It tells you when something breaks while you're away:** a scheduled job that fails, a disk running out of space,
  mail that stopped being read, a mistake in its settings, a crashed presence watcher or no backup for two days. Once,
  again after a day if it's still broken, and "all fine again" when it clears. A job that runs at least every hour and
  a half has to fail twice in a row first. If the chat itself was down, you hear about it once it's back.
- **The house report** on Sunday at 18:00 is a few lines: whether all is well, how long the computer has been on,
  disk, the week's scheduled jobs, backups, mail and waiting updates.

- **Silence means all is well.** It says so when it was off for hours and what it caught up on, and answers "what are you
  keeping an eye on?".
- **Gives way to your own Claude work.** When 90% of Claude's limit is used, repeat checks, old mail and the profile wait, and go
  on by themselves. New mail, reminders and errands carry on.

## Privacy

- **Secrets are kept out.** Passwords, keys and tokens are removed from everything before it is stored.
- **It stays on your computer.** The data folder has no remote and is readable by you only. Backups are encrypted.
- **Claude reads what it works on.** See [What goes to Claude](../README.md#what-goes-to-claude).

## From a terminal

```
black-box search spare key          # search everything, by words and meaning
black-box day 2026-12-08            # one day's journal page and files (also: today, yesterday; --json for all of it)
black-box timeline                  # write timeline.html: your days, to read in a browser
black-box schedule                  # when each job runs, last ran and runs next (in your time zone when away)
black-box waiting                   # what you wait for from others: list, add, came, dropped
black-box drive --find thesis       # find files on the drive by name
black-box drive --stats             # how far reading the drive has got

black-box doctor                    # what is wrong, what isn't set up, and how to fix it
black-box presence --status         # what the presence watcher last wrote down
black-box signal link               # let it write to people over Signal (also: status, contacts)
black-box errand browser            # sign in to sites in the errand browser (also: status, stop)

black-box mail                      # your mail accounts, and when each was last read
black-box mail add you@example.com  # add a Gmail account (asks for its app password)
black-box mail check                # look for new mail now and print it
black-box mail receipts --since 2026-09-22  # file the receipts already in your mail from that day on (--dry-run)
black-box mail bills --since 2026-09-22     # look for unpaid bills in the mail it has
black-box mail reread --since 2026-09-22    # sort older mail that was skipped before its words were known, quietly

black-box diary --days 7 --keep     # write journal pages for the last week
black-box profile                   # update me.md now
black-box backup                    # an encrypted backup now
black-box calendar                  # read what is due of the calendar's copy again, and answer what was asked

black-box skip checkin              # no check-in or nudge tonight (a date skips that day; --undo)
black-box forget 10 minutes         # forget everything from then, for good (in the chat: !forget 10 minutes)
black-box reindex                   # rebuild the search index from the files
black-box scrub                     # run the redactor again over what is stored
```


`black-box --help` lists them all, and `black-box COMMAND --help` says more about one.
