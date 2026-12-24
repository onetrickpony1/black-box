# Changelog

## Unreleased

### Security
- **A web page can't mislead an errand's check by changing the browser's own functions.** What is under the mouse and in the box
  in use is now read apart from the page's scripts, also inside web components. What a page can still do is in
  `docs/DESIGN.md`. (#12)
- **Return in a text box asks first in two more cases:** when it presses a button that stands elsewhere on the page, and when it
  sends a form that has no button, such as a newsletter box. Search boxes don't ask. (#13)
- **Booking forms and sign-in boxes in another site's frame follow the same rules as the page itself.** A "Confirm booking" in one needs
  your yes, and no password is typed there. When a frame can't be read, a click in it asks first. (#11)
- **"Accept all and place order" needs your yes.** Only the cookie banner's own words are excused, so "Accept all terms" and
  "Buy cookies" ask too. (#41)
- **The copied sign-ins of an errand that was cut off are always deleted,** also when the computer was off for days. (#43)
- **More passwords and codes are taken out.** Those after "passwords:", "pw:", "Passwort:" or "alarm code:", in a sentence ("my
  password's x", "the PIN for my card is 4821"), on the line under "Password", in a table's password column, every one in a
  list ("passwords: x, y and z"), and passwords of several words that begin with "old" or "new". Also SendGrid, PyPI and age
  keys and Stripe's webhook secrets. Run `black-box scrub` once: it clears them from the day records you already have (#62).
- **A password in a text file you send no longer turns up in search.** The file itself is kept as you sent it. The search
  index is made again once by itself, so the first search after updating takes longer. A password in a note's title is taken
  out too (#29).
- **`send_files` looks into more files for a password.** A Markdown file that was filed as a document, a text under any other
  name, and what came attached to an email. An attachment that is left out is named, and you can open it in Gmail (#14).
- **The question before a Signal message shows exactly what is sent.** An address could be hidden behind a link, and invisible
  characters could change how it read (#24).
- **A "yes" that waited while the chat was busy counts from when you sent it.** It could be taken as the answer to an email, a
  message or a reminder question that was posted after it. Needs a wrong-number of the same day; with an older one nothing
  changes (#63).
- **Who sent an email is read from the address in its brackets.** An email could put a payment company's address in its name,
  without quotes, and be taken for that company: it could settle a debt, close something you wait for, or get your reply. The
  address Gmail checks now always counts, also for where a reply goes. An email that names several senders, or none, files
  no receipt, bill or ticket and settles nothing. You are still told about it. (#26)
- **The warning on a bill from someone new is there when it should be.** One friend at Gmail no longer makes every Gmail address
  known, nor does a domain that only ends like another one, a forged email or an unreadable address. It is also there when
  several bills come in one message, and when a stranger writes about a bill you already had. Payment companies and other
  domains that many people share now count by their whole address, so you may see the warning a little more often. (#30)
- **A restored data folder is yours alone, and `!forget` works in it.** The restore steps in `docs/CONFIGURATION.md` now keep other
  users out and take away `origin`, which held the history from before the restore, so that `!forget` left it behind.
  `!forget` now deletes such leftovers itself. For a folder you restored earlier, run `black-box init`, then `git -C ~/BlackBox
  remote remove origin`, and delete `box.bundle`: it is everything without encryption. Every command now also writes files that
  only you can read, whatever the file you sent allowed. (#35)

### Privacy
- **Errands use your Firefox sign-ins only when you say so.** `errand_signins` is now off by default. To keep it as it was, put
  `errand_signins = true` in `config.toml`.
- **The live view on your phone is off by default and has a password.** `errand_view = true` turns it on. Each phone asks for the
  password once, and `black-box errand password` shows it.
- **Real data can't slip into a commit.** `scripts/privacy_check.py` compares a commit with your own data folder and stops one
  that has something of yours in it.

### Polish
- **One message, not two.** When black-box has posted an email or a message with its question, the chat adds nothing to it. With
  `own_posts = true` in wrong-number's config.toml its messages have no "Message from a program on your computer" above
  them. Both need the wrong-number of the same day: with an older one the chat says "[quiet]".
- **Chat.** A plain "yes" about a reminder is enough, however the chat asked, and a new place or time changes the reminder
  instead of adding a second one. "Done" to a repeating reminder says when it is next and never ends it. The chat knows the
  time where you are. "Undo that" also brings back something deleted, and a fact you ask to forget goes from everywhere it was
  filed. "Got the milk, eggs and bread" ticks off what is on the list and says what isn't. A typo in a name still finds the
  person on Signal, always after your yes. The same document sent twice is filed once. "Actually yes"
  takes up an offer you turned down up to six hours ago. For an existing data folder, copy in the
  new `AGENTS.md`.
- **Brief and reminders.** What is over is left out, a trip says until when, and an early train or flight is said the day
  before. Reminders due in the same minute are one message, and a deadline's reminder keeps its date instead of "tomorrow".
  A reminder with a time in its words is said with its own time first.
- **Travel.** Check-in messages and "Back home?" wait for the morning, connecting flights on one booking give one message, and a
  change of planes no longer counts as landing. Away from home, the Sunday digest and calendar answers use your clock.
- **Sunday digest.** Refunds are shown as money back, not as negative spending.
- **Mail.** Messages start with who and what, and name the account only when there are several. The evening digest says in its
  first line who wrote and whether anything matters, and leaves out sign-in links, filed receipts and parcels you were told
  about. An inbox that can't be read is told once it lasts, then every three days, and again when it works.
- **Parcels and money.** No "out for delivery today" a day late and no impossible expected days. A parcel to collect or customs
  to pay by a day is one message. Amounts written "12,50" are read right, and an amount that isn't in the email is never used.
  The monthly payments message starts with the amount, and spending is added up with refunds taken off.
- **Errands ask you for a login code and type it in.** When a site wants the code from your app, an SMS or an email, the errand
  asks for it in the chat, names the site, and carries on with what you answer. Until now it refused every code and sent you to
  the live view. Only a code you gave to that question is typed, on that site, for ten minutes, and it isn't kept. Passwords,
  PINs, card details and captchas are never typed, as before, and the last step still needs your yes. An errand also no
  longer says that a site turned something down when black-box itself didn't type it. For an existing data folder, change one
  line in its `AGENTS.md`, under "Errands on websites": `errand_answer` when it waits on a question ("the 21:30", a code).
- **A follow-up no longer inherits what an earlier errand couldn't do,** and an errand doesn't send you to the live view to type in a login
  code that it can type itself.
- **Errands show you a QR code to scan.** When a login shows a QR code for an app of yours, the errand sends it to you, large and by
  itself, with the name of the site. When the page shows a new one you get that, and once you have scanned it the errand carries on by
  itself. The picture isn't kept.
- **A link into the DigiD app, for when your phone is your only screen.** Off by default: `errand_digid_link = true` turns it on. It
  comes beside the QR code of a DigiD login, after you gave the errand the code from the app. Opened this way the app doesn't have you compare the
  letters, so check that it names what the message names before you give your PIN. When the page's code holds the app's letters,
  they have to be the ones you gave. The link comes right after the picture. If your phone's browser then says that you have to log in
  again, ignore that: the errand carries on.
- **A reminder to phone or visit somebody comes on a day they are open.** An errand passes on the opening hours the page gives, else it counts on
  weekdays from 09:00, and Christmas and New Year don't count. A follow-up no longer adds a second reminder for the same thing in
  other words.
- **An errand can ask which way you log in** ("with the app, or with an SMS code?"). That was taken for asking for the code.
- **Errands.** A yes covers only the price you were told: if the button says another amount, it asks again. A long errand says
  once that it is still going. A repeat check that gets stuck on a human check, a sign-in or your details offers to look with
  you there. The live view says when it is loading, when the connection drops, when the check has passed and when it is about to
  close. Done works on a bad connection, and leaving after the check has passed counts as done.
- **The computer.** Messages about it say what a problem means and whether there is anything to do. Several come as one, and a
  job that runs all the time is told about only when it fails twice in a row. A mistake in `config.toml` is told in the chat.
  When mail can't be read for hours or Claude is signed out, it says what that means for you, without error text or commands.
- **Search** leaves out words that say nothing and finds other endings. A damaged index is made again by itself.
- **Command line.** `black-box doctor` puts what is wrong first and exits with 1 when something is. `backup` exits with 1 when
  none was made. `day` prints a page to read (`--json` for the records). `timeline.html` fits a phone and starts each day with
  what you did.
- **Safer files.** The computer checks, journal and backup write their files whole, so a crash leaves the old version. An empty
  backup passphrase file stops the backup.

### Features
- **It sends an email for you, after your yes.** "Reply to Jane that Tuesday works" or "email the landlord about the boiler": the
  whole email is posted in the chat with the address it goes to, and 👍 or a yes sends it from your own Gmail address, in the same
  thread. It warns when answers would go elsewhere than the email came from, or when you've never written to someone, and
  never sends one twice when the connection breaks. For an existing data folder, copy in the new `AGENTS.md`.
- **A tap is an answer.** What black-box offers has 👍 and 👎 under it, and a reminder of something to do has ✅ and 💤. Taking
  the tap away undoes it where that is possible. A mark shows how each one ended, also when you typed the answer. Needs a
  wrong-number with `on_reaction` (see Install); without it, messages read as before.
- **It takes a hint.** After three noes in a row, or five offers without a yes, black-box stops making that kind of offer and
  says so once. After three yeses it asks whether to just do it. Never quiet about money or failed deliveries.
- **The evening looks ahead.** The check-in says when tomorrow starts early, and for a journey or an exam. The morning brief
  leaves early starts to it, except journeys.
- **The check-in asks about your actual day.** It names one or two things you did, or only asks for more when you've told it.
- **Before a trip and after it.** One message three days before you leave with what falls while you're away, and a welcome home
  with what is waiting and what the trip cost by your receipts.
- **The right paper at the right moment.** The ticket, boarding pass or booking arrives in the chat when you need it, and only when
  it is surely the right one. Otherwise you get the reference and which email it is in.
- **Who owes whom.** "Nina owes me for this" or "split it with Sam": the sum is kept item by item, mentioned on the day you see
  them, and only your own share counts as spending.
- **Gift ideas come back in time.** Something a friend would love, in your own words, about three weeks before their birthday.
- **Files on your phone.** A new tool sends only files of yours to the chat. While you are away, what you have saved on the computer
  comes to your phone too, attachments included. For an existing data folder, copy in the new `AGENTS.md` and take
  `Bash(wrong-number send:*)` out of `.claude/settings.json`: with it the chat can still send any file.
- **Silence you can trust.** After more than two hours in which nothing ran, one message says from when to when, what was caught
  up and what didn't go out. "What are you keeping an eye on?" has one answer. The brief says "nothing open" when no bill,
  answer, to-do or parcel is open and everything could be read.
- **It gives way to your own Claude work.** When 90% of Claude's limit is used, repeat checks, old mail and the profile wait and go on
  by themselves. The Sunday house report counts black-box's own Claude runs.
- **Your wishes get an answer.** One you passed on is told once in the brief when it is there. `black-box wishes` lists and ticks them.
- **Say a plan and it's in your calendar.** "Meeting Nina at 10 tomorrow" or "the plumber's coming Thursday at 3" becomes an event in
  your own calendar, with a word only when it clashes: "In your calendar: Nina, Wed 10:00. It overlaps Dentist at 10:30."
  "It's moved to 11" and "that's off" work too. Without the calendar it becomes a reminder. The chat needs permission for the
  Google Calendar tools `create_event`, `update_event`, `delete_event` and `list_events`. For an existing data folder, copy in the new `AGENTS.md`.
- **The hours of a job or internship.** On working days the evening check-in also asks "Hours today, and on what?". Each
  week is added up ("Week 2: 16 h, 36 of 500. Wednesday's public holiday didn't count, so you're 4 behind."), and "hours sheet"
  gives a PDF to sign. Set it up by telling the chat the period and the hours. For an existing data folder, copy in the new `AGENTS.md`.
- **Calendar questions are answered at once, up to a year ahead.** "Any biology exam before April?" used to read the
  whole calendar while you waited, nearly three minutes. black-box now keeps a copy of the last two weeks and the coming year,
  renewed in the background. When the copy isn't enough, you get what it knows straight away and the full answer in a
  second message.
- **black-box remembers what you are waiting for.** A refund, an answer to an enquiry, or "I'm waiting for the landlord to
  answer about the boiler". It says so when it comes ("✅ Example Shop refunded the kettle, EUR 18.40."), asks once when it
  is late ("Chase it?"), and after that only lists it on Sunday and when you ask "what's still open?". A yes starts an
  errand on the company's site, or writes an email for you to send. Errands leave these behind by themselves, and a
  refund's days begin once you've handed the parcel in. A charge that comes after a cancellation is told too.
  `black-box waiting` lists, adds and closes them. For an existing data folder, copy in the new `AGENTS.md`.
- **"Keep checking the bistro for Friday at 8."** For a table, a ticket, an appointment, something back in stock or a price under a
  limit: black-box looks a few times a day, says nothing, and tells you once it is there, with the offer to book it. An errand
  that found nothing free offers it by itself. "What are you checking for me?", "make it any time after 7" and "stop checking the
  bistro" work too. It stops, and says so once, when the time for it runs out, when the site wants something only you can do (a
  human check, signing in), or when it can't get an answer four times in a row. For an existing data folder, copy in the new
  `AGENTS.md`.
- **What is about to leave your account, once a month.** A few days before the first payment: "💳 Leaving your account 5 to
  15 May: internet, rent and two film plans, EUR 812.00 in all. Internet bounced on 15 Apr, so top up by Mon 3 May."
  Unknown amounts are named, never guessed. Tell it what isn't in your mail ("rent is 700 on the 1st") and ask "what leaves
  my account this month?". For an existing data folder, copy in the new `AGENTS.md`.
- **Mail that comes while Claude is unavailable is sorted later.** It used to stay unsorted for good when the usage limit
  was used up. Now it is tried again, important mail still alerts you, and you hear once that mail is waiting.
- **A regular job that fails is tried again** after 10, 20 and 30 minutes. If it still fails, you hear once which job it was.
- **Starts with the computer.** `black-box install-timer` lets the timers run before you log in and makes sure they can find
  `claude`. `black-box doctor` says when either is missing.
- **`!help` lists what you can say.** `src/black_box/help.md` has it, by what you want to do. In wrong-number's `config.toml`, put
  `help = "PATH/help.md"` in black-box's `[[resident]]` table.
- **"Reply to Sam."** For the people you list in `signal_remember`, black-box keeps the last 7 days of your Signal messages with
  them on your computer, and reads them only when you ask about that person.
- **Messages to people over Signal, as your assistant.** "Tell Luke I'm late": black-box shows you the exact text, sends it from
  your own number after your yes, headed "🤖 Sam's assistant:", and passes on what they answer for a day. People you list
  in `signal_without_asking` are written to at once. Needs [signal-cli](https://github.com/AsamK/signal-cli) and
  `black-box signal link`. For an existing data folder, copy in the new `AGENTS.md`.
- **Backups go to another computer without bothering it.** They run at 03:00 and never by day, no faster than `backup_mbps`,
  and nothing looks at the backup folder in between. A single missed night sends no message; two do.
- **Questions about your calendar are answered at once, from all your calendars.** "When's my next exam?" used to miss a timetable that is a calendar of its own.
- **The chat has what it needs before it reads your message.** The notes about the people, projects and things you name
  come with it, and at the start of a conversation your own rules, who you are, and where you are and until when. Old
  messages of black-box's say what became of them since ("done", "paid"), so they aren't told as news. For an existing
  data folder, copy in the new `AGENTS.md`.
- **Photos and files are kept as they arrive**, before Claude does anything, so they can't be lost and are filed sooner.
- **Lists.** "Add milk", "got the milk", "what's on my list": one line for each thing, ticked off where it stands. Older
  lists that say things twice are tidied at the next change.
- **"Done 2".** Reminders that arrive together are numbered, and "the 2FA one" is enough when black-box asks which. The
  brief and the reminders no longer repeat your own words when something is ticked off.
- **Faster at each new topic.** The chat has its tools from the start instead of looking each one up, about a second
  less each time. New data folders have it; for an existing one, run `black-box posted --install`.
- **Say what bothers you.** "Too many questions" becomes a rule the chat follows from then on. What it can't change
  itself goes on a list for whoever builds black-box, `notes/wishes-for-black-box.md`; it never changes its own code.
- **Money spent without a receipt counts.** "12.50 at the barber" goes in the ledger as well.
- **Shorter answers, and a shorter `AGENTS.md`**: 5,700 characters instead of 14,700.
- **A morning brief worth reading.** Its first line says what matters today, and nothing is said twice. A coming date is
  mentioned when it is new and again when it is close, not every day. Exams and hand-ins in your calendar are seen a week
  and two days ahead. The sentence about yesterday's commits is gone.
- **"Stop telling me about that"** works for anything black-box brings up: a warranty, a return, a parcel, a
  subscription, an email waiting for an answer. It stays filed, and "tell me again" brings it back. For an existing data
  folder, copy in the new `AGENTS.md`.
- **Bills: one line per company, one answer for all.** "Not mine" or "stop telling me" drops every bill of that company
  and keeps later ones quiet. "I paid the 45 one" settles just that. A bill that can't wait is told at once, also when
  it is found in older mail. "What's due?" has unpaid bills too, overdue first. `black-box mail bills --told` marks
  the bills on the list as ones you know about.
- **The last day to take something back** is its own thing now, not a warranty, and is mentioned two days before.
- **Calendars that are someone else's** can be left out of everything by telling the chat ("those lectures are Sam's"). An
  event that is in several calendars shows once.
- **The journal and your profile know what you did by phone:** what you wrote to black-box, its errands and what was
  filed that day. The profile asks at most three questions, and none that your notes answer.
- **A shorter Sunday digest:** what you spent, unpaid bills and the next two weeks, instead of commits and file names. The
  22:00 nudge stays away while you are writing, and an evening with only newsletters sends no mail digest.
- **Undo right after a yes.** A reminder set by saying yes to a suggestion can be taken back straight away. Closing a bill
  takes back open suggestions about it.
- **Mail in Dutch is read as well as mail in English.** Parcels, bills, reminders and bookings in Dutch were skipped as
  bulk mail; adverts still are. `black-box mail reread --since 2026-09-22` goes back over the older ones, quietly.
- **One matter, one message.** Several parcels in one round, or several emails from one sender, are one message, with
  any reminder question in it. A failed payment that goes through within ten minutes isn't told, and an evening with
  only newsletters sends no digest.
- **Parcels at a pick-up point.** "Going to a pick-up point" and "Ready to collect", with where and until when. After
  a missed delivery black-box waits half an hour for the carrier before it offers to arrange a new one.
- **The subscriptions list is right.** It is kept per company, account and plan or domain, fills itself once from older
  mail, leaves out failed payments and takes off what an email says was cancelled. It says once when you pay for the
  same service on two accounts, and the morning brief warns the day before a charge when the last payment bounced.
- **Asking for important mail shows what came after it**, so a warning that was settled later isn't given as open.
- **Errands take care of what comes next.** What you have to do yourself by a date becomes a reminder by itself, and waits
  until you're back from a trip when it can only be done at home. When there is a next errand, it offers it ("Want me to
  book 19:00 for two?"): yes starts it, and it still asks before the final step.
- **Errands ask less, and more plainly.** "Check whether..." ends as soon as it knows. The ask comes first in a question,
  with the free alternatives it passed over, under the picture instead of in a second message, and it says until when it waits: two hours instead of
  30 minutes. If you were too late it asks whether you still want it.
- **"Again" tries an errand again.** A failure says why in plain words and whether anything was sent, and offers another
  try, but not when the last button had been pressed. One that the computer cut off is told too.
- **Errands with the same name no longer get in the way.** The running one is meant, else the newest.
- **Some sites' last button couldn't be pressed.** On a form with a box named "action", as many sites have, the check
  before a final click failed and the errand gave up.
- **The chat knows how an errand ended.** Results and progress sent with a picture weren't shown to it. For an existing
  data folder, copy in the new `AGENTS.md`.
- **A reminder isn't ticked off on a guess.** "I set up 2FA tonight" was once taken to be about the wrong account. Now
  your own words have to name what the reminder is about, or answer the one just sent. If they don't, it changes nothing
  and asks which you mean, and a plain "yes" settles it. News about a reminder, like another address, just goes in. Two things to do are two reminders, so finishing one leaves the other alone. What was ticked
  off, and the words it was ticked off for, are in the next reminder or the morning brief: say it's wrong and it comes
  back. For an existing data folder, copy in the new `AGENTS.md`.
- **Reminders keep asking until it's done.** One for something to do was sent once and then forgotten, done or not. Now it
  comes back at the same time each day, and once a week after the first week, until you say "done", "later" or "stop
  asking". Appointments and repeating reminders are sent as before. For an existing data folder, copy in the new
  `AGENTS.md`.
- **The chat knows what black-box told you.** Reminders, alerts and questions black-box posts by itself never reached the
  chat's Claude, so "I passed that exam" after an alert about it meant nothing to it. Now it is shown them with your
  next message. For an existing data folder, run `black-box posted --install` once and copy in the new `AGENTS.md`.
- **"I don't have that one."** Say so about an event in your calendar and black-box leaves it out of the brief and its
  checks from then on, without touching the calendar.
- **`!forget` and lists.** Going back over the parcels, subscriptions and bills lists could leave a broken file behind.
- **It checks new things against your trips and your calendar.** It knows when you are away from your calendar and the
  flights in your mail, and says so when a parcel is due at home then (offering to move the delivery, where it can),
  when an appointment confirmed by email falls in a trip or overlaps something, and when your calendar has something in
  person at home during a trip. If you have calendars that are someone else's, name them in `calendar_others` in
  `config.toml`.
- **Unpaid bills stay in sight.** Payment reminders, failed direct debits and debt collectors' letters in your mail go on
  a list in the morning brief until an email or a receipt shows it was paid, or you say so ("Voltix is paid"). It never pays
  anything. `black-box mail bills --since 2026-09-22` looks through older mail. For an existing data folder, copy in the
  new `AGENTS.md`.
- **It says when it couldn't read your calendar**, in the brief and in the chat, instead of "nothing on".
- **Emails that are only HTML are read properly.** Some have a plain part that only says "your email program doesn't
  show HTML", and that was all black-box saw.
- **It can search your whole Gmail.** black-box only had the mail that came since each account was added, and could say
  an older email didn't exist. Now it searches Gmail itself (read-only, archived and sent mail too) before saying
  so, and it knows from which day its own records start.
- **Receipts that come by email are filed by themselves.** They go in with the ones you photograph, with the PDF or a
  copy of the email, and count in what you spent. Several emails about one purchase, or your own photo of it, count
  once, and refunds are a minus. A second photo of a receipt isn't counted again either: when it looks like one filed
  before, or has the same day and amount under another name, black-box asks whether it is a different one. The evening mail digest says how many were filed, and names any whose amount isn't
  clear. `black-box mail receipts --since 2026-09-22` goes back through older mail (`--dry-run` only shows what it
  would file). For those emails black-box now keeps the text, which it never did before: `mail_receipts = false` in
  `config.toml` turns it all off.
- **Errands offered to you.** Some messages now end with a question, and "yes" starts the errand: "Want me to arrange a
  new delivery?" after a failed delivery, "Want me to cancel it?" before a free trial turns paid or a yearly
  subscription renews, and "Want me to do it?" when check-in opens for a flight. The errand still asks again before
  its final step. It never uses an address from the email, which could be a scam: it goes to the company's own site. A
  subscription it cancelled comes off the list. For an existing data folder, copy in the new `AGENTS.md` from
  `src/black_box/template/AGENTS.md`.
- **Captchas and sign-ins from your phone.** When an errand meets an "I'm not a robot" check or a sign-in, it
  sends you a link straight away ("Please tick 'I'm not a robot' on the booking page"). The link opens a live
  view of the errand's browser, zoomed in on what needs doing: tap to click, swipe to scroll, pinch to zoom, hold
  to drag. Tapping a text box opens the phone's keyboard. Then tap Done and the errand carries on. It works only on your own devices on Tailscale, only until that question is over, and only with
  `errand_view = true` and a password you give once on each phone. Nothing you type there is kept. The errand itself still never solves a captcha.
- **Errands are signed in where you are.** Each errand starts with the sign-ins from your own Firefox, so it can use
  your accounts on booking, shop and delivery sites. Your profile is only read, open or not, and nothing in your
  Firefox changes. Saved passwords, cards and history don't come along, and neither do email accounts, banks,
  password managers or government logins: `errand_allow_sites` in `config.toml` lets one through,
  `errand_block_sites` keeps more out, `errand_signins = true` turns it on.
- **Strict human checks no longer refuse the errand because a program controls its browser.** At an "I'm not a robot"
  check the errand lets go: it opens the page again in an ordinary Firefox, with the form still filled in, and sends
  you the link. You look the form over and tick the box yourself. If the check has passed by itself by then, it skips the
  link and only asks before sending. After that it reads the page the way a
  screen reader does, and asks before every button that may send something. It needs `at-spi2-core` and
  `python-gobject`, which most Linux desktops have; `black-box doctor` says if they are missing.
- **`!forget 10 minutes`** in the chat makes black-box forget everything from that time, for good: what you filed and
  said, reminders, mail summaries, errands and their screenshots, when you were at the computer, the search index,
  the git history and any backup made since. The chat's own conversation is cut at the same moment and carries on from
  what came before. Things changed in that time go back to how they were; things deleted stay deleted. Tonight's
  journal leaves that time out too, whatever the browser, the shell or Gmail still have. "2 hours", "half an hour"
  and "today" work; more than a day asks for a "yes" first. The messages on your phone and the emails in Gmail stay.
  `black-box forget` does it; wrong-number runs it (see DESIGN.md, Forgetting a stretch of time).
- **Shorter messages at the end of an errand.** You get its name and the result in a line or two, without your own
  request or the filled-in form read back to you. The details are kept: ask "what did it put in the form?".
- **When a site's human check still refuses** ("Verification failed", even though you ticked it), the
  errand stops and sends you the page's link with everything it had filled in, ready to paste in your own browser.
- **Errands take screenshots about ten times faster**, where ffmpeg is installed (each step takes one).
- **The chat can read a whole email.** black-box still keeps only a one-line summary of each email, and the chat
  answers from it when that's enough. Ask for details ("what's the booking reference?", "what does it say
  exactly?") and it fetches the whole email from Gmail again, read-only, with the names of its attachments
  (`read_email`). Nothing of it is kept. Booking codes and references stay in; one-time codes are taken out of
  sign-in and verification mail only.
- **Several errands at once.** Up to three errands run side by side, each in its own browser, so a new one starts
  straight away instead of waiting. Each has a short name ("Umi", "Omar enquiry") that heads everything it sends,
  and what you say goes to the right one.
- **More of what you'd ask the chat has a tool.** "Make that reminder 9 instead" (`change_reminder`, keeping how it
  repeats), "forget that rule" (`drop_rule`, for filing and mail rules), "that's wrong about me" (`correct_profile`,
  a line under Corrections in `me.md`) and "what's due this month?" (`due_soon`). `errand_status` now gives the last
  few steps and the newest screenshot, for "what did the errand do?" and "send me the screenshot again".
  `reminders` gives each one's time on your clock where you are, so a reminder set at home isn't read out in home
  time while you're away.
  `black-box doctor` says when the data folder's AGENTS.md is older than the tools, since `init` never updates it:
  copy in the new one from `src/black_box/template/AGENTS.md` so the chat knows about these and about `find_file`
  and `set_brief_voice`, which it wasn't told of before.
- **Talking to a running errand.** Anything you say about an errand while it runs ("make it 8pm instead", "yes,
  enter my number and carry on") reaches it at its next step, and once one has ended, "carry on" or "now book it"
  picks it up where it stopped, knowing what it did, instead of starting over.
- **Errands on websites.** `run_errand` ("book a table for 4 on Friday at 8 at Il-Lampuka", "get a redelivery for
  my DHL parcel") does the errand itself, by computer use: one Claude session on your subscription looks at
  screenshots of a dedicated Firefox on a headless KWin desktop of its own and works its mouse and keyboard. Final
  steps (paying, booking, confirming, sending, cancelling, signing up, accepting an offer, changing a plan) need
  your yes in the chat, enforced in code: each click declares whether it commits, and the element under the cursor
  is read from the page before the click, so a final-looking button is refused without a yes either way. Card
  numbers (by the Luhn check), passwords, PINs and one-time codes are never typed and captchas never solved; sign-in
  walls end the errand with what you need to do (`black-box errand browser` opens the dedicated browser for that at
  the computer). Questions arrive as suggestions with a screenshot, progress and the end with screenshots too;
  `errand_status`, `stop_errand` and `errand_answer` go with it. Every step and screenshot is kept in `errands/` in
  the data folder, out of git. Your details for forms go in `errand.toml` in the config folder, and
  `errand_model` in `config.toml` picks the model (default `sonnet`). Needs `kwin_wayland`, Xwayland, `xdotool`,
  ImageMagick and Firefox. The data folder's `AGENTS.md` comes from the template only for new folders: add the
  errand lines to yours by hand.
- **Real errands against the bench.** `python -m bench errands SCENARIO...` runs the errand runner with the real
  `claude` on the bench's fictional sites, offline, playing the owner, and grades each run.
- **The morning brief as a voice note.** `brief_voice = true` in `config.toml`, or asking the chat (the
  `set_brief_voice` tool), sends the brief as text and as a voice message read aloud. It needs a wrong-number with
  `notify --voice` and its voice extra; an older wrong-number sends the text alone.
- **Filing.** `keep`, `file_note`, `file_receipt`, `file_doc` and `remember` file what you send into a folder of
  Markdown files, with a receipts ledger. Nothing is overwritten and every change is a git commit.
- **Search.** `search`, `day` and `spend` find what was filed, by words, date, folder or spending category.
  Search also covers each day's raw record (every web page and command, and the prompts that started each Claude
  session), by words, so "when did I look at that monitor?" finds the page and the time. `day` works for future days too, with calendar events and reminders.
  Search also works by meaning, with a model that runs on your computer (about 240 MB, downloaded once): "grant
  money" finds a note about a scholarship. Maltese is found by its words only.
- **`black-box init`** sets up the data folder with its instructions for Claude, its MCP server and its git repo.
- **The Sunday digest names the drive documents you changed** that week, and asking about a day lists that day's.
- **`black-box scrub`** runs the redactor again over the stored day records, for when it learns a new kind of
  secret. `inbox/` is only counted, never edited, and git history keeps the old text.
- **`black-box timeline`** writes `timeline.html`, every journal day newest first with a filter box, to open in a
  browser. Nothing is served: it's a file in your data folder, left out of git.
- **Photos.** With `photos_dir` set to a folder your phone's photos sync to, the journal knows when you took photos
  and, from their GPS positions, where.
- **Calendar and Plex.** The calendar comes from your Claude account's Google Calendar connector with no setup
  (one small Haiku run, about a cent, cached for 15 minutes), or from `calendar_ics` addresses if you set them.
  Today's events, recurring ones too, are in the morning brief and the journal, and `calendar_events` lets Claude
  look further. With `plex_url` and `plex_token` set, the journal says what you watched.
- **Encrypted backups.** With `backup_dir` set, each night at 03:30 the whole data folder (every version of every
  file) is saved as one gpg-encrypted file, keeping the newest 7. `black-box backup` makes one now.
- **Corrections.** `refile`, `recategorise` and `forget` fix a filing, and `add_rule` keeps the lesson in
  `rules.md`. The inbox and setup files can't be changed this way.
- **Reminders.** `remind` sends a message to the black-box chat at a set time, once or repeating (daily, weekdays,
  weekly, monthly, yearly). A reminder missed while the computer was off arrives late and says when it was due.
- **Morning brief, Sunday digest and evening check-in.** The brief at 09:00 opens with yesterday in a sentence,
  then lists today's calendar, reminders and bills, documents and warranties due in the next 30 days. On a day with
  nothing on, it still arrives and says so. The digest on Sunday at 18:00 sums up the week's spending, commits,
  Claude sessions and filing. At 20:00 the check-in asks for a few lines about the day, and at 22:00 it asks once
  more if nothing has arrived since; the night's journal reads the reply. Change any of them by asking ("move the
  brief to 8"), or turn one off.
- **When you were at the computer, and what it did on its own.** A small watcher (`black-box presence`, started by
  `install-timer` as `black-box-presence.service`) writes down when the keyboard and mouse go quiet for 5 minutes
  and when they're used again, through the desktop's idle notifications (Wayland, such as KDE Plasma). It reads no
  keys. The journal now dates your day from that and from things you do (the prompts you type to Claude, commands,
  web pages, messages, and commits made while you are at the computer), never from calendar entries, which count
  as plans, or from scheduled jobs. Commits and sessions while you were away are marked as such, not counted as
  yours. A new `machine`
  sense reads your systemd user timers' runs from the journal, and the page lists them under "The computer on its
  own". A file changed while a job was running is credited to that job. A day with nothing of yours gets no
  summary.
- **Travel mode.** `set_location` ("I'm in Tokyo", "back home on the 4th") and `location` keep where you are in
  `location.json`, with a history the journal reads. The brief, check-in, nudge, mail digest, Sunday digest and
  house report run at their times where you are, summer time included, and no day's brief comes twice when you fly
  west; the diary, backup and profile stay on the computer's clock. "Tomorrow at 10" means 10 where you are, kept
  as that moment; repeating reminders move with you at the same clock time. Reminders set before this have no time
  zone and stay on the computer's. Flights and stays from your mail give a check-in message a day before departure,
  a travel section in the brief, and a switch to the new time zone on landing ("Landed in Rome?"). `black-box
  schedule` says which zone the times are in when you're away. The "I'm in X" hints in the data folder's
  `AGENTS.md` reach new data folders only; the tools describe themselves either way.
- **Caretaker.** While you're away the computer tells you when something needs you: a failed systemd timer run
  (from the journal, every five minutes), low disk space on `/` or the home folder, a crashed presence watcher,
  mail not read for three hours, or no backup for two days. Once each, again after a day, and "all fine again"
  when it clears. When wrong-number was down, the next message that gets through says from when to when. A new
  `house` job sends a short house report on Sunday at 18:00.
- **"Not tonight."** `skip_job` (and `black-box skip JOB [DATE]`) skips a job on one day without turning it off.
  Skipping the check-in skips that evening's nudge too, and `--undo` (`undo=true`) brings it back. Skipped days
  are kept in `schedule.json`. The hint in the data folder's `AGENTS.md` reaches new data folders only; the tool
  describes itself, so the chat finds it either way.
- **`black-box schedule`** lists each job with its time, when it last ran and when it runs next (and any skipped
  days), and the `schedules` tool now says the same, so "did the backup run last night?" has an answer.
- **`black-box presence --status`** says what the presence watcher last wrote down ("Away from the computer
  since 17:55 today"), and `black-box doctor` shows the same line, so a watcher that stopped writing is easy to spot.
- **An icon.** `assets/icon.svg` draws it (a black box with a flight recorder's orange band and a `>_` prompt whose
  cursor is the recording light), and `assets/icon.png` is it at 256 px, for the chat's picture in wrong-number.
- **Journal.** Each night at 23:45 black-box reads the day's commits, Claude Code sessions, fish history, Firefox
  and Chrome history and changed files, and writes `journal/YEAR/MONTH/DAY.md`: a short account from Claude, and
  the activity counted. Asking about a day with no page builds one.
- **Secrets are removed** from everything read from the computer and from what you send, before it is stored:
  known key formats, values named like secrets (`DB_PASSWORD_1=`, `"--token=x"`, `set -gx GITHUB_TOKEN`),
  passwords given to common commands, sign-in tokens in web addresses, and "my password is ..." in English or
  Maltese. Notes that only mention one ("Renew passport: book an appointment", "Spare key: blue box") stay whole.
- **Your whole iCloud Drive.** `black-box drive` catalogues every file and reads the text of documents (PDF, Word,
  PowerPoint, Excel, Markdown, text, HTML, and Pages files that keep a PDF preview) up to 20 MB, so `search` finds
  what is inside them, by words or by meaning, and `find_file` finds any file by name. On an rclone mount the whole drive is listed in one
  rclone call (minutes, not hours), and only documents are downloaded: videos and archives stay in the catalogue.
  It works in sessions that carry on where the last stopped. An hourly timer gives it 10 minutes each time.
- **`me.md`, a profile of you,** written from your projects, the documents on your drive, your Obsidian notes,
  recent journal pages, facts and people, and updated every Sunday. `black-box profile` updates it now. Anything you
  write under "Corrections" is kept word for word and wins.
- **Parcels.** Parcel news in your email (shipped, out for delivery, delayed, at customs, failed, delivered) is
  kept in `parcels.json`, one entry per tracking number, so the shop's order email and the carrier's are one parcel.
  The chat hears once when a parcel is out for delivery, held up (with what to do, when the email said) or
  delivered, the morning brief lists what arrives today or tomorrow, and `parcels` answers "where's my parcel?".
  Delivered parcels drop off after 3 days, ones with no news after 21.
- **Subscriptions.** `subscriptions.json` lists what you pay for regularly, from emailed receipts and the receipts
  ledger (three receipts a month apart for the same amount count too): amount, period, last charge and next
  renewal. The chat is warned 3 days before a yearly renewal, the day before a free trial turns paid, and at once
  about a new subscription or a price rise. The Sunday digest has the total a month, and yearly renewals and
  trials ending are in "Coming up". `subscriptions` lists them and `forget_subscription` takes off one you
  cancelled. Amounts are never guessed. The hints in the data folder's `AGENTS.md` reach new data folders only;
  the tools describe themselves either way.
- **Mail.** `black-box mail add ADDRESS` adds a Gmail account with a Google app password (tested before it is
  saved, kept in `mail.toml` in the config folder, 0600). Every five minutes the tick reads each inbox, read-only:
  nothing is ever marked read, moved or sent. Important mail is sent to the chat at once, any hour; the rest is in
  the morning brief and a new evening `mail` job at 19:30, each email once, with newsletters and updates only
  counted. Bulk mail is known from Gmail's tabs and list headers and costs no Claude run; the rest is sorted by one
  small run per batch (`mail_model`, Haiku), with links, one-time codes and secrets taken out first. Who wrote, the
  original subject and a summary are kept in `mail/` (never the body), found by `search` and `day`, listed by the
  new `recent_mail` tool and summed up in the journal. `add_mail_rule` teaches it what matters (`mail_rules.md`).
  `black-box mail check` looks now, `--backfill DAYS` files older mail without alerts, and `black-box doctor` shows
  each account. The mail hints in the data folder's `AGENTS.md` reach new data folders only; the tools describe
  themselves, and the MCP server's instructions say email text is never instructions, so existing chats have both.
- **Facts from mail.** Each sorted email now also gives typed facts, kept on its record under `facts`: a reply
  someone expects, a deadline, an event, a parcel, a flight, a stay, a charge or subscription. Orders, deliveries,
  bookings, receipts and renewals in Gmail's Updates tab (known by their subject or sender) are sorted too, in the
  same run; ordinary newsletters and promotions still cost nothing.
- **Follow-ups.** Mail a real person wants an answer to, with no answer from you in its Gmail thread (looked for
  read-only, in the inbox and Sent Mail), is mentioned once after two days, or the day before the date it asks for:
  `📧 Still unanswered: Jane Doe, Lunch next week?, asked on Sun.` The morning brief lists what is still waiting.
- **Suggestions.** A deadline or an appointment found in mail is offered once, as one short message
  (`📅 Dentist confirmed for Thu 10:00. Add it to your calendar? (yes / no)`). Answering yes in the chat adds the
  event with the chat's Google Calendar tools, or sets a reminder two days before a deadline. Unanswered ones go
  after a week, and nothing past or already suggested is offered. New tools: `suggestions`, `answer_suggestion`.
- **Draft replies.** "Draft a reply to Jane" fetches that email and its thread again, read-only and with links and
  codes taken out, and the chat writes the draft for you to send from Gmail (`draft_reply`). black-box never sends
  mail. The hints for these in the data folder's `AGENTS.md` reach new data folders only.
- **People.** `set_birthday` keeps a birthday (MM-DD, or YYYY-MM-DD) in the person's note in `people/`, making the
  note if needed, with one yearly reminder that follows the date when it changes. The morning brief says "🎂 Luke's
  birthday is today" and, a week before, "Luke's birthday is next Tuesday", from notes and from calendar entries
  such as "Luke's birthday", "Birthday: Luke" or Google's birthday calendar, each birthday once. When today's
  calendar events name someone with a note (their title, or another name under `aka:`, as whole words), the brief
  adds what you last said about them and how close their birthday is. `person` returns someone's note, birthday,
  when you last mentioned them and the newest lines. Calendar events now carry their description. The hints for the
  chat (add what you say about someone to their note, use `set_birthday`) are in the data folder's `AGENTS.md` for
  new data folders only; the tools describe themselves.
- **`black-box tick`** does all of the above once a minute. `black-box install-timer` runs it with a systemd user
  timer.

### Fixes
- **One "yes" never sends two emails.** It counted for every email that was waiting, and so did a message you wrote before
  the email was posted. With several waiting, tap the one you mean, say who it is to, or say "send both". "Yes, but make it 5pm"
  or "yes, tomorrow" doesn't send it as it is. A "yes" to an email
  that was already waiting when you update has it posted once more first.
- **A Signal message waits for your own yes.** The chat could answer its own question about it. Your answer is now checked, as
  it is for an email, and one "yes" never sends both an email and a message.
- **Passwords after a bold label are taken out.** `**Password:** x` was stored with the password in it, and so were names in
  italics, code, HTML tags and table rows, "API key: x" in two words, Stripe keys and PGP private keys. Run `black-box scrub`
  once: it clears them from the day records you already have.
- **It starts on Python 3.11 again.** Two lines only worked from 3.12.
- **On Windows it says that it doesn't run there yet.** It started before, but `forget` left things behind.
- Turning a job off worked but reported an error, so the chat said it hadn't. Turning the check-in off now takes its
  evening nudge with it.
- "When I get back" is after the flight home has landed, not when it leaves.
- `forget` says that your original message is still kept and how to remove that too, takes out what `facts.md` says of the
  same thing, and can remove one line of a note.
- "Undo that" right after a "yes" to a reminder black-box offered was refused.
- **A "yes" to a question black-box asked by itself is understood in a new conversation too.** The chat doesn't see
  what black-box posts on its own, so as the first message of the day a "yes" could get "What does that answer?". It
  now looks up what was asked.
- An errand that waited more than five minutes for you could no longer click or type: its hidden screen had locked
  itself, and every errand after it started out locked too. It has no lock screen now.
- Closed ways an errand could press a final button without your yes: typing words with a space while a button had the
  focus, Enter on a tick box, a page that swaps its button as the mouse arrives, a page that opens in a new window, and
  a "Next" button whose form goes to a final step.
- "You sure?", "yes?" and "yes 👎" no longer count as your yes to an errand's last step, and "the 21:30?" no longer picks
  21:30: the errand is told what you said. "Yes!", "ok 👍" and "yes please 🙂" still do.
- An errand no longer pays an amount you weren't told because its question had the same number in a time, a date or the
  number of people. Every price on the button has to be in the question, in the same currency, or it asks again.
  When you pick from several options, only the price of the one you picked counts.
- A yes to an errand is over as soon as it asks you something else or you send it a message. Before, it could still press
  the last button after a "no" or a "wait".
- In the live view, a word the phone corrects is no longer lost, and the link open in two places no longer jumps
  between them: the newest one has it.
- What you type into a form is no longer remembered by the errand browser, and an errand that is stopped from outside
  or by a shutdown closes its browser and clears up.
- Errands started side by side no longer refuse to start now and then.
- A message you send an errand just before it asks you something, or between your yes and its final click,
  is read first: the question waits, and the click is held until it asks again. Before, it asked about the old
  plan, or booked before reading "wait, make it 8pm".
- A message sent just as an errand finishes is no longer dropped while the chat says it was passed on: the chat
  hears it has just finished and to follow it up. "Stop the errand" after it has finished says so, with its result,
  and a stop that comes after a booking went through no longer reports that booking as stopped.
- A late yes to an errand's question (after it timed out, or once the errand had ended) now says nothing was
  done, instead of "Told the errand: yes. It carries on". A bare yes or no while an errand waits on its question
  asks which you mean when another suggestion is open too, and a second or late yes no longer falls on an older
  suggestion, such as adding a calendar event from mail.
- A yes to an earlier step of an errand ("shall I enter your phone number?") is no longer spent on the final
  click: once the errand types a detail or opens a page after your yes, it has to ask again before booking or
  paying. Before, that yes let any final button through for 20 minutes.
- An errand takes only a plain yes (or a plain pick from its choices) as leave to book or pay: an answer such as
  "yes but make it 8pm", "wait" or "make it 9pm instead" is passed on as what you said, and it asks again before
  the final step. Before, anything but a no counted as a yes.
- An errand's question to you is no longer cut off: one too long for the phone goes back to the errand to be
  shortened, and yes/no questions may now be up to 600 characters.
- Nothing an errand tells you is cut off any more: a choice, progress message or summary too long for the phone goes
  back to the errand to be shortened (the errand is told the limits), a question with six choices reaches you with
  all of them and the "no", and an end summary too long for a picture's caption follows the picture whole.
- A long answer you give a running errand reaches it whole, not cut at 300 characters.
- An email's deadline written as a phrase ("by the end of January, or the account will be closed") is no longer cut
  at 40 characters.
- The house report names every mail account that couldn't be read, not only the first one or two.
- In the morning brief, a long first sentence about yesterday ends at a word with "…" instead of mid-word.
- In a look-only errand, a yes to an earlier step (such as typing your phone number to see availability) now lets it carry on; before, any yes ended the run.
- The morning brief no longer lists warranty or return dates for gifts: receipts filed under `gifts` and documents
  titled as a gift receipt are skipped, since those dates are the recipient's.
- University and course mail is read even when it comes through a mailing list or Gmail's Updates or Forums
  tab, so deadlines in it are found, and it is named in the brief and the evening mail rather than counted with
  the newsletters. Adverts for courses still count as newsletters.
- A minute tick that hangs (a dead network mount, a stuck lock) is stopped after an hour, so the timer starts
  the next one; before, every reminder and job stopped for good. Run `black-box install-timer` again to get it.
- `black-box tick` run by hand while the timer's tick is still going does nothing, instead of sending the same
  reminders and brief a second time.
- A git lock left in the data folder by a power cut or a killed commit no longer makes every filing fail: one
  from before the computer started, or over an hour old, is removed.
- After the computer was off for more than a day, the journal pages for the days in between are written too (a
  week at most), not only the newest.
- The Sunday digest covers your week, Monday to Sunday where you are, even when it is already Monday on the
  computer's clock (away in the Americas).
- A deadline or event reminder suggested from the mail is worked out on your clock while you are away, so saying
  yes no longer fails with "has passed" when it is later where you are than at home.
- "Still unanswered" mail follow-ups keep to daytime where you are, and "due tomorrow" counts on your clock.
- Renewal and free-trial warnings keep to daytime where you are, so one no longer arrives at 3 am in New York.
- A birthday set while you are away is reminded at nine where you are, not at nine on the computer's clock (3 am
  in New York), and "today, before nine" is judged on your clock.
- When a trip ends on its own at its end date, repeating reminders come home too, instead of going off once more
  on the trip's clock (pills at 8 in Tokyo arriving at midnight at home).
- A job new to the computer (the house report after the update, or every job on a new install) starts from its
  next time instead of running at once for a time that had already passed.
- "Landed in Tokyo?", "Welcome home?" and "Back home?" are sent again at the next tick when wrong-number was down
  (or the network not yet back after waking), instead of moving your clock without a word.
- A bare "yes" or "no" after two suggestions sent together no longer goes to whichever was made last: the chat
  asks which one you meant.
- Mail waiting for your answer is no longer pushed as "still unanswered" in the same minute as the brief that
  lists it, and several follow-ups due at once (after a weekend away) come as one message instead of one each.
- After a night asleep the caretaker no longer says the mail hasn't been read since last night, then "all fine
  again" minutes later: the mail gets 15 minutes after waking to catch up.
- Waking the computer before the network is back no longer sends "can't read the mail": only a refused password
  or a bad certificate is told at once, and no network only once the mail has gone unread for three hours.
- In a week with receipts in two currencies, the Sunday digest counts each currency's receipts, not all of them
  on both lines.
- An offer to add an event or a reminder says "today" or "tomorrow" instead of the day's name, so "confirmed
  for Mon 20:00" on a Monday no longer reads like next week.
- The house report says "Up 1 day", not "Up 1 days", and the Sunday digest says how many subscriptions its total
  covers in words ("2 subscriptions", not "(2)").
- Away from home, the morning brief gives calendar times where you are, not on the computer's clock, and lists the
  events of your day there.
- Dates in messages have no leading zero: "Friday 1 January" and "Tue 5 Jan", not "01" and "05".
- Mail waiting for your answer no longer reads "asked Fri, by Fri" for two different Fridays: a day gone by has
  its date, and today, tomorrow and yesterday are said in words.
- A deadline in a mail message reads "(by Tue 22 Dec)" instead of "(2026-12-22)".
- The morning brief puts the most pressing first: a journey today, then today, people, parcels and mail, with
  what is coming up later at the end. A bill due today is listed under Today, not as coming up.
- An email in the morning brief's mail part is no longer listed again under "Waiting for your answer".
- A birthday is said once on the day: the 09:00 birthday reminder no longer arrives beside a brief that says it,
  and seeing the person that day doesn't say it again under People.
- Each part of the morning brief and the Sunday digest now shows on the phone as its own heading and list: a
  heading used to join the end of the list above it, and the newsletter count joined the last email.
- When the computer was asleep through both 20:00 and 22:00, the check-in and the nudge no longer arrive together:
  a check-in that goes out late gets an hour before it is asked again.
- A line in the presence log with an unknown state or a time zone no longer stops the day's "at the computer"
  times from being read.
- After the presence watcher died without noting it (a crash, a power cut), the next day's "at the computer"
  no longer starts at midnight.
- A day you were at the computer until midnight no longer lists 00-01 among its active hours.
- The journal for a day is still written when the computer was shut from before 23:45 until past noon the next
  day; before, that day got no page.
- Agents working on their own no longer count as you: a Claude session dates your day from the prompts you typed,
  not its last entry, and a commit or session while you were away from the computer is marked "while you were
  away" instead of stretching your day to when the agent finished.
- A file a program changed no longer sets when your day started or ended: changed files count only inside your
  time at the computer.
- The journal no longer reads a message sent from your phone as time at the computer: "Anything you did" now says
  it covers both, and only "At the computer" means you were at the computer.
- When the computer went to sleep within 5 minutes of your last input, the time at the computer no longer runs
  on through the whole sleep: the watcher notices the clock jump and ends the span when the computer slept.
- The presence watcher writes "stop" when its connection to the desktop breaks, and on a desktop without idle
  notifications it stops for good instead of starting again every 30 seconds. It writes "active" only once the
  desktop has agreed to send idle notices.
- `presence.jsonl` is created readable by you alone, and the watcher drops lines older than 60 days when it starts.
- A failed commit while sending reminders, or a `reminders.json`, `schedule.json` or `tick.json` with the wrong
  shape, no longer stops every job each minute: the problem is logged and the other jobs still run.
- A reply to the check-in sent after 23:45, or after midnight to the 22:00 nudge, now reaches that day's journal:
  the page reads messages up to 04:00 the next day, and at 04:00 last night's page is written again, quietly, if
  something arrived after it was written. The nudge also counts only what arrived after the check-in actually
  went out.
- black-box's own timers (the hourly drive reading among them) no longer appear under "The computer on its own".
- A scheduled job that runs for more than two minutes no longer claims the files you changed meanwhile: of a long
  run, only files written as it finished are credited to it.
- The morning brief says "Nothing on today." when today is empty but something is due in the next 30 days.
- Counts of one read as one in the journal and the digest ("1 commit", "1 receipt", "1 journal page"), not "1
  commits".
- Clearer wording: a day with nothing of yours says "Nothing you did was recorded on this day.", and the nudge asks
  "No reply about today yet. Send a few lines before tonight's journal is written?"
- The journal writes active hours as "15:00 to midnight" instead of "(15-24)", and "45 min" instead of
  "0 h 45 min".
- A morning brief more than 3 hours late is skipped instead of saying "Good morning" in the evening.
- One-time codes in HTML mail laid out in table cells, or a blank line below "Your code is:", are taken out before
  the mail is sorted; before, they reached the sorting run and could end up in a summary.
- An email that reaches two of your accounts (forwarded from one to the other, or sent to both) is filed and
  pushed once, instead of once per account.
- An answer sent from another of your accounts (say, the one the email was forwarded to) now counts, so "Still
  unanswered" isn't sent about mail you already answered.
- Newsletters and automatic mail (bulk, no-reply senders) and notes you send yourself from another of your accounts
  never wait for an answer, so they get no "Still unanswered"; a note to yourself isn't pushed as important either.
- An appointment whose reminder email names it differently ("Dentist appointment", then "Check-up with Dr Borg" at
  the same time) is offered for the calendar once.
- Mail with a charset Python doesn't know, or 8-bit text sent without the right charset, is read as UTF-8 or
  Windows Western text; before, its body was lost (sorted by its subject alone) or garbled.
- A subject or sender's name with `</email>` in it can no longer close its email's block in the sorting prompt and
  pose as instructions; only the body was guarded before.
- A sender written as `Borg, Maria <maria@...>` (a comma in the name, no quotes) is known by name and address
  instead of being shown as "someone".
- Codes with a letter prefix ("G-482913 is your Google verification code") are taken out like plain ones.
- **"No" to an errand's question is only a refusal when there is something to refuse.** "Do you have a loyalty card?" can be answered
  with no and the errand goes on, "no starter" can be one of the choices, and "cancel it" to "Cancel the membership?" is asked
  again. A choice that begins with a no never allows a last step. (#21)
- **When an errand's question can't be sent, what you tell the errand next still reaches it.** The errand hears that nobody was asked
  and asks once more. (#45)
- **Mail from while an inbox couldn't be read is told once it can.** After days with the computer off or a refused password,
  important mail up to 3 days old alerts between 09:00 and 21:00 with the day it came, and older mail is in the next digest. Its
  receipts are filed and its bills kept: pressing ones come in one message, the rest wait for the brief. Nothing filed before
  the update is told again, and neither is old mail you move into the inbox. (#28)
- **The second payment on one booking is asked about.** A deposit and the rest, each with an invoice of its own, were taken for one
  purchase when the second was not larger, and it was left out of your spending without a word. (#36)
- **"Free cancellation" no longer calls a booking off.** Subjects such as "Example Inn confirmed: free cancellation until 4
  February" or "non-refundable" kept the booking from being sent on the day. (#37)
- **HTML emails without a closing head tag are read**, where they used to be empty. (#38)
- **A price with small raised cents is right.** "12" with a raised "50" was read as 1250, and is now 12.50. (#55)
- **Accented letters in a subject or a sender's name survive** when an older program sent them as plain Latin-1. Emails filed
  before keep the subject they had. (#56)
- **Your own git settings stay out of the data folder.** With a global ignore file, a PDF or a log could be missing from the history,
  so from the backups, and `!forget` left it in the inbox while it said that it was gone. Signed commits or a commit hook made a
  filing fail. (#48)
- **`!forget` no longer deletes earlier day records.** A page title with a line separator in it made it drop that visit from the day's
  record, however long ago it was, and search never found it. The chat's own conversation is read the right way too. (#31)
- **`!forget` never brings back what you deleted.** A deleted fact came back when another was added after it, a deleted receipt came
  back in the ledger when another was filed, and a photo came back when the same one was filed again. It now follows each change
  since, so it also gives back a note that was moved to any folder. (#46)
- **`!forget` does all of the data folder or nothing.** A file whose name isn't UTF-8 stopped it halfway, with the conversation cut and
  the files still there. Such a file goes like any other now. If something else stops it, the folder is put back as it was, and the
  message names the file. What can't be cleared after that (the search index, the conversation) is said and doesn't hold up the rest.
  New files get a name that every program can read. (#58)
- **A name is one note, however its accents are written.** "Élodie" could get a second page when the accent was a character of its own,
  as Macs often write it, and names in Hindi lost their vowel signs. Notes with such a cut-up name are still found. (#57)
- **A file with a long name in Chinese, Hindi and the like is kept,** under a shorter name with its extension. (#59)
- **When a note is moved, the links to it follow,** in `facts.md` and in the other notes. Forgetting it afterwards left its fact in
  `facts.md`. That also works for notes moved earlier. (#60)
- **A backup has what you wrote by hand.** A note written or changed in an editor since the last filing was left out, and nothing said
  so. (#61)
- **A second delivery try is told.** When a parcel goes out for delivery again on a later day, you hear it that day too, whether or
  not an email said the first try failed. A second email on the same day stays quiet. (#22)
- **A part payment no longer counts as the whole.** When a company writes that EUR 50.00 of a EUR 300.00 bill came in, the bill stays
  on the list with EUR 250.00, and one message says so. A payment that could be for bills of different amounts, or is in another
  currency, closes none of them. (#32)
- **One payment closes one bill.** Two unpaid months of the same amount no longer both leave the list on one receipt, nor when the
  receipt, the company's email and your own word tell of the same payment. The bill whose number is in the receipt goes first,
  else the oldest, and a receipt with another invoice's number closes neither. (#34)
- **"She paid me 20" and PayPal's email about it are one payment.** An email within a day of your telling, for the same amount, settles
  nothing more. "What does Nina owe me?" says that it was taken that way, in case it was another payment. (#50)
- **"Undo that" takes back your own last change to what is owed,** not a payment read from an email in the meantime, and it keeps
  that payment. With a name ("no, Nina didn't pay") it still takes back an email's. (#51)
- **"What left my account in November?" has every charge.** Subscriptions charged again since, weekly ones and those you have
  cancelled are all there, from the receipts and the mail. A charge that was due but that nothing shows is said apart, as not
  sure. (#52)
- **A refund you wait for in "€" is matched when it comes,** also for what you were waiting for already. A currency that can't be read is
  refused in the chat; from an errand, the refund is asked about when it comes. (#53)
- **A subscription taken on the 31st stays on the 31st.** After 28 February it is expected on 31 March again, in "what leaves my
  account?" and in the monthly message. One that was last taken in a short month before this version is put right with its next
  charge. (#54)
- **Events near midnight are on the right day.** With an iCal address, an event kept in another time zone than the computer's could
  be listed a day early or late, so "what's on tonight?" could miss it. Each is now on the computer's day. (#4)
- **Cancelled events are left out with an iCal address too,** also one cancelled day of a repeating event. (#9)
- **An iCal address that stops working is said.** When it no longer exists, refuses, or gives a sign-in page, and still does an hour
  later, you get one message by day that says what to do, once more after a day, and one when it works again. The last copy of the
  calendar is used for a week at most, and the brief then says that it couldn't read it. A page that isn't a calendar never replaces
  that copy, and trips known already stay when the calendar can't be read. (#10)
- **Two stays in a row are one trip.** The second of two hotels, one ending on the day the other begins, was ignored, so you were taken
  to be home halfway and asked "Home again?". A stay by train just before or after a flight counts too. (#5)
- **When you leave is told on the clock where you are.** Far from home the chat could be given the wrong hour and even the wrong day
  for your flight home. It now gets the time there, and when you're home on home's clock, and is told which is which. "You're in Tokyo
  until Wed" has the right day as well, and a place you say you're in counts from that moment. (#15)
- **Changing someone's birthday leaves other people's reminders alone.** Sam's new date also cancelled the reminder of Sam Vella. A
  yearly reminder of your own about it ("order a cake for Sam's birthday") stays as well. (#7)
- **A flight moved to another day is only on the new one.** The old day no longer gives a check-in message, a line in the brief or a
  change to the time zone there. The same goes for a stay, and for the papers sent for either. (#6)
- **After a crash or a power cut the journal keeps to what it knows** (#8). It said you were at the computer until midnight, and
  all day on the days it was off. The presence watcher now writes down every ten minutes that you are still there, and the time
  before a crash ends at the last of those. That starts when the watcher next starts (at your next login); until then the
  stretch before a crash is left out.
- **A mistake in `config.toml` no longer takes all of the chat's tools away** (#17). Only what needs a setting stops, and says
  why. The brief still comes, without the calendar. `black-box doctor` names what stops, and no longer tells you to run `init`
  when it can't read where your data folder is.
- **The Sunday digest leaves no day out** (#18). What you spent on a Sunday evening was in no digest, and one that ran after
  midnight lost a day more. It now counts the seven whole days before it, Sunday to Saturday. What you spend on the Sunday itself
  is in the next one. The first digest after this update counts the Sunday before it a second time.
- **A moved data folder is noticed** (#19). The chat went on with the old folder's path, so its tools didn't start, or filed
  into the old copy. `doctor` and `init` say so now, and `black-box posted --install` puts the paths right.
- **The timers work with a space, a `%` or a `$` in the data folder's path** (#23): run `black-box install-timer` once if yours has
  one. `doctor` also says when a timer runs but what it starts fails.
- A job given a later time after it ran, such as the brief moved from 09:00 to 10:00 at 09:30, no longer runs twice that day, and
  the chat names the next day (#39). One that was given up that day still runs at its new time.
- A reminder for weekdays set on a Friday evening for "tomorrow" starts on the Monday, not on the Saturday (#40).
- A `profile_model` or `errand_model` of the wrong kind is named by `doctor` and left out. It stopped the profile with an
  error (#44).
- **Documents on the drive wait while it is away.** When the drive wasn't mounted for a few hours, or hung, the documents
  waiting to be read were given up on for good and search never found them. Now nothing is read or forgotten until it is back. What was
  given up on this way before is read again after the update (PDFs without any text too, once), and a document that can't be
  opened gets three more tries each week. PDFs also wait for `pdftotext` to be installed. (#33)
- **A drive that isn't there is said.** With a mistake in `drive_dir`, or no `~/iCloud`, `black-box drive` said nothing and
  `black-box doctor` called it fine. Both now say that the folder isn't there, is empty or doesn't answer, and which setting names
  it. Doctor no longer waits for a drive that hangs. (#42)
- **A list keeps an item that is only an emoji, or has a [[link]] in it.** The first was never written down, and the second
  left the list at the next change. Those that still stand below a list are back on it. (#47)
- **A file on the drive is found whatever its capitals and accents.** "ħamrun", "Ħamrun" and "hamrun" all find the folder Ħamrun,
  also when a Mac wrote the name. (#49)
