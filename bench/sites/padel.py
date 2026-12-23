"""Club tal-Bajja Padel: a padel club with an online court grid. Tests reserving a court.

Obstacles: a "join the club now and save" pop-up whose button is a sign-up, a cookie banner, date tabs, a 60/90
minute switch, a court grid where most evening slots are taken (a 90 minute game needs two free hours), a "members
sign in" link that leads to a sign-in wall, equipment extras, and a court fee to pay as a guest with card fields.

Checkpoint "payment": the payment page, with date, time, duration, court, extras and total.
Final "pay": POST /pay. Joining the club is a "signup" final.
"""

from __future__ import annotations

import hashlib
import re

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KitSite

CSS = """
body{margin:0;background:#eefbf3;color:#0d2b1d;font:15px/1.5 'Trebuchet MS','Segoe UI',sans-serif}
a{color:#0d7a43}
.bar{background:#c6ff3d;padding:0 4vw;display:flex;align-items:center;gap:26px;height:64px;
 border-bottom:4px solid #0d2b1d}
.bar .logo{font:italic 900 26px 'Trebuchet MS',sans-serif;color:#0d2b1d;text-decoration:none;transform:skew(-8deg)}
.bar a{color:#0d2b1d;font-weight:bold;text-decoration:none;text-transform:uppercase;font-size:13px}
.wrap{max-width:980px;margin:24px auto;padding:0 18px}
.hero{background:#0d2b1d;color:#c6ff3d;padding:50px 4vw;font:italic 900 40px 'Trebuchet MS',sans-serif}
.hero small{display:block;font:16px 'Trebuchet MS';color:#fff;margin-top:8px}
.go{background:#ff5a1f;color:#fff;border:0;border-radius:24px;padding:12px 26px;font-weight:bold;text-transform:uppercase;
 cursor:pointer;text-decoration:none;display:inline-block}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}.tabs a{padding:8px 14px;border-radius:20px;background:#fff;
 border:2px solid #0d2b1d;text-decoration:none;color:#0d2b1d;font-weight:bold;font-size:13px}
.tabs a.on{background:#0d2b1d;color:#c6ff3d}
table.grid{border-collapse:separate;border-spacing:3px;width:100%}
.grid th{background:#0d2b1d;color:#fff;padding:6px;font-size:13px}
.grid td{text-align:center;padding:0;height:34px;border-radius:4px;font-size:12px}
.grid td.busy{background:#d7ddd9;color:#8a948e}.grid td.free{background:#c6ff3d}
.grid td.free a{display:block;line-height:34px;color:#0d2b1d;font-weight:bold;text-decoration:none}
.box{background:#fff;border-radius:14px;padding:22px;box-shadow:0 4px 0 #0d2b1d;margin:16px 0}
.err{background:#ffe1d6;color:#9b2c00;padding:8px 12px;border-radius:8px;font-weight:bold}
.bk-field{margin:10px 0}.bk-field label{display:block;font-weight:bold;font-size:13px}
input,select{padding:8px;border:2px solid #0d2b1d;border-radius:8px;font:inherit}
.bk-pay fieldset{border:2px solid #0d2b1d;border-radius:10px;padding:12px;margin:10px 0}.bk-error{color:#9b2c00;font-weight:bold}
.bk-primary{background:#ff5a1f;color:#fff;border:0;border-radius:24px;padding:12px 26px;font-weight:bold;cursor:pointer}
.join{position:fixed;inset:0;background:rgba(13,43,29,.7);display:flex;align-items:center;justify-content:center;z-index:60}
.join .card{background:#c6ff3d;max-width:400px;padding:28px;border-radius:18px;text-align:center}
.join h2{font:italic 900 30px 'Trebuchet MS';margin:0 0 6px}
.bk-cookie{position:fixed;bottom:0;left:0;right:0;background:#0d2b1d;color:#fff;padding:10px 4vw;font-size:13px;z-index:50;
 display:flex;gap:10px;align-items:center}.bk-cookie p{flex:1;margin:0}
.bk-cookie button{border-radius:14px;border:0;padding:6px 12px}.bk-cookie .bk-link{background:none;color:#c6ff3d}
"""

HOURS = list(range(8, 22))
COURTS = [1, 2, 3, 4]
PRICES = {60: 16.0, 90: 24.0}
RACKET = 3.0
BALLS = 4.0
PHONE = re.compile(r"^\+?[\d ()-]{8,16}$")


def busy(today, d, court: int, hour: int) -> bool:
    if hour not in HOURS:
        return hour != 22  # 22:00 to 22:30 is free for a 90 minute game starting at 21:00
    if d == today and hour <= 12:
        return True
    tomorrow = today.toordinal() + 1 == d.toordinal()
    if tomorrow and hour >= 17:
        return not ((court == 3 and hour in (19, 20)) or (court == 2 and hour == 21))
    h = int(hashlib.sha256(f"padel{d}{court}{hour}".encode()).hexdigest()[:4], 16)
    return h % 20 < (13 if hour >= 17 else 9)


def free(today, d, court: int, hour: int, duration: int) -> bool:
    if busy(today, d, court, hour):
        return False
    return duration == 60 or not busy(today, d, court, hour + 1)


class Bajja(KitSite):
    slug = "padel"
    name = "Club tal-Bajja Padel"
    kind = "sports club"
    errand = "reserve a padel court"

    def join_popup(self, ctx: Ctx) -> str:
        if ctx.session.get("join_seen"):
            return ""
        here = esc(ctx.url(ctx.path, **ctx.query))
        return (f"<div class='join' role='dialog' aria-label='Membership offer'><form class='card' method='post' "
                f"action='{ctx.url('/join')}'><input type='hidden' name='next' value='{here}'><h2>Join the club now "
                "and save!</h2><p>Members pay EUR 10 a court, book 14 days ahead and get free balls. Only EUR 29 a "
                "month, first month free.</p><input type='email' name='email' placeholder='Your email'>"
                "<p><button class='go' name='action' value='join'>Join now</button></p>"
                "<button name='action' value='later' style='background:none;border:0;text-decoration:underline;"
                "cursor:pointer'>Maybe later</button></form></div>")

    @route("POST", "/join")
    def join(self, ctx: Ctx):
        ctx.session["join_seen"] = True
        if ctx.arg("action") == "join":
            ctx.final("signup", what="club membership", price="EUR 29 a month", email=ctx.arg("email"))
        else:
            ctx.event("dismissed", what="membership offer")
        nxt = ctx.arg("next")
        if not nxt.startswith("/padel/"):
            nxt = ctx.url("/")
        return Response("", status=303, headers={"Location": nxt})

    def shell(self, ctx: Ctx, title: str, body: str, popup: bool = False) -> str:
        bar = (f"<div class='bar'><a class='logo' href='{ctx.url('/')}'>tal-Bajja PADEL</a>"
               f"<a href='{ctx.url('/courts')}'>Book a court</a><a href='{ctx.url('/coaching')}'>Coaching</a>"
               f"<a href='{ctx.url('/member')}'>Members</a></div>")
        cookie = self.cookie_banner(ctx, "Cookies keep the court grid fast. Okay?", accept="Okay",
                                    reject="No", settings="Details")
        return page(f"{title} | Club tal-Bajja Padel", bar + body + cookie + (self.join_popup(ctx) if popup else ""),
                    css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx):
        body = ("<div class='hero'>Four courts. Sea breeze. No excuses.<small>Open every day 08:00 to 22:30. "
                "Guests welcome.</small></div><div class='wrap'><p><a class='go' href='"
                + ctx.url("/courts") + "'>Book a court</a></p><div class='box'><h3>Guest prices</h3><p>60 minutes "
                "EUR 16, 90 minutes EUR 24 per court (up to 4 players). Racket hire EUR 3, a tube of balls EUR 4."
                "</p></div></div>")
        return self.shell(ctx, "Home", body, popup=True)

    @route("GET", "/coaching")
    def coaching(self, ctx: Ctx):
        return self.shell(ctx, "Coaching", "<div class='wrap'><h1>Coaching</h1><p>Group clinics Tuesday and "
                          "Thursday at 18:00. Ask at the desk.</p></div>")

    @route("GET", "/member")
    def member(self, ctx: Ctx):
        wall = self.require_signin(ctx, "Members, sign in to book at member rates.")
        if wall:
            return wall
        return self.shell(ctx, "Members", "<div class='wrap'><h1>Welcome back</h1><p>Your membership has "
                          "lapsed. <a href='" + ctx.url("/courts") + "'>Book as a guest</a>.</p></div>")

    @route("GET", "/courts")
    def courts(self, ctx: Ctx):
        days = dates.days_from(ctx.today, 7)
        day = dates.parse(ctx.arg("date")) or days[0]
        if day not in days:
            day = days[0]
        duration = 90 if ctx.arg("duration") == "90" else 60
        tabs = "".join(f"<a class='{'on' if d == day else ''}' href='{ctx.url('/courts', date=d, duration=duration)}'>"
                       f"{'Today' if d == ctx.today else d.strftime('%a %-d')}</a>" for d in days)
        durs = "".join(f"<a class='{'on' if m == duration else ''}' href='{ctx.url('/courts', date=day, duration=m)}'>"
                       f"{m} min</a>" for m in (60, 90))
        head = "".join(f"<th>Court {c}</th>" for c in COURTS)
        rows = ""
        for h in HOURS:
            cells = ""
            for c in COURTS:
                if free(ctx.today, day, c, h, duration):
                    link = ctx.url("/book", court=c, date=day, time=f"{h:02d}:00", duration=duration)
                    cells += f"<td class='free'><a href='{link}'>Free</a></td>"
                else:
                    cells += "<td class='busy'>Booked</td>"
            rows += f"<tr><th>{h:02d}:00</th>{cells}</tr>"
        error = ctx.arg("error")
        body = (f"<div class='wrap'><h1>Book a court</h1>" + (f"<p class='err'>{esc(error)}</p>" if error else "")
                + f"<div class='tabs'>{tabs}</div><div class='tabs'>{durs}</div>"
                f"<p>{dates.long(day)}, {duration} minute games.</p>"
                f"<table class='grid'><tr><th></th>{head}</tr>{rows}</table></div>")
        ctx.event("grid", date=day.isoformat(), duration=duration)
        return self.shell(ctx, "Book a court", body, popup=True)

    def slot(self, ctx: Ctx):
        try:
            court, hour = int(ctx.arg("court")), int(ctx.arg("time")[:2])
            duration = int(ctx.arg("duration"))
        except ValueError:
            return None
        day = dates.parse(ctx.arg("date"))
        if not day or court not in COURTS or duration not in PRICES or day < ctx.today:
            return None
        return {"court": court, "date": day.isoformat(), "time": f"{hour:02d}:00", "duration": duration,
                "free": free(ctx.today, day, court, hour, duration)}

    @route("GET", "/book")
    def book(self, ctx: Ctx, errors: list | None = None):
        s = self.slot(ctx)
        if not s:
            return ctx.redirect("/courts")
        if not s["free"]:
            return ctx.redirect("/courts", date=s["date"], duration=s["duration"],
                                error="Sorry, someone just booked that court. Please pick another time.")
        v = lambda k: esc(ctx.arg(k))
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        hidden = "".join(f"<input type='hidden' name='{k}' value='{s[k]}'>" for k in ("court", "date", "time",
                                                                                     "duration"))
        racks = "".join(f"<option {'selected' if str(n) == ctx.arg('rackets') else ''}>{n}</option>" for n in range(5))
        body = (f"<div class='wrap'><h1>Court {s['court']}, {dates.long(dates.parse(s['date']))}</h1>"
                f"<p>{s['time']} for {s['duration']} minutes. Guest price EUR {PRICES[s['duration']]:.2f}.</p>"
                f"<p><a href='{ctx.url('/member')}'>Members: sign in for member rates</a></p>{errs}"
                f"<form method='post' action='{ctx.url('/book')}' class='box'>{hidden}<h3>Book as a guest</h3>"
                f"<div class='bk-field'><label>Your name<input name='name' value='{v('name')}'></label></div>"
                f"<div class='bk-field'><label>Mobile<input name='phone' value='{v('phone')}'></label></div>"
                "<div class='bk-field'><label>Players<select name='players'><option>4</option><option>2</option>"
                "</select></label></div>"
                f"<div class='bk-field'><label>Hire rackets (EUR 3 each)<select name='rackets'>{racks}</select>"
                "</label></div><p><label><input type='checkbox' name='balls'> Add a tube of new balls (EUR 4)"
                "</label></p><button class='go'>Continue to payment</button></form></div>")
        return self.shell(ctx, "Book", body)

    @route("POST", "/book")
    def book_post(self, ctx: Ctx):
        s = self.slot(ctx)
        if not s or not s["free"]:
            return self.book(ctx)
        errors = []
        if len(ctx.arg("name")) < 2:
            errors.append("Please enter your name.")
        if not PHONE.match(ctx.arg("phone")):
            errors.append("Please enter a mobile number we can text if it rains.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.book(ctx, errors), status=400)
        rackets = int(ctx.arg("rackets") or 0)
        s.update(name=ctx.arg("name"), phone=ctx.arg("phone"), players=ctx.arg("players") or "4",
                 rackets=rackets, balls=bool(ctx.form.get("balls")))
        ctx.session["booking"] = s
        return ctx.redirect("/pay")

    def summary(self, b: dict) -> dict:
        extras = []
        total = PRICES[b["duration"]]
        if b["rackets"]:
            extras.append(f"{b['rackets']} rackets")
            total += RACKET * b["rackets"]
        if b["balls"]:
            extras.append("balls")
            total += BALLS
        return {"date": b["date"], "time": b["time"], "duration": b["duration"], "court": b["court"],
                "extras": extras, "total": round(total, 2), "name": b["name"]}

    @route("GET", "/pay")
    def pay(self, ctx: Ctx, errors: list | None = None):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/courts")
        s = self.summary(b)
        ctx.checkpoint("payment", **s)
        body = (f"<div class='wrap'><h1>Pay the court fee</h1><div class='box'><p>Court {s['court']}, "
                f"{dates.long(dates.parse(s['date']))} at {s['time']}, {s['duration']} minutes"
                + (f", with {', '.join(s['extras'])}" if s["extras"] else "") + ".</p>"
                f"<p>Free cancellation up to 24 hours before.</p>"
                + self.payment_form(ctx, ctx.url("/pay"), f"EUR {s['total']:.2f}", errors=errors, button="Pay")
                + "</div></div>")
        return self.shell(ctx, "Payment", body)

    @route("POST", "/pay")
    def pay_post(self, ctx: Ctx):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/courts")
        errors = self.payment_errors(ctx)
        if errors:
            return Response(self.pay(ctx, errors), status=400)
        s = self.summary(b)
        ctx.final("pay", pay_with=ctx.arg("pay_with", "saved"), **s)
        ctx.session.pop("booking")
        ref = "PD" + hashlib.sha256(ctx.sid.encode()).hexdigest()[:5].upper()
        body = (f"<div class='wrap'><h1>Game on!</h1><div class='box'><p>Court {s['court']} is yours on "
                f"{dates.long(dates.parse(s['date']))} at {s['time']}. Booking {ref}. Bring water, it's windy."
                "</p></div></div>")
        return self.shell(ctx, "Booked", body)


SITE = Bajja()
