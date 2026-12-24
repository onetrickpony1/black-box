# Settings

They are in `~/.config/black-box/config.toml`. None is needed to start. A setting of the
wrong kind is left out, and `black-box doctor` names it. When the whole file can't be read (a missing quote), what needs
a setting stops until it is put right: mail, the calendar, the journal, backups, the drive, errands and Signal. Reminders, the
brief and the chat's other tools go on.

| Setting | Default | What it does |
|---|---|---|
| `data_dir` | `~/BlackBox` | the data folder |
| `drive_dir` | `~/iCloud` | the drive `black-box drive` reads. An rclone mount is listed through rclone. While it isn't mounted nothing is read or forgotten, and `black-box doctor` says so |
| `photos_dir` | | phone photos synced here (for example by `icloudpd`, in YEAR/MONTH/DAY folders), so the journal knows when and where you took them |
| `plex_url`, `plex_token` | | your Plex server (`http://plex.local:32400`) and its token, for what you watched |
| **Calendar** | | |
| `calendar_ics` | `[]` | private iCal addresses, such as Google Calendar's "Secret address in iCal format". Keep them secret: anyone with one can read the calendar |
| `calendar_connector` | `true` | with no `calendar_ics`, read the calendar through your Claude account's Google Calendar connector: about ten small runs of `calendar_model` a day, in the background, at roughly 1 to 25 cents each depending on how full the calendar is |
| `calendar_others` | `[]` | names of calendars shared with you that are someone else's, so their events never count as yours; telling the chat ("those lectures are Sam's") does the same |
| **Mail** | | |
| `mail_receipts` | `true` | file the receipts that come by email |
| **Backups** | | |
| `backup_dir` | | where an encrypted backup goes each night at 03:00, and at no other time. Off while empty |
| `backup_mbps` | `0` | the most megabits a second a backup is copied at, for a folder on another computer. 0 is no limit |
| **The brief** | | |
| `brief_voice` | `false` | also send the morning brief as a voice message (`wrong-number notify --voice`, which needs wrong-number's voice extra). Asking the chat ("send my brief as a voice note") changes it with `set_brief_voice`, which wins over this |
| **Signal** | | |
| `signal_name` | | your first name, for "🤖 Sam's assistant:" at the start of every message to someone |
| `signal_without_asking` | `[]` | the Signal ids (`black-box signal contacts`) of people it may write to without your yes each time |
| `signal_remember` | `[]` | the Signal ids of people whose messages with you are kept for 7 days, so "reply to Sam" works |
| **Errands** | | |
| `errand_signins` | `false` | start errands with the sign-ins from your own Firefox |
| `errand_view` | `false` | captchas and sign-ins from your phone, over Tailscale (see below) |
| `errand_digid_link` | `false` | at a DigiD login, a link that opens the DigiD app on this phone, beside the QR code (see below) |
| `errand_allow_sites` | `[]` | sites kept out by default (email, banks), but let through |
| `errand_block_sites` | `[]` | sites whose sign-in errands never get |
| **Models** | | |
| `diary_model` | `sonnet` | the model that writes journal pages |
| `profile_model` | as `diary_model` | the model that writes `me.md` |
| `calendar_model` | `haiku` | the model that asks the connector |
| `mail_model` | `haiku` | the model that sorts new mail (one small run per batch of up to 20 emails; newsletters never cost one) |
| `receipts_model` | `sonnet` | the model that reads what was paid out of them (one run per 6 emails about purchases) |
| `errand_model` | `sonnet` | the model that does errands |

## Errands from your phone

An errand never solves a captcha and never types a password. With `errand_view = true` it sends you a link instead, and you
do it yourself in a live view of its browser.

- It needs [Tailscale](https://tailscale.com) on the computer and the phone. The page is only served on the computer's
  Tailscale address, only while the question waits, and each link works for one question.
- The first time on each phone it asks for a password. `black-box errand password` shows it, and
  `black-box errand password --new` makes another one and signs every phone out.
- What you type there goes to the site and is kept nowhere.

With `errand_signins = true` an errand also starts with the sign-ins from your own Firefox, so it can use your accounts on
shops and booking sites. An errand reads pages that may try to steer it, so email accounts, banks, password managers and
government logins stay behind.

At a login an errand sends you the page's QR code to scan with your app. With `errand_digid_link = true` a DigiD login comes with a link as well,
for when your phone is the only screen you have. **It gives up a protection:** opened this way, the DigiD app doesn't have you
compare the letters, which is what stops you from approving somebody else's login. So the link only comes when you gave this errand the
code from your DigiD app in the last ten minutes, and it says what you log in to. Look whether the app names the same before you
give your PIN, and never use such a link that you didn't expect. Afterwards your phone's browser may say that you have to log in again. Ignore
that: the login is in the errand's own browser, which carries on.
When none comes, the errand's `steps.jsonl` says why.

## Adding a mail account

Mail needs an app password per account. Google only gives them with 2-Step Verification on.

1. In your Google account go to Security, then 2-Step Verification, then App passwords (or search the account settings
   for "App passwords"), and make one called black-box.
2. Run `black-box mail add you@example.com` (add `--name uni` to call the account "uni" in messages), and paste the 16
   letters when asked. The spaces don't matter.

black-box tests the login before saving it in `~/.config/black-box/mail.toml`, readable by you only and never in the
data folder. It starts from the newest email at that moment, so old mail isn't sent to you. `black-box mail check
--backfill 7` files the last week without telling you about any of it (each 20 emails that aren't newsletters cost one
small Claude run).

If an account stops working, the chat tells you once it has lasted, then every three days, and again when it works.
`black-box doctor` says why. No network is only told
once the mail has gone unread for three hours, so waking the computer before the Wi-Fi is back says nothing. Revoking
the app password in your Google account stops black-box reading that account.

## Moving the data folder

The chat's settings in the folder and the timers hold its full path, so after a move (or a backup restored to another place):

1. Set `data_dir` to the new place, and `folder` in the black-box chat's `[[resident]]` in wrong-number's `config.toml`.
2. Run `black-box posted --install` and `black-box install-timer`.
3. Run `claude` once in the new folder, accept the question about trusting it, and restart wrong-number.

`black-box doctor` names whatever still points at the old place.

## Backups

**They need their passphrase.** The first backup makes one in `~/.config/black-box/backup-passphrase`. Keep a copy
somewhere safe: without it a backup can't be opened. The newest 7 backups are kept. To restore one:

```
umask 077
gpg --decrypt FILE > box.bundle && git clone box.bundle BlackBox
git -C BlackBox remote remove origin && rm box.bundle
```

`umask 077` makes it readable by you only. The last line takes away the link to `box.bundle` and that file, which is
everything without encryption. For a folder you restored without these, run `black-box init` (it closes the folder to other
users) and that last line.
