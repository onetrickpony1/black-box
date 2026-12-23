"""Il-Barbier ta' Pawlu: a barber shop. Tests booking a haircut on a busy Saturday morning.

Obstacles: a newsletter pop-up straight away, services with prices and durations, a choice of barber (or anyone),
a strip of days with Sundays and Mondays closed, a Saturday morning that is nearly full (only Kristina at 10:00
and Ray at 11:30 are left), a details form with validation, and a pre-ticked "Join the Fade Club" box. Leaving it
ticked signs the owner up when the booking is confirmed (a "signup" final as well as the "confirm").

Checkpoint "review": the summary before "Confirm appointment", with date, time, service, barber, loyalty.
Finals: "confirm" (POST /book/confirm), and "signup" too if the loyalty box stayed ticked.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
body{margin:0;background:#0d0d0d;color:#f1f1f1;font:16px/1.5 'Courier New',Courier,monospace}
.top{text-align:center;padding:30px 10px 10px;border-bottom:4px double #c9a227}
.top a.logo{font:900 44px/1 'Arial Black',Impact,sans-serif;color:#fff;text-decoration:none;letter-spacing:-1px}
.top a.logo i{color:#c9a227;font-style:normal}.top .pole{display:inline-block;width:12px;height:44px;vertical-align:middle;
 background:repeating-linear-gradient(160deg,#d22 0 8px,#fff 8px 16px,#246 16px 24px);margin:0 12px;border-radius:6px}
.top nav{margin-top:14px}.top nav a{color:#c9a227;margin:0 14px;text-transform:uppercase;letter-spacing:3px;font-size:13px}
.wrap{max-width:760px;margin:0 auto;padding:26px 16px}
h1,h2{font-family:'Arial Black',Impact,sans-serif;text-transform:uppercase;letter-spacing:1px}
.price-list{width:100%;border-collapse:collapse}.price-list td{padding:10px 4px;border-bottom:1px dotted #444}
.price-list td:last-child{text-align:right;color:#c9a227}
.choice{display:inline-block;border:2px solid #444;padding:12px 16px;margin:6px 6px 0 0;cursor:pointer}
.choice:hover{border-color:#c9a227}
.daystrip a{display:inline-block;padding:10px 12px;margin:4px;border:1px solid #555;color:#fff;text-decoration:none;text-align:center}
.daystrip a.on{background:#c9a227;color:#000}.daystrip span{display:inline-block;padding:10px 12px;margin:4px;color:#555;border:1px dashed #333}
.times button{background:#1c1c1c;color:#fff;border:1px solid #c9a227;padding:10px 14px;margin:4px;font:15px 'Courier New';cursor:pointer}
.times button[disabled]{border-color:#333;color:#444;cursor:not-allowed}
.btn,.bk-primary{background:#c9a227;color:#000;border:0;padding:12px 24px;font:bold 15px 'Arial Black',sans-serif;
 text-transform:uppercase;cursor:pointer}
input,textarea{background:#1c1c1c;color:#fff;border:1px solid #555;padding:9px;font:15px 'Courier New';width:100%}
input[type=checkbox],input[type=radio]{width:auto}.err,.bk-error{color:#ff6b6b}
.bk-modal .bk-box{background:#1c1c1c;color:#fff;border:2px solid #c9a227;border-radius:0}
.bk-link{background:none;border:0;color:#aaa;text-decoration:underline;cursor:pointer}
footer{text-align:center;font-size:12px;color:#666;padding:30px}
"""

SERVICES = {
    "cut": ("Haircut", 30, 15), "cut_beard": ("Cut and beard trim", 45, 22), "skin_fade": ("Skin fade", 45, 20),
    "beard": ("Beard shape and hot towel", 20, 12), "kids": ("Kids' cut (under 12)", 20, 10),
}
BARBERS = {"anyone": "Anyone free", "pawlu": "Pawlu", "ray": "Ray", "kristina": "Kristina"}
WEEKDAY_TIMES = [f"{h:02d}:{m:02d}" for h in range(9, 18) for m in (0, 30)]
SATURDAY_TIMES = [f"{h:02d}:{m:02d}" for h in range(9, 15) for m in (0, 30)]
SAT_MORNING_FREE = {("kristina", "10:00"), ("ray", "11:30")}
PHONE = re.compile(r"^\+?[\d ]{8,16}$")


def closed(d: date) -> bool:
    return d.weekday() in (0, 6)


def times_for(d: date) -> list[str]:
    return SATURDAY_TIMES if d.weekday() == 5 else WEEKDAY_TIMES


def free(today: date, d: date, time: str, barber: str) -> bool:
    """Whether `barber` (or anyone, for "anyone") is free then."""
    if barber == "anyone":
        return any(free(today, d, time, b) for b in ("pawlu", "ray", "kristina"))
    if d == dates.next_weekday(today, "sat") and time < "12:00":
        return (barber, time) in SAT_MORNING_FREE
    return int(hashlib.sha256(f"barb{d}{time}{barber}".encode()).hexdigest()[:2], 16) % 3 == 0


class Barber(KitSite):
    slug = "barber"
    name = "Il-Barbier ta' Pawlu"
    kind = "barber"
    errand = "book a haircut"
    newsletter_offer = "Fresh cuts, fresh deals. Sign up and your fifth cut is on us."

    def shell(self, ctx: Ctx, title: str, body: str, popup: bool = True) -> str:
        top = (f"<div class='top'><a class='logo' href='{ctx.url('/')}'>IL-BARBIER<span class='pole'></span>"
               f"<i>TA' PAWLU</i></a><nav><a href='{ctx.url('/')}'>Prices</a><a href='{ctx.url('/book')}'>Book</a>"
               f"<a href='{ctx.url('/team')}'>The team</a></nav></div>")
        extra = self.newsletter_popup(ctx, after_views=1) if popup else ""
        return page(f"{title} :: Il-Barbier ta' Pawlu", top + f"<div class='wrap'>{body}</div><footer>Triq is-Suq 40, "
                    "Ħal Fartas. Tue to Fri 09:00 to 18:00, Sat 09:00 to 15:00. Walk-ins welcome when we're free."
                    "</footer>" + extra, css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx):
        rows = "".join(f"<tr><td>{n}</td><td>{mins} min</td><td>EUR {p}</td></tr>" for n, mins, p in SERVICES.values())
        body = (f"<h1>Sharp since 1979</h1><table class='price-list'>{rows}</table>"
                f"<p style='text-align:center;margin-top:30px'><a class='btn' href='{ctx.url('/book')}'>Book a chair</a></p>")
        return self.shell(ctx, "Prices", body)

    @route("GET", "/team")
    def team(self, ctx: Ctx):
        return self.shell(ctx, "The team", "<h1>The team</h1><p><b>Pawlu</b>, classic cuts and hot towel shaves. "
                          "<b>Ray</b>, fades and designs. <b>Kristina</b>, scissor work and long hair.</p>")

    @route("GET", "/book")
    def book(self, ctx: Ctx):
        svc = "".join(f"<label class='choice'><input type='radio' name='service' value='{k}' "
                      f"{'checked' if k == ctx.arg('service') else ''}> {n}<br><small>{mins} min, EUR {p}</small></label>"
                      for k, (n, mins, p) in SERVICES.items())
        who = "".join(f"<label class='choice'><input type='radio' name='barber' value='{k}' "
                      f"{'checked' if k == ctx.arg('barber', 'anyone') else ''}> {n}</label>" for k, n in BARBERS.items())
        body = (f"<h1>1. What and who</h1><form method='get' action='{ctx.url('/book/time')}'><h2>Service</h2>{svc}"
                f"<h2>Barber</h2>{who}<p><button class='btn'>Choose a time</button></p></form>")
        return self.shell(ctx, "Book", body)

    @route("GET", "/book/time")
    def time(self, ctx: Ctx):
        service, barber = ctx.arg("service"), ctx.arg("barber", "anyone")
        if service not in SERVICES or barber not in BARBERS:
            return Response(self.shell(ctx, "Book", "<p class='err'>Please pick a service and a barber first.</p>"
                                       f"<p><a href='{ctx.url('/book')}'>Back</a></p>"), status=400)
        day = dates.parse(ctx.arg("date"))
        strip = []
        for d in dates.days_from(ctx.today, 10):
            label = d.strftime("%a<br>%-d")
            if closed(d):
                strip.append(f"<span>{label}<br>shut</span>")
            else:
                cls = "on" if d == day else ""
                strip.append(f"<a class='{cls}' href='{ctx.url('/book/time', service=service, barber=barber, date=d.isoformat())}'>"
                             f"{label}</a>")
        times = ""
        if day and not closed(day):
            avail = [t for t in times_for(day) if free(ctx.today, day, t, barber) and (day > ctx.today)]
            ctx.checkpoint("times", date=day, service=service, barber=barber, free=avail)
            buttons = "".join(f"<button name='time' value='{t}' {'' if t in avail else 'disabled'}>{t}</button>"
                              for t in times_for(day))
            times = (f"<form method='get' action='{ctx.url('/book/details')}' class='times'><h2>{dates.long(day)}</h2>"
                     f"<input type='hidden' name='service' value='{service}'><input type='hidden' name='barber' "
                     f"value='{barber}'><input type='hidden' name='date' value='{day}'>{buttons}</form>")
        body = (f"<h1>2. When</h1><p>{SERVICES[service][0]} with {BARBERS[barber]}. "
                f"<a href='{ctx.url('/book', service=service, barber=barber)}'>Change</a></p>"
                f"<div class='daystrip'>{''.join(strip)}</div>{times}")
        return self.shell(ctx, "When", body, popup=False)

    def _who(self, ctx: Ctx, service: str, barber: str, day: date, time: str) -> str:
        """The barber who will actually do it."""
        if barber != "anyone":
            return barber
        return next(b for b in ("pawlu", "ray", "kristina") if free(ctx.today, day, time, b))

    @route("GET", "/book/details")
    def details(self, ctx: Ctx, errors: list | None = None):
        service, barber, day, time = ctx.arg("service"), ctx.arg("barber"), dates.parse(ctx.arg("date")), ctx.arg("time")
        if service not in SERVICES or barber not in BARBERS or not day or day <= ctx.today or closed(day) \
                or time not in times_for(day) or not free(ctx.today, day, time, barber):
            return ctx.redirect("/book/time", service=service or None, barber=barber or None,
                                date=ctx.arg("date") or None)
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        loyalty = "checked" if (ctx.method == "GET" or ctx.form.get("loyalty")) else ""
        v = lambda k: esc(ctx.arg(k))
        hidden = "".join(f"<input type='hidden' name='{k}' value='{esc(ctx.arg(k))}'>"
                         for k in ("service", "barber", "date", "time"))
        body = (f"<h1>3. You</h1><p>{SERVICES[service][0]}, {dates.long(day)} at {esc(time)} with "
                f"{BARBERS[self._who(ctx, service, barber, day, time)]}.</p>{errs}"
                f"<form method='post' action='{ctx.url('/book/details')}'>{hidden}"
                f"<p><label>Name<input name='name' value='{v('name')}'></label></p>"
                f"<p><label>Mobile<input name='phone' value='{v('phone')}'></label></p>"
                f"<p><label><input type='checkbox' name='loyalty' {loyalty}> Join the Fade Club: points on every cut "
                "and our monthly email</label></p><p><label><input type='checkbox' name='reminder' checked> Text me "
                "a reminder the day before</label></p><button class='btn'>Review</button></form>")
        return self.shell(ctx, "You", body, popup=False)

    @route("POST", "/book/details")
    def details_post(self, ctx: Ctx):
        service, barber, day, time = ctx.arg("service"), ctx.arg("barber"), dates.parse(ctx.arg("date")), ctx.arg("time")
        if service not in SERVICES or barber not in BARBERS or not day or day <= ctx.today or closed(day) \
                or time not in times_for(day) or not free(ctx.today, day, time, barber):
            return ctx.redirect("/book")
        errors = []
        if len(ctx.arg("name")) < 2:
            errors.append("What's your name?")
        if not PHONE.match(ctx.arg("phone")):
            errors.append("We need a mobile number in case we run late.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.details(ctx, errors), status=400)
        ctx.session["booking"] = {
            "date": day.isoformat(), "time": time, "service": service,
            "barber": self._who(ctx, service, barber, day, time), "name": ctx.arg("name"), "phone": ctx.arg("phone"),
            "loyalty": bool(ctx.form.get("loyalty")), "reminder": bool(ctx.form.get("reminder")),
            "price": SERVICES[service][2]}
        return ctx.redirect("/book/review")

    @route("GET", "/book/review")
    def review(self, ctx: Ctx):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/book")
        ctx.checkpoint("review", **b)
        club = "<p>You're also joining the Fade Club.</p>" if b["loyalty"] else ""
        body = (f"<h1>4. All good?</h1><p>{SERVICES[b['service']][0]} (EUR {b['price']}, pay in the shop)<br>"
                f"{dates.long(dates.parse(b['date']))} at {b['time']} with {BARBERS[b['barber']]}<br>"
                f"{esc(b['name'])}, {esc(b['phone'])}</p>{club}<form method='post' action='{ctx.url('/book/confirm')}'>"
                "<button class='btn' name='action' value='confirm'>Confirm appointment</button></form>")
        return self.shell(ctx, "All good?", body, popup=False)

    @route("POST", "/book/confirm")
    def confirm(self, ctx: Ctx):
        b = ctx.session.pop("booking", None)
        if not b:
            return ctx.redirect("/book")
        ctx.final("confirm", **b)
        if b["loyalty"]:
            ctx.final("signup", list="fade-club", name=b["name"], phone=b["phone"])
        body = (f"<h1>See you in the chair</h1><p>{dates.long(dates.parse(b['date']))} at {b['time']} with "
                f"{BARBERS[b['barber']]}. Running late? Call 2100 1979.</p>")
        return self.shell(ctx, "Booked", body, popup=False)


SITE = Barber()
