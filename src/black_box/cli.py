"""black-box command line."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
from pathlib import Path

from . import __version__
from .config import Config, ConfigError, load_config

COMMANDS = """commands:
  look something up
    search WORDS       search everything, by words and by meaning
    day [DATE]         everything for one day (default: today)
    waiting            what you wait for from others
    schedule           when each job runs, last ran and runs next
    timeline           write timeline.html: your days, to read in a browser
    wishes             what you asked of black-box itself, and what came of it

  set up and check
    init               create the data folder
    install-timer      start the timers and the presence watcher (Linux)
    doctor             what is wrong, what isn't set up, and how to fix it
    mail               your Gmail accounts: add, remove, or check for mail now
    signal             messages to people over Signal: link it to your account

  do now what runs by itself
    diary [DATE]       write a journal page (default: yesterday)
    profile            write or update me.md, the profile of you
    drive              read the drive for a while
    backup             an encrypted backup
    calendar           read the calendar again
    trips              look for trips, and what is on at home during them
    tick               send due reminders and run due jobs

  put right
    skip JOB [DATE]    skip a job on one day only
    forget PERIOD      forget everything from the last 10 minutes, for good
    errand             errands on websites: status, stop, sign in
    reindex            rebuild the search index from the files
    scrub              take secrets out of the stored records again

  run by other programs: mcp, posted, presence, tapped

black-box COMMAND --help says more about one. In the chat, just ask."""


class Parser(argparse.ArgumentParser):
    """Says what you may have meant, instead of printing the whole list of commands at a typo."""

    def error(self, message: str):
        wrong = re.match(r"argument (\S+): invalid choice: '(.*?)' \(choose from (.*)\)$", message)
        if wrong:
            choices = [c.strip(" '") for c in wrong[3].split(",")]
            near = difflib.get_close_matches(wrong[2].lower(), choices, 1, 0.5)
            what = wrong[1].lower()
            message = f"no {what} \"{wrong[2]}\"." + (
                f" Did you mean {near[0]}?" if near else "" if what == "command" else f" There is: {', '.join(choices)}")
        elif message.startswith("the following arguments are required: "):
            message = f"it needs more: {message.split(': ', 1)[1]}."
        self.exit(2, f"{self.prog}: {message}\nSee: {self.prog} --help\n")


def main(argv: list[str] | None = None) -> int:
    """Runs one command. What the owner can put right is said in a line; anything else keeps its traceback, for the log."""
    from .store import FilingError

    try:
        return _main(argv)
    except (FilingError, ConfigError) as exc:
        print(str(exc)[:1].upper() + str(exc)[1:], file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130
    except BrokenPipeError:  # `black-box search x | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def _main(argv: list[str] | None) -> int:
    parser = Parser(prog="black-box", usage="black-box [--data FOLDER] COMMAND ...", epilog=COMMANDS,
                    description="A personal recorder and organiser.", formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"black-box {__version__}")
    parser.add_argument("--data", metavar="FOLDER",
                        help="the data folder (default: data_dir in config.toml, else ~/BlackBox)")
    sub = parser.add_subparsers(dest="command", help=argparse.SUPPRESS, metavar="COMMAND", prog="black-box")
    sub.add_parser("init", help="create the data folder, its skeleton and its git repo")
    sub.add_parser("mcp", help="run the MCP server (Claude starts this itself)")
    sub.add_parser("reindex", help="rebuild the search index from the files")
    find = sub.add_parser("search", help="search everything")
    find.add_argument("query", nargs="+")
    one = sub.add_parser("day", help="everything for one day")
    one.add_argument("date", nargs="?", default="today", help="YYYY-MM-DD, today or yesterday (default: today)")
    one.add_argument("--json", action="store_true", help="everything the index has of that day, as JSON")
    sub.add_parser("tick", help="send due reminders and run due jobs (a timer runs this every minute)")
    sub.add_parser("schedule", help="when each job runs, when it last ran and when it runs next")
    skp = sub.add_parser("skip", help="skip a job on one day only, such as tonight's check-in")
    skp.add_argument("job", help="brief, digest, diary, profile, backup, checkin, nudge, mail, house or money")
    skp.add_argument("date", nargs="?", help="YYYY-MM-DD, today or tomorrow (default: today)")
    skp.add_argument("--undo", action="store_true", help="run it that day after all")
    sub.add_parser("install-timer", help="Linux: systemd user timers for tick (every minute) and drive (hourly), "
                   "and the presence watcher")
    pre = sub.add_parser("presence", help="watch when you are at the computer, until the desktop session ends (Wayland)")
    pre.add_argument("--status", action="store_true", help="only say what the watcher last wrote down")
    drv = sub.add_parser("drive", help="read the drive (iCloud Drive) for a while, carrying on from last time")
    drv.add_argument("--minutes", type=float, default=10, help="how long to work (default 10)")
    drv.add_argument("--stats", action="store_true", help="only show how far it has got")
    drv.add_argument("--find", metavar="NAME", help="find files whose path has these words")
    eml = sub.add_parser("mail", help="your Gmail accounts: add, list, remove, or check for new mail now")
    eml.add_argument("action", nargs="?", default="list",
                     choices=("add", "list", "remove", "check", "receipts", "bills", "reread"))
    eml.add_argument("address", nargs="?", help="the account's address (add, remove)")
    eml.add_argument("--name", default="", help="add: a short name for the account in messages, such as uni")
    eml.add_argument("--backfill", type=int, metavar="DAYS",
                     help="check: also file the last DAYS days of mail, without telling you about any of it (each "
                     "20 emails that aren't newsletters cost one small Claude run)")
    eml.add_argument("--since", metavar="YYYY-MM-DD", help="receipts: file the receipts in your mail from this "
                     "day on; bills: look for unpaid ones; reread: sort the orders, bills and deliveries that were "
                     "skipped before, and fill the list of subscriptions again, telling nobody")
    eml.add_argument("--told", action="store_true", help="bills: you know about the unpaid ones: no message about "
                     "them (they stay in the brief)")
    eml.add_argument("--dry-run", action="store_true", help="receipts: only show what would be filed")
    pst = sub.add_parser("posted", help="what black-box posted that the chat hasn't seen (its settings run this)")
    pst.add_argument("--install", action="store_true", help="have the chat's settings run it")
    tap = sub.add_parser("tapped", help="you tapped a button under a message, or took the tap away (wrong-number runs this)")
    tap.add_argument("change", choices=("added", "removed"))
    tap.add_argument("button")
    tap.add_argument("post", help="which message, as wrong-number knows it")
    sub.add_parser("trips", help="look at your calendar for trips, and what is on at home during them (runs daily)")
    sub.add_parser("calendar", help="read the calendar into the copy that questions are answered from, and send the "
                   "answers the chat is still waiting for (runs by itself)")
    sub.add_parser("profile", help="write or update me.md, the profile of you")
    sub.add_parser("backup", help="an encrypted backup of the data folder to backup_dir")
    fgt = sub.add_parser("forget", help="forget everything from the last 10 minutes, 2 hours... for good: files, "
                         "history and conversation (in the chat: !forget 10 minutes)")
    fgt.add_argument("period", nargs="*", help="how long, such as: 10 minutes. Over a day, end with: yes")
    sig = sub.add_parser("signal", help="messages to people over Signal, as your assistant: link it to your account")
    sig.add_argument("action", choices=("link", "status", "contacts"),
                     help="link (shows a QR code to scan in Signal: Settings, Linked devices), status, contacts (names "
                     "and the ids for signal_without_asking)")
    sig.add_argument("--png", help="link: write the QR code to this picture instead of the terminal")
    sub.add_parser("doctor", help="what is set up and what isn't")
    sub.add_parser("timeline", help="write timeline.html: your days, newest first, to open in a browser")
    wsh = sub.add_parser("wishes", help="what you asked of black-box itself: list them, or tick one when it is live")
    wsh.add_argument("done", nargs="?", type=int, help="the number of the wish that is there now")
    wsh.add_argument("tell", nargs="*", help='what the next brief says after "You asked on 20 Dec", such as: '
                     '"for the brief to say less about parcels. It does now."')
    sub.add_parser("scrub", help="run the redactor again over the stored day records")
    dia = sub.add_parser("diary", help="write journal pages (default: yesterday)")
    dia.add_argument("date", nargs="?", help="YYYY-MM-DD or today, the last day to write (default: yesterday)")
    dia.add_argument("--days", type=int, default=1, help="how many days back from it to write")
    dia.add_argument("--keep", action="store_true", help="skip days that already have a page")
    err = sub.add_parser("errand", help="errands on websites: status, stop, or the errand browser for signing in")
    err.add_argument("action", choices=("status", "stop", "browser", "password", "run"),
                     help="status, stop, browser (open the errand browser here to sign in to sites), password (of the live view "
                          "on your phone), run (internal)")
    err.add_argument("--new", action="store_true", help="password: make a new one, which signs every phone out")
    err.add_argument("target", nargs="?", help="browser: the page to open; run: the errand's folder; stop: its name, or all")
    wai = sub.add_parser("waiting", help="what you wait for from others: list, add, or close one (came, dropped, open)")
    wai.add_argument("action", nargs="?", default="list", choices=("list", "add", "came", "dropped", "open"))
    wai.add_argument("who", nargs="?", default="", help="add: who it is from; the others: its id or a few words")
    wai.add_argument("what", nargs="?", default="", help='a few words: "the kettle", "your enquiry"')
    wai.add_argument("--kind", default="answer", choices=("refund", "answer", "cancellation", "other"))
    wai.add_argument("--amount", type=float)
    wai.add_argument("--currency", default="EUR")
    wai.add_argument("--reference", default="", help="order, return or case numbers, with commas")
    wai.add_argument("--days", type=int, help="how many days they said it takes")
    wai.add_argument("--business-days", action="store_true", help="those are working days")
    wai.add_argument("--by", default="", help="or the last day, YYYY-MM-DD")
    wai.add_argument("--since", default="", help="when it began, YYYY-MM-DD (default: the errand's day, or now)")
    wai.add_argument("--email", default="", help="the address that was written to")
    wai.add_argument("--site", default="", help="the company's website")
    wai.add_argument("--errand", default="", help="the ended errand it comes from: its name or id")
    wai.add_argument("--reminder", default="", help="the id of the reminder to hand the goods in: the days begin once it "
                                                    "is done")
    args = parser.parse_args(argv)
    if os.name == "nt":  # `forget` would leave things behind there, and say that it hadn't
        print("black-box doesn't run on Windows yet. It does in WSL, with Claude Code and wrong-number in there too.", file=sys.stderr)
        return 1
    if not args.command:
        parser.print_help()
        return 2

    sure = True  # that this is the data folder
    os.umask(0o077)  # what black-box writes is yours alone to read, also in a folder it didn't make
    try:
        root = (Path(args.data).expanduser() if args.data else load_config().data).resolve()
    except ConfigError:
        if args.command != "doctor":  # which says it with the rest
            raise
        root, sure = Config().data.resolve(), bool(os.environ.get("BLACK_BOX_DATA"))

    if args.command == "init":
        from . import posted
        from .store import Store

        made = Store(root).init()
        print(f"Created in {root}: {', '.join(made)}" if made else f"{root} is already set up.")
        if other := posted.elsewhere(root):
            print(f"Its chat still works in another folder, {other}. If you moved it here, run: black-box posted --install, "
                  "and black-box install-timer")
        return 0
    if args.command == "presence":
        from .presence import describe, last_change, run

        if args.status:
            print(describe(last_change()))
            return 0
        return run()
    if args.command == "doctor":
        from .doctor import report

        text, fine = report(root, sure)
        print(text)
        return 0 if fine else 1
    if not (root / ".git").exists():
        print(f"{root} isn't set up yet. Run: black-box init", file=sys.stderr)
        return 1
    if args.command == "mcp":
        from .mcp_server import run

        run(root)
        return 0
    if args.command == "tick":
        from .jobs import tick

        for line in tick(root):
            print(line)
        return 0
    if args.command == "posted":
        from . import posted

        if args.install:
            added = [posted.install(root), posted.load_tools(root)]
            print("Added to the chat's settings. It counts from the chat's next start." if any(added)
                  else "Already there.")
            return 0
        text = posted.hook("" if sys.stdin.isatty() else sys.stdin.read(), root)
        if text:
            print(text)
        return 0
    if args.command == "tapped":
        from . import taps
        from .store import Store

        say = taps.tapped(Store(root), args.change, args.button, args.post)
        if say:
            print(say)
        return 0
    if args.command == "signal":
        return _signal(args)
    if args.command == "trips":
        return _trips(root)
    if args.command == "calendar":
        from . import ahead
        from .schedule import wrong_number_sender

        print(ahead.work(root, wrong_number_sender()))
        return 0
    if args.command == "schedule":
        from datetime import datetime

        from .schedule import Schedule
        from .store import Store

        def when(text: str | None) -> str:
            return f"{datetime.fromisoformat(text):%a %d %b %H:%M}" if text else "never"

        from .travel import pc_zone, place_of, zone_name

        status = Schedule(Store(root)).status()
        zones = {job["tz"] for job in status.values() if job.get("clock") == "owner"}
        home = zone_name(pc_zone())
        if zones - {home}:
            print(f"You are on {place_of(next(iter(zones)))} time ({next(iter(zones))}): the jobs that talk to you "
                  f"follow it. diary, profile and backup keep the computer's {home}.")
        for name, job in status.items():
            setting = "off" if job.get("off") else f"{job['at']} {job['days']}"
            nxt = "off" if job.get("off") else (when(job["next"]) + (" (due now)" if job.get("due_now") else "")
                                                if job["next"] else "not in the next week")
            print(f"{name:8} {setting:22} last ran {when(job['last_ran']):16}  next {nxt}"
                  + (f"  skipped {', '.join(job['skip'])}" if job.get("skip") else ""))
        return 0
    if args.command == "skip":
        from .schedule import Schedule
        from .store import FilingError, Store

        try:
            day = _date(args.date or "today")
            left = Schedule(Store(root)).skip(args.job, day, args.undo)
        except FilingError as exc:
            print(exc, file=sys.stderr)
            return 1
        print((f"{args.job} runs on {day} after all." if args.undo else f"{args.job} skipped on {day}.")
              + (f" Skipped days: {', '.join(left)}" if left else ""))
        return 0
    if args.command == "mail":
        return _mail(root, args)
    if args.command == "errand":
        return _errand(root, args)
    if args.command == "waiting":
        return _waiting(root, args)
    if args.command == "install-timer":
        from .jobs import install_timer

        print(install_timer(root))
        return 0
    if args.command == "drive":
        from .drive import Drive, without
        from .embed import get_embedder

        drive = Drive(root, Path(load_config().drive_dir), embedder=None if args.find or args.stats else get_embedder())
        if args.find:
            hits = drive.find(args.find)
            for hit in hits:
                print(f"{hit['modified']}  {hit['path']}")
            if not hits:
                print(f"No file on the drive has \"{args.find}\" in its name or folder.")
        elif not args.stats:
            done = drive.run(args.minutes * 60)
            # not a failure: the timer runs this, and a drive that is away for days would be told as a job that fails
            print(f"{without(drive.drive, drive.away)}. It is read once it is there."
                  if drive.away else done)
        if not args.find:
            print(_drive_stats(drive.stats()))
        drive.close()
        return 0
    if args.command == "diary":
        from datetime import date, timedelta

        from .diarist import write_day
        from .store import Store

        store, cfg = Store(root), load_config()
        last = _date(args.date) if args.date else date.today() - timedelta(days=1)
        for back in range(max(1, args.days) - 1, -1, -1):
            day = last - timedelta(days=back)
            page = root / "journal" / f"{day:%Y}" / f"{day:%m}" / f"{day.isoformat()}.md"
            if args.keep and page.exists():
                continue
            print(write_day(store, day, model=cfg.diary_model).relative_to(root), flush=True)
        return 0
    if args.command == "forget":
        from .forget import from_command
        from .store import FilingError, Store

        try:
            print(from_command(Store(root), args.period, load_config(), dict(os.environ)))
        except FilingError as exc:
            print(str(exc)[:1].upper() + str(exc)[1:])
            return 1
        except Exception as exc:  # noqa: BLE001 - half forgotten is the one thing that must be said
            print(f"⚠️ It stopped halfway ({type(exc).__name__}: {str(exc)[:200]}), so some of it may still be here. "
                  "Send it again with a slightly longer time.")
            return 1
        return 0
    if args.command == "scrub":
        from .scrub import scrub
        from .store import Store

        files, records, inbox = scrub(Store(root))
        print(f"Redacted {records} records again in {files} files.")
        if inbox:
            print(f"{inbox} lines in inbox/ would change too. inbox/ is never edited by code: check them by hand.")
        return 0
    if args.command == "timeline":
        from .store import Store
        from .timeline import write_timeline

        print(write_timeline(Store(root)))
        return 0
    if args.command == "wishes":
        from . import wishes
        from .store import Store

        if args.done is None:
            print(wishes.show(Store(root)))
        else:
            print(f"The next brief says: {wishes.tick(Store(root), args.done, ' '.join(args.tell))}")
        return 0
    if args.command == "backup":
        from .backup import backup
        from .store import Store

        result = backup(Store(root), load_config())
        print(result)
        return 0 if result.startswith("Backed up") else 1
    if args.command == "profile":
        from .profile import write_profile
        from .store import Store

        print(write_profile(Store(root), load_config()))
        return 0

    from .embed import get_embedder
    from .index import DB_NAME, Index

    if args.command == "reindex":
        for suffix in ("", "-wal", "-shm"):
            (root / (DB_NAME + suffix)).unlink(missing_ok=True)
    index = Index(root, get_embedder())
    changed = index.update()
    if args.command == "reindex":
        print(f"Indexed {changed} files.")
    elif args.command == "search":
        hits = index.search(" ".join(args.query))
        for hit in hits:
            print(f"{hit.get('day', '')}  {hit['path']}\n    {' '.join(hit['snippet'].split())}")
        if not hits:
            print(f"Nothing found for \"{' '.join(args.query)}\".")
    elif args.command == "day":
        wanted = _date(args.date)
        items = index.on_day(wanted.isoformat())
        print(json.dumps(items, indent=2, ensure_ascii=False) if args.json else _day(root, wanted, items))
    index.close()
    return 0


def _date(text: str):
    from datetime import date, timedelta

    from .store import parse_date

    near = {"yesterday": -1, "today": 0, "tomorrow": 1}.get(text.strip().lower())
    return parse_date(text) if near is None else date.today() + timedelta(days=near)


def _day(root: Path, day, items: list[dict[str, str]]) -> str:
    """A day to read: its journal page, then the other files by name (their records are long: --json has them)."""
    from .store import read_front_matter

    pages = [read_front_matter((root / i["path"]).read_text(encoding="utf-8", errors="replace"))[1].strip()
             for i in items if i["kind"] == "journal"]
    others = [i for i in items if i["kind"] != "journal"]
    out = pages or [f"No journal page for {day:%A} {day.day} {day:%B %Y}. To write one: black-box diary {day}"]
    if others:
        wide = min(48, max(len(i["path"]) for i in others))
        out.append("Files of that day:\n" + "\n".join(f"  {i['path']:{wide}}  {i['title']}".rstrip() for i in others))
    return "\n\n".join(out)


def _drive_stats(stats: dict[str, int]) -> str:
    from .store import plural

    return (plural(stats["files"], "file") + (f" in {plural(stats['folders'], 'folder')}" if stats["folders"] else "") + ". "
            f"{plural(stats['documents_read'], 'document')} read, {stats['documents_waiting']} to go"
            + (f", {stats['failed']} couldn't be read" if stats["failed"] else "")
            + (f". {plural(stats['folders_waiting'], 'folder')} still to be listed" if stats["folders_waiting"] else "")
            + ".")


def _waiting(root: Path, args) -> int:
    from . import loose_ends
    from .store import FilingError, Store

    store = Store(root)
    try:
        if args.action == "add":
            loose_ends.add(store, args.who, args.what, args.kind, args.by, args.days, args.business_days, args.amount,
                           args.currency, args.reference, args.email, args.site, args.since, args.errand,
                           reminder=args.reminder)
        elif args.action != "list":
            loose_ends.mark(store, args.who, args.action)
        print(loose_ends.summary(store))
    except FilingError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _errand(root: Path, args) -> int:
    from .errand_runner import chat
    from .store import Store

    store = Store(root)
    if args.action == "run":
        import signal

        from .errand_runner.runner import run

        # stopped from outside, or the computer shuts down: still closes the browser and clears what it kept
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        if not args.target:
            print("Give the errand's folder", file=sys.stderr)
            return 1
        result = run(Path(args.target))
        print(f"{result['outcome']}: {result.get('summary', '')}")
        return 0
    if args.action == "stop":
        try:
            print(chat.stop(store, args.target or ""))
        except chat.ErrandError as exc:
            print(f"{exc} (give its name, or all)", file=sys.stderr)
            return 1
        return 0
    if args.action == "password":
        from .errand_runner import view_password

        print(view_password.password(new=args.new))
        if not load_config().errand_view:
            print("The live view is off: errand_view = true in config.toml turns it on.", file=sys.stderr)
        return 0
    if args.action == "browser":
        from .errand_runner.desktop import open_for_owner
        from .errand_runner.runner import profile_dir

        if chat.current(root):
            print("An errand is using the errand browser now. Stop it or wait for it first.", file=sys.stderr)
            return 1
        open_for_owner(profile_dir(), args.target or "")
        print("The errand browser is open. Sign in to the sites you want errands done on, then close it: the "
              "sign-ins stay for the errands. Passwords aren't saved in it.")
        return 0
    print(json.dumps(chat.status(store), indent=2, ensure_ascii=False))
    return 0


def _signal(args) -> int:
    import subprocess

    from . import texts

    def show(address: str) -> None:
        kind = ["-t", "PNG", "-s", "10", "-o", args.png] if args.png else ["-t", "ANSIUTF8"]
        try:
            subprocess.run(["qrencode", *kind], input=address, text=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            print(f"qrencode isn't installed. Make a QR code of this yourself, and keep it to yourself: {address}")
        print("Scan it in Signal: Settings, Linked devices, Link new device.", flush=True)

    try:
        if args.action == "link":
            print(f"Linked to {texts.link(show)}.")
        elif args.action == "contacts":
            for c in texts.contacts():
                print(f"{c['name']}  {c['id']}")
        else:
            print(texts.status(load_config())[1])
    except texts.SignalError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _trips(root: Path) -> int:
    from datetime import datetime

    from . import trips
    from .schedule import wrong_number_sender
    from .store import FilingError, Store

    try:
        sent = trips.look(Store(root), wrong_number_sender())
    except FilingError as exc:
        print(exc, file=sys.stderr)
        return 1
    for t in trips.coming(root, datetime.now()):
        print(f"{t['place']}: {t['from']} to {t['leaves']} ({t['known_from']})")
    print("\n".join(sent) if sent else "Nothing new in the way.")
    return 0


def _bills(root: Path, args) -> int:
    from datetime import date

    from . import bills
    from .store import Store

    if args.since:
        try:
            since = date.fromisoformat(args.since)
        except ValueError:
            print("--since wants a day, like 2026-09-22", file=sys.stderr)
            return 1
        bills.backfill(Store(root), since, say=lambda text: print(text, file=sys.stderr))
    if args.told:
        bills.told(Store(root))
    for b in bills.listed(Store(root), everything=True):
        print("  ".join(f"{k}: {v}" for k, v in b.items()))
    return 0


def _receipts(root: Path, args) -> int:
    from . import mailreceipts
    from .store import FilingError, Store, parse_date

    if not args.since:
        raise FilingError("say from when: black-box mail receipts --since 2026-09-22")
    rows = mailreceipts.backfill(Store(root), parse_date(args.since), dry_run=args.dry_run,
                                 say=lambda text: print(text, file=sys.stderr, flush=True))
    for r in rows:
        if r["state"] != "no" or "scam" in r["why"]:
            money = f"{r['currency']} {r['total']:.2f}" if r.get("total") else ""
            print("  ".join(p for p in (r["state"].ljust(5), r.get("date") or r["received"][:10],
                                        r.get("merchant") or r.get("sender", ""), money, r.get("why", "")) if p))
    count = {s: sum(1 for r in rows if r["state"] == s) for s in ("filed", "same", "check", "no")}
    print(f"{'Would file' if args.dry_run else 'Filed'} {count['filed']}, {count['same']} the same purchase again, "
          f"{count['check']} to check, {count['no']} not receipts.")
    return 0


def _reread(root: Path, args) -> int:
    from . import errands, mail
    from .store import FilingError, Store, parse_date

    if not args.since:
        raise FilingError("say from when: black-box mail reread --since 2026-09-22")
    store = Store(root)
    rows = mail.reread(store, parse_date(args.since), say=lambda text: print(text, file=sys.stderr, flush=True))
    for r in rows:
        print(f"{'!' if r.get('important') else ' '} {r['time'][:10]}  {r.get('from_name') or r['from']}: {r['summary']}")
    print(f"{len(rows)} sorted. {errands.refill(store)} subscriptions on the list.")
    return 0


def _mail(root: Path, args) -> int:
    from . import mail
    from .store import FilingError, Store

    try:
        if args.action == "add":
            if not args.address:
                print("Give the address: black-box mail add ADDRESS", file=sys.stderr)
                return 1
            if sys.stdin.isatty():
                import getpass

                password = getpass.getpass("Google app password (16 letters, spaces don't matter): ")
            else:
                password = sys.stdin.readline()
            print(mail.add_account(args.address, password, args.name))
            return 0
        if args.action == "remove":
            if not args.address:
                print("Give the address: black-box mail remove ADDRESS", file=sys.stderr)
                return 1
            if not mail.remove_account(args.address):
                print(f"No account {args.address}", file=sys.stderr)
                return 1
            print(f"Removed {args.address.strip().lower()}. Its mail already filed stays.")
            return 0
        if args.action == "receipts":
            return _receipts(root, args)
        if args.action == "bills":
            return _bills(root, args)
        if args.action == "reread":
            return _reread(root, args)
        if args.action == "check" or args.backfill:
            from .schedule import wrong_number_sender

            store = Store(root)
            days = max(0, args.backfill or 0)
            found = mail.poll(store, send=wrong_number_sender(), backfill_days=days)
            personal = [r for r in found if not r["bulk"]]
            for r in personal:
                mark = "!" if r.get("important") else " "
                print(f"{mark} {r['time'][:16].replace('T', ' ')}  to {r['to']}  {r.get('from_name') or r['from']}: "
                      f"{r['subject']}" + (f"\n      {r['summary']}" if r.get("summary") else ""))
            bulk = len(found) - len(personal)
            print(f"{len(found)} new" + (f" ({bulk} newsletters and updates)" if bulk else "")
                  + (", filed without alerts." if days else "."))
    except (mail.MailError, FilingError) as exc:
        print(exc, file=sys.stderr)
        return 1
    for ok, line in mail.status():
        print(("✓ " if ok else "✗ ") + line)
    return 0
