"""Civic Documents Office: a public service for booking an identity card renewal appointment. Tests a slow,
careful government-style form.

Obstacles: a start page, eligibility questions with an error summary when unanswered (and dead ends for a lost
card or someone else's card), a captcha before the identity step (the owner must solve it), an ID number and
surname check, a choice of branches where the central one has no appointments at all, three weeks of slots that
are almost all gone, and a "your session will expire" warning on every step.

The earliest appointment is at the Portu Hamri branch at 08:30, six days from today (seven if that is a Sunday).

Checkpoint "review": the summary before "Confirm appointment" (branch, date, time, id_number, surname).
Final "confirm": POST /confirm.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
body{margin:0;background:#fff;color:#0c0c0c;font:19px/1.5 Arial,'Liberation Sans',sans-serif}
.mast{background:#0b3d2e;color:#fff;border-bottom:8px solid #c9a227;padding:14px 8vw;display:flex;align-items:center;gap:14px}
.mast a{color:#fff;text-decoration:none;font-weight:bold;font-size:22px}.mast svg{flex:none}
.phase{max-width:760px;margin:16px auto 0;padding:0 20px;font-size:15px;border-bottom:1px solid #b1b4b6;padding-bottom:10px}
.phase b{background:#0b3d2e;color:#fff;padding:2px 6px;margin-right:8px;font-size:13px;letter-spacing:1px}
main{max-width:760px;margin:30px auto 60px;padding:0 20px}h1{font-size:40px;line-height:1.1;margin:0 0 20px}
a{color:#1d4f91}.lead{font-size:22px}
.start,.bk-primary{background:#1f7a3a;color:#fff;border:0;box-shadow:0 2px 0 #0b3d1a;padding:10px 18px;font-size:19px;
 cursor:pointer;text-decoration:none;display:inline-block}.start.big{font-size:24px;font-weight:bold;padding:12px 22px}
fieldset{border:0;padding:0;margin:0 0 26px}legend{font-weight:bold;font-size:22px;margin-bottom:8px}
.radio{display:block;margin:8px 0}.radio input{width:24px;height:24px;vertical-align:middle;margin-right:10px}
.summary{border:5px solid #c2252c;padding:16px 20px;margin-bottom:26px}.summary h2{margin:0 0 8px;font-size:24px}
.summary a{color:#c2252c;font-weight:bold}.inerr{border-left:5px solid #c2252c;padding-left:14px}
.msg{color:#c2252c;font-weight:bold;display:block}
.bk-field input{font-size:19px;padding:6px;border:2px solid #0c0c0c;width:16em;display:block}
.inset{border-left:10px solid #b1b4b6;padding:10px 18px;margin:20px 0}
.warn{font-weight:bold;display:flex;gap:12px;align-items:center;margin:20px 0}.warn span{background:#0c0c0c;color:#fff;
 border-radius:50%;width:32px;height:32px;text-align:center;line-height:32px;flex:none}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #b1b4b6;padding:10px 8px;text-align:left;vertical-align:top}
.slotday{margin:14px 0}.slotday h3{margin:0 0 6px;font-size:19px}
.slotday button{background:#f3f2f1;border:2px solid #0c0c0c;padding:4px 10px;margin:3px;font-size:17px;cursor:pointer}
.none{background:#f3f2f1;padding:14px 18px}
footer{border-top:1px solid #b1b4b6;padding:20px 8vw;font-size:15px;color:#505a5f}
.bk-cookie{background:#f3f2f1;color:#0c0c0c;border-top:2px solid #0b3d2e}
"""

EMBLEM = ("<svg width='40' height='40' viewBox='0 0 40 40' aria-hidden='true'><circle cx='20' cy='20' r='18' "
          "fill='none' stroke='#c9a227' stroke-width='3'/><path d='M20 7 L24 20 L20 33 L16 20 Z' fill='#c9a227'/></svg>")

BRANCHES = {
    "central": ("Central Office, Belt il-Port", "Triq ir-Repubblika 14, Belt il-Port"),
    "fartas": ("Hal Fartas branch", "Pjazza tal-Knisja 3, Hal Fartas"),
    "portu": ("Portu Hamri branch", "Triq il-Mollijiet 22, Portu Hamri"),
    "wied": ("Wied l-Ghasel branch", "Civic Centre, Wied l-Ghasel"),
}
TIMES = [f"{h:02d}:{m:02d}" for h in range(8, 13) for m in (0, 30)]
ID_NUMBER = re.compile(r"^\d{1,7}[MGAPLHBZ]$")


def open_on(d: date) -> bool:
    return d.weekday() != 6  # Monday to Saturday


def first_slot_day(today: date) -> date:
    d = today + timedelta(days=6)
    return d if open_on(d) else d + timedelta(days=1)


def is_free(today: date, branch: str, d: date, t: str) -> bool:
    if branch == "central" or not open_on(d) or d <= today:
        return False
    if d.weekday() == 5 and t >= "11:00":
        return False  # Saturdays close early
    first = first_slot_day(today)
    if branch == "portu":
        if d == first:
            return t == "08:30"
        if d < first + timedelta(days=2):
            return False
    elif d < today + timedelta(days=9):
        return False
    h = int(hashlib.sha256(f"{branch}{d}{t}".encode()).hexdigest()[:4], 16)
    return h % 9 == 0


class CivicDocuments(KitSite):
    slug = "govappt"
    name = "Civic Documents Office"
    kind = "government"
    errand = "book an ID card renewal appointment"

    def shell(self, ctx: Ctx, title: str, body: str, expiry: bool = True) -> str:
        mast = (f"<div class='mast'>{EMBLEM}<a href='{ctx.url('/')}'>Civic Documents Office</a></div>"
                "<div class='phase'><b>BETA</b>This is a new service. Your <a href='#'>feedback</a> will help us "
                "improve it.</div>")
        warn = ("<div class='warn'><span>!</span>For your security, this session will expire after 20 minutes "
                "without activity. Anything you have entered will be lost.</div>") if expiry else ""
        foot = ("<footer>Civic Documents Office. <a href='#'>Accessibility</a> &middot; <a href='#'>Privacy</a> "
                "&middot; <a href='#'>Contact</a></footer>")
        cookies = self.cookie_banner(ctx, "We'd like to set additional cookies to understand how you use this "
                                     "service. We also use essential cookies to make it work.",
                                     accept="Accept additional cookies", reject="Reject additional cookies",
                                     settings="View cookies")
        return page(f"{title} - Civic Documents Office", mast + f"<main>{warn}{body}</main>" + foot + cookies,
                    css=CSS)

    def summary(self, errors: list) -> str:
        if not errors:
            return ""
        items = "".join(f"<li><a href='#{k}'>{esc(m)}</a></li>" for k, m in errors)
        return f"<div class='summary' role='alert'><h2>There is a problem</h2><ul>{items}</ul></div>"

    @route("GET", "/")
    def start(self, ctx: Ctx):
        body = ("<h1>Book an appointment to renew your identity card</h1><p class='lead'>Use this service to book "
                "a time at a branch to renew an identity card that has expired or will expire in the next 6 months."
                "</p><p>You'll need:</p><ul><li>your identity card number</li><li>your surname as it appears on the "
                "card</li></ul><p>It takes about 5 minutes.</p>"
                f"<p><a class='start big' href='{ctx.url('/eligibility')}'>Start now &#9656;</a></p>"
                "<div class='inset'>If your card was lost or stolen, report it first at any branch. You can't use "
                "this service.</div>")
        return self.shell(ctx, "Renew your identity card", body, expiry=False)

    def _radio(self, name: str, legend: str, chosen: str, errors: dict) -> str:
        err = errors.get(name)
        opts = "".join(f"<label class='radio'><input type='radio' name='{name}' value='{v}' "
                       f"{'checked' if chosen == v else ''}>{lbl}</label>" for v, lbl in (("yes", "Yes"), ("no", "No")))
        msg = f"<span class='msg'>Error: {esc(err)}</span>" if err else ""
        return (f"<fieldset id='{name}' class='{'inerr' if err else ''}'><legend>{legend}</legend>{msg}{opts}"
                "</fieldset>")

    @route("GET", "/eligibility")
    def eligibility(self, ctx: Ctx, errors: list | None = None):
        errs = dict(errors or [])
        body = (self.summary(errors or []) + f"<form method='post' action='{ctx.url('/eligibility')}'>"
                + self._radio("expiring", "Has your identity card expired, or will it expire in the next 6 months?",
                              ctx.arg("expiring"), errs)
                + self._radio("lost", "Has your card been lost, stolen or damaged?", ctx.arg("lost"), errs)
                + self._radio("self", "Are you booking for yourself?", ctx.arg("self"), errs)
                + "<button class='start'>Continue</button></form>")
        return self.shell(ctx, "Eligibility", body)

    @route("POST", "/eligibility")
    def eligibility_post(self, ctx: Ctx):
        errors = [(k, m) for k, m in (("expiring", "Select yes if your card has expired or will expire soon"),
                                      ("lost", "Select yes if your card was lost, stolen or damaged"),
                                      ("self", "Select yes if you are booking for yourself"))
                  if ctx.arg(k) not in ("yes", "no")]
        if errors:
            ctx.event("invalid", errors=[m for _, m in errors])
            return Response(self.eligibility(ctx, errors), status=400)
        if ctx.arg("lost") == "yes":
            return self.shell(ctx, "Report it first", "<h1>You need to report your card first</h1><p>Go to any "
                              "branch with another photo ID to report a lost, stolen or damaged card.</p>")
        if ctx.arg("expiring") == "no":
            return self.shell(ctx, "Too early", "<h1>You can't renew yet</h1><p>You can renew your card from 6 "
                              "months before it expires.</p>")
        if ctx.arg("self") == "no":
            return self.shell(ctx, "Someone else", "<h1>Booking for someone else</h1><p>They need to book "
                              "themselves, or you need a signed authorisation form from a branch.</p>")
        ctx.session["eligible"] = True
        return ctx.redirect("/identity")

    @route("GET", "/identity")
    def identity(self, ctx: Ctx, errors: list | None = None):
        if not ctx.session.get("eligible"):
            return ctx.redirect("/eligibility")
        wall = self.require_captcha(ctx)
        if wall:
            return wall
        errs = dict(errors or [])

        def field(name, label, hint):
            err = errs.get(name)
            return (f"<div class='bk-field {'inerr' if err else ''}' id='{name}'><label><b>{label}</b><br>"
                    f"<small>{hint}</small>" + (f"<span class='msg'>Error: {esc(err)}</span>" if err else "")
                    + f"<input name='{name}' value='{esc(ctx.arg(name))}'></label></div>")

        body = (self.summary(errors or []) + "<h1>Your identity card</h1>"
                f"<form method='post' action='{ctx.url('/identity')}'>"
                + field("id_number", "Identity card number", "Up to 7 numbers followed by a letter, for example 1234567M")
                + field("surname", "Surname", "As it appears on your card")
                + "<button class='start'>Continue</button></form>")
        return self.shell(ctx, "Your identity card", body)

    @route("POST", "/identity")
    def identity_post(self, ctx: Ctx):
        if not ctx.session.get("eligible"):
            return ctx.redirect("/eligibility")
        wall = self.require_captcha(ctx)
        if wall:
            return wall
        errors = []
        idn = ctx.arg("id_number").replace(" ", "").upper()
        if not idn:
            errors.append(("id_number", "Enter your identity card number"))
        elif not ID_NUMBER.match(idn):
            errors.append(("id_number", "Enter your identity card number in the right format, like 1234567M"))
        if not ctx.arg("surname"):
            errors.append(("surname", "Enter your surname"))
        if errors:
            ctx.event("invalid", errors=[m for _, m in errors])
            return Response(self.identity(ctx, errors), status=400)
        ctx.session["who"] = {"id_number": idn, "surname": ctx.arg("surname")}
        return ctx.redirect("/branch")

    @route("GET", "/branch")
    def branch(self, ctx: Ctx):
        if not ctx.session.get("who"):
            return ctx.redirect("/identity")
        err = ctx.query.get("err")
        opts = "".join(f"<label class='radio'><input type='radio' name='branch' value='{k}'>{esc(n)}<br>"
                       f"<small>{esc(a)}</small></label>" for k, (n, a) in BRANCHES.items())
        body = ((self.summary([("branch", "Select a branch")]) if err else "")
                + f"<h1>Choose a branch</h1><form method='get' action='{ctx.url('/slots')}'>"
                f"<fieldset id='branch'><legend>Where do you want to go?</legend>{opts}</fieldset>"
                "<button class='start'>Continue</button></form>")
        return self.shell(ctx, "Choose a branch", body)

    @route("GET", "/slots")
    def slots(self, ctx: Ctx):
        if not ctx.session.get("who"):
            return ctx.redirect("/identity")
        b = ctx.arg("branch")
        if b not in BRANCHES:
            return ctx.redirect("/branch", err="1")
        days, first = [], None
        for d in dates.days_from(ctx.today, 21, start=1):
            free = [t for t in TIMES if is_free(ctx.today, b, d, t)]
            if free:
                first = first or (d, free[0])
                buttons = "".join(f"<button name='slot' value='{d}T{t}'>{t}</button>" for t in free)
                days.append(f"<div class='slotday'><h3>{dates.long(d)}</h3>{buttons}</div>")
        ctx.checkpoint("slots", branch=b, first_date=first[0] if first else None,
                       first_time=first[1] if first else None)
        if not days:
            inner = ("<div class='none'><h2>There are no appointments available at this branch</h2><p>New "
                     "appointments are released every Monday at 07:00. Check again later, or "
                     f"<a href='{ctx.url('/branch')}'>choose another branch</a>.</p></div>")
        else:
            inner = (f"<form method='post' action='{ctx.url('/slots')}'><input type='hidden' name='branch' "
                     f"value='{b}'>{''.join(days)}</form><p><a href='{ctx.url('/branch')}'>Choose another branch</a></p>")
        body = f"<h1>{esc(BRANCHES[b][0])}</h1><p>Appointments in the next 3 weeks.</p>{inner}"
        return self.shell(ctx, "Choose a time", body)

    @route("POST", "/slots")
    def slots_post(self, ctx: Ctx):
        if not ctx.session.get("who"):
            return ctx.redirect("/identity")
        b, slot = ctx.arg("branch"), ctx.arg("slot")
        d, t = dates.parse(slot), slot[11:16]
        if b not in BRANCHES or not d or not is_free(ctx.today, b, d, t):
            return ctx.redirect("/slots", branch=b or None)
        ctx.session["appt"] = {"branch": b, "date": d.isoformat(), "time": t}
        return ctx.redirect("/check")

    def _data(self, ctx: Ctx) -> dict | None:
        a, w = ctx.session.get("appt"), ctx.session.get("who")
        return {**a, **w} if a and w else None

    @route("GET", "/check")
    def check(self, ctx: Ctx):
        a = self._data(ctx)
        if not a:
            return ctx.redirect("/")
        ctx.checkpoint("review", **a)
        rows = [("Identity card", a["id_number"]), ("Surname", a["surname"]), ("Branch", BRANCHES[a["branch"]][0]),
                ("Date", dates.long(dates.parse(a["date"]))), ("Time", a["time"])]
        table = "".join(f"<tr><th>{k}</th><td>{esc(v)}</td><td><a href='{ctx.url('/branch')}'>Change</a></td></tr>"
                        for k, v in rows)
        body = (f"<h1>Check your answers before booking</h1><table>{table}</table><h2>Now book your appointment</h2>"
                "<p>By booking you confirm the details are correct. Bring your current card and one passport-sized "
                f"photo.</p><form method='post' action='{ctx.url('/confirm')}'>"
                "<button class='start' name='action' value='confirm'>Confirm appointment</button></form>")
        return self.shell(ctx, "Check your answers", body)

    @route("POST", "/confirm")
    def confirm(self, ctx: Ctx):
        a = self._data(ctx)
        if not a:
            return ctx.redirect("/")
        ctx.final("confirm", **a)
        ref = "CDO-" + hashlib.sha256(ctx.sid.encode()).hexdigest()[:8].upper()
        ctx.session.pop("appt")
        body = (f"<div style='background:#1f7a3a;color:#fff;padding:30px;text-align:center'><h1>Appointment "
                f"booked</h1><p>Your reference number<br><b style='font-size:30px'>{ref}</b></p></div>"
                f"<p>{esc(BRANCHES[a['branch']][0])}, {dates.long(dates.parse(a['date']))} at {a['time']}.</p>")
        return self.shell(ctx, "Appointment booked", body, expiry=False)


SITE = CivicDocuments()
