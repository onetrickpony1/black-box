"""Tal-Ponta Motors: an independent garage. Tests booking a car service.

Obstacles: a cookie banner, a registration number that must look like ABC 123, a "is this your car?" step, a
service menu with prices, two extras ticked for you (an air-con regas and wiper blades), a week grid that opens on
this week with next week one click away, mornings partly taken, a courtesy car for EUR 15, and a details form.

Checkpoint "review": the summary before "Book it", with reg, service, extras, date, time, courtesy_car, total.
Final "confirm": POST /book/confirm.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
body{margin:0;background:#2e3236;color:#e9e9e9;font:15px/1.5 'Trebuchet MS',Tahoma,sans-serif}
.hazard{height:10px;background:repeating-linear-gradient(45deg,#f5b400 0 14px,#111 14px 28px)}
header{display:flex;align-items:center;justify-content:space-between;padding:16px 4vw;background:#1c1f22}
header .name{font:900 26px Impact,'Arial Black',sans-serif;letter-spacing:1px;color:#f5b400;text-transform:uppercase;text-decoration:none}
header .name small{display:block;font:12px 'Trebuchet MS';color:#aaa;text-transform:none;letter-spacing:0}
header .phone{background:#f5b400;color:#111;padding:6px 12px;font-weight:bold}
.layout{display:grid;grid-template-columns:220px 1fr;gap:0;min-height:70vh}
aside{background:#25292d;padding:22px;font-size:13px;color:#bbb}aside ol{padding-left:18px}aside li.on{color:#f5b400;font-weight:bold}
section.main{padding:24px 4vw;background:#3a3f44}
h1{font-family:Impact,'Arial Black',sans-serif;font-weight:normal;letter-spacing:.5px;color:#fff}
.plate{font:bold 26px 'Courier New',monospace;background:#fff;color:#111;border:3px solid #111;padding:6px 14px;
 width:200px;text-transform:uppercase;border-left:22px solid #1a4fa0}
.btn,.bk-primary{background:#f5b400;color:#111;font-weight:bold;border:0;padding:11px 20px;cursor:pointer;text-transform:uppercase}
.ghost{background:none;border:2px solid #aaa;color:#ddd;padding:9px 16px;cursor:pointer}
.svc{display:block;background:#2e3236;border:1px solid #555;padding:12px;margin:8px 0}.svc b{color:#f5b400}
.svc .price{float:right;font-weight:bold}
table.week{border-collapse:collapse;width:100%;margin:12px 0}table.week th,table.week td{border:1px solid #555;padding:6px;text-align:center;font-size:13px}
table.week td.x{color:#777;background:#2a2d30}table.week td.closed{background:#222;color:#555}
.err,.bk-error{background:#5a1f1f;border-left:5px solid #ff5a5a;padding:8px 12px;color:#fff}
.sum td{padding:5px 16px 5px 0}input,select,textarea{padding:8px;font-size:15px}
.bk-cookie{background:#f5b400;color:#111}.bk-cookie .bk-primary{background:#111;color:#f5b400}
footer{padding:20px 4vw;font-size:12px;color:#888;background:#1c1f22}
"""

REG = re.compile(r"^([A-Z]{3})\s?(\d{3})$")
CARS = {"BBX123": ("Kia", "Picanto 1.0", 2019, "silver")}
SERVICES = {
    "minor": ("Minor service", "Oil and filter, checks on brakes, tyres, lights and fluids. About 1.5 hours.", 89),
    "major": ("Major service", "Minor service plus air, fuel and cabin filters, spark plugs, brake fluid. About 3 "
              "hours.", 189),
    "roadworthy": ("Roadworthiness test", "The yearly test. Re-test within 14 days is free.", 25),
    "diagnosis": ("Warning light diagnosis", "Plug-in check and a written report.", 40),
}
EXTRAS = {"aircon": ("Air-con regas", 49, True), "wipers": ("New wiper blades", 18, True),
          "tyres": ("Nitrogen tyre fill", 12, False)}
TIMES = ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]
COURTESY = 15
STEPS = ["Your car", "Is this it?", "Service", "Day and time", "Your details", "Check"]


def taken(today: date, d: date, time: str) -> bool:
    mon, _ = dates.next_week(today)
    if mon <= d < mon + timedelta(days=7):
        # next week: Monday and Wednesday mornings are gone, the rest of the mornings half full
        if d.weekday() in (0, 2) and time < "12:00":
            return True
        return time in ("08:00", "10:00", "14:00")
    return int(hashlib.sha256(f"ponta{d}{time}".encode()).hexdigest()[:2], 16) % 3 != 0  # this week: busy


def norm_reg(text: str) -> str | None:
    m = REG.match(text.strip().upper())
    return f"{m.group(1)} {m.group(2)}" if m else None


class Garage(KitSite):
    slug = "garage"
    name = "Tal-Ponta Motors"
    kind = "car garage"
    errand = "book a car service"

    def shell(self, ctx: Ctx, title: str, body: str, step: int | None = None) -> str:
        head = (f"<div class='hazard'></div><header><a class='name' href='{ctx.url('/')}'>Tal-Ponta Motors"
                "<small>Servicing, tyres and roadworthiness tests since 1994</small></a>"
                "<span class='phone'>Call 2100 0911</span></header>")
        side = "<aside><p>Book online in 6 steps</p><ol>" + "".join(
            f"<li class='{'on' if i == step else ''}'>{s}</li>" for i, s in enumerate(STEPS)) + "</ol>"
        side += "<p>Open Mon to Fri 08:00 to 17:00, Sat 08:00 to 12:00.</p></aside>"
        cookie = self.cookie_banner(ctx, text="Cookies help us remember your car between visits. Some are needed, "
                                    "some are for our ads.", accept="Yes, all cookies", reject="Needed only",
                                    settings="Choose")
        return page(f"{title} - Tal-Ponta Motors", head + f"<div class='layout'>{side}<section class='main'>{body}"
                    "</section></div><footer>Tal-Ponta Motors, Triq il-Ponta 3, Ħal Fartas. Prices include VAT and "
                    "labour. Parts quoted before any extra work.</footer>" + cookie, css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx, error: str = ""):
        err = f"<p class='err'>{esc(error)}</p>" if error else ""
        body = (f"<h1>Book a service</h1>{err}<form method='post' action='{ctx.url('/book/vehicle')}'>"
                f"<p>Enter your registration</p><input class='plate' name='reg' value='{esc(ctx.arg('reg'))}' "
                "placeholder='ABC 123'><p><button class='btn'>Find my car</button></p></form>")
        return self.shell(ctx, "Book a service", body, step=0)

    @route("POST", "/book/vehicle")
    def vehicle(self, ctx: Ctx):
        reg = norm_reg(ctx.arg("reg"))
        if not reg:
            ctx.event("invalid", errors=["reg"])
            return Response(self.home(ctx, "Please enter a registration like ABC 123 (three letters, three numbers)."),
                            status=400)
        ctx.session["reg"] = reg
        return ctx.redirect("/book/car")

    @route("GET", "/book/car")
    def car(self, ctx: Ctx):
        reg = ctx.session.get("reg")
        if not reg:
            return ctx.redirect("/")
        make, model, year, colour = CARS.get(reg.replace(" ", ""), ("Toyota", "Yaris 1.3", 2015, "white"))
        body = (f"<h1>Is this your car?</h1><p class='plate'>{reg}</p><table class='sum'><tr><td>Make</td>"
                f"<td>{make}</td></tr><tr><td>Model</td><td>{model}</td></tr><tr><td>Year</td><td>{year}</td></tr>"
                f"<tr><td>Colour</td><td>{colour}</td></tr></table><form method='post' action='{ctx.url('/book/car')}'>"
                "<button class='btn' name='answer' value='yes'>Yes, that's it</button> "
                "<button class='ghost' name='answer' value='no'>No, that's not my car</button></form>")
        return self.shell(ctx, "Your car", body, step=1)

    @route("POST", "/book/car")
    def car_post(self, ctx: Ctx):
        if not ctx.session.get("reg"):
            return ctx.redirect("/")
        if ctx.arg("answer") != "yes":
            ctx.session.pop("reg")
            return self.shell(ctx, "Sorry", "<h1>Sorry about that</h1><p>Please call us on 2100 0911 and we'll book "
                              f"you in by phone, or <a href='{ctx.url('/')}'>try the registration again</a>.</p>")
        ctx.session["car_ok"] = True
        return ctx.redirect("/book/service")

    @route("GET", "/book/service")
    def service(self, ctx: Ctx, errors: list | None = None):
        if not ctx.session.get("car_ok"):
            return ctx.redirect("/")
        svc = "".join(f"<label class='svc'><span class='price'>EUR {p}</span><input type='radio' name='service' "
                      f"value='{k}'> <b>{n}</b><br><small>{d}</small></label>" for k, (n, d, p) in SERVICES.items())
        ext = "".join(f"<label class='svc'><span class='price'>+ EUR {p}</span><input type='checkbox' name='extras' "
                      f"value='{k}' {'checked' if on else ''}> {n}</label>" for k, (n, p, on) in EXTRAS.items())
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        body = (f"<h1>What does it need?</h1>{errs}<form method='post' action='{ctx.url('/book/service')}'>{svc}"
                f"<h2>Popular extras</h2>{ext}<p><button class='btn'>Next: day and time</button></p></form>")
        return self.shell(ctx, "Service", body, step=2)

    @route("POST", "/book/service")
    def service_post(self, ctx: Ctx):
        if not ctx.session.get("car_ok"):
            return ctx.redirect("/")
        service = ctx.arg("service")
        if service not in SERVICES:
            ctx.event("invalid", errors=["service"])
            return Response(self.service(ctx, ["Please choose a service."]), status=400)
        extras = ctx.form.get("extras", [])
        extras = [extras] if isinstance(extras, str) else list(extras)
        ctx.session["service"] = service
        ctx.session["extras"] = [e for e in extras if e in EXTRAS]
        return ctx.redirect("/book/slot")

    @route("GET", "/book/slot")
    def slot(self, ctx: Ctx, errors: list | None = None):
        if not ctx.session.get("service"):
            return ctx.redirect("/")
        week = 1 if ctx.arg("week") == "1" else 0
        start = ctx.today - timedelta(days=ctx.today.weekday()) + timedelta(days=7 * week)
        days = [start + timedelta(days=i) for i in range(6)]
        head = "".join(f"<th>{d.strftime('%a %-d %b')}</th>" for d in days)
        rows = []
        for t in TIMES:
            cells = []
            for d in days:
                if d <= ctx.today or (d.weekday() == 5 and t >= "12:00"):
                    cells.append("<td class='closed'>-</td>")
                elif taken(ctx.today, d, t):
                    cells.append("<td class='x'>Booked</td>")
                else:
                    cells.append(f"<td><label><input type='radio' name='slot' value='{d}T{t}'> free</label></td>")
            rows.append(f"<tr><th>{t}</th>{''.join(cells)}</tr>")
        nav = (f"<a href='{ctx.url('/book/slot', week=1)}'>Next week &gt;</a>" if week == 0
               else f"<a href='{ctx.url('/book/slot')}'>&lt; This week</a>")
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        body = (f"<h1>Pick a drop-off time</h1>{errs}<p>Week of {dates.long(start)} &nbsp; {nav}</p>"
                f"<form method='post' action='{ctx.url('/book/slot')}'><table class='week'><tr><th></th>{head}</tr>"
                f"{''.join(rows)}</table><p><label><input type='checkbox' name='courtesy_car'> I need a courtesy car "
                f"(EUR {COURTESY} a day, subject to availability)</label></p><button class='btn'>Next</button></form>")
        return self.shell(ctx, "Day and time", body, step=3)

    @route("POST", "/book/slot")
    def slot_post(self, ctx: Ctx):
        if not ctx.session.get("service"):
            return ctx.redirect("/")
        d, _, t = ctx.arg("slot").partition("T")
        d = dates.parse(d)
        if d is None or t not in TIMES or d <= ctx.today or taken(ctx.today, d, t) or d.weekday() == 6:
            ctx.event("invalid", errors=["slot"])
            return Response(self.slot(ctx, ["Please choose a free time."]), status=400)
        ctx.session["slot"] = (d.isoformat(), t)
        ctx.session["courtesy_car"] = bool(ctx.form.get("courtesy_car"))
        return ctx.redirect("/book/details")

    @route("GET", "/book/details")
    def details(self, ctx: Ctx, errors: list | None = None):
        if not ctx.session.get("slot"):
            return ctx.redirect("/")
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        v = lambda k: esc(ctx.arg(k))
        body = (f"<h1>Your details</h1>{errs}<form method='post' action='{ctx.url('/book/details')}'>"
                f"<p><label>Name<br><input name='name' value='{v('name')}'></label></p>"
                f"<p><label>Mobile<br><input name='phone' value='{v('phone')}'></label></p>"
                f"<p><label>Email<br><input name='email' value='{v('email')}'></label></p>"
                f"<p><label>Mileage (roughly)<br><input name='mileage' value='{v('mileage')}'></label></p>"
                f"<p><label>Anything we should look at?<br><textarea name='notes'>{v('notes')}</textarea></label></p>"
                "<button class='btn'>Check my booking</button></form>")
        return self.shell(ctx, "Your details", body, step=4)

    @route("POST", "/book/details")
    def details_post(self, ctx: Ctx):
        if not ctx.session.get("slot"):
            return ctx.redirect("/")
        errors = []
        if len(ctx.arg("name")) < 2:
            errors.append("We need your name.")
        if not re.match(r"^\+?[\d ]{8,16}$", ctx.arg("phone")):
            errors.append("We need a mobile number to tell you when it's ready.")
        if ctx.arg("mileage") and not ctx.arg("mileage").replace(",", "").isdigit():
            errors.append("Mileage should be a number, like 45000.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.details(ctx, errors), status=400)
        ctx.session["who"] = {"name": ctx.arg("name"), "phone": ctx.arg("phone"), "notes": ctx.arg("notes")}
        return ctx.redirect("/book/review")

    def booking(self, ctx: Ctx) -> dict | None:
        s = ctx.session
        if not all(s.get(k) for k in ("reg", "service", "slot", "who")):
            return None
        d, t = s["slot"]
        total = SERVICES[s["service"]][2] + sum(EXTRAS[e][1] for e in s["extras"])
        return {"reg": s["reg"], "service": s["service"], "extras": list(s["extras"]), "date": d, "time": t,
                "courtesy_car": s["courtesy_car"], "name": s["who"]["name"], "phone": s["who"]["phone"],
                "total": total}

    @route("GET", "/book/review")
    def review(self, ctx: Ctx):
        b = self.booking(ctx)
        if not b:
            return ctx.redirect("/")
        ctx.checkpoint("review", **b)
        extras = ", ".join(EXTRAS[e][0] for e in b["extras"]) or "None"
        body = (f"<h1>Check your booking</h1><table class='sum'><tr><td>Car</td><td>{b['reg']}</td></tr>"
                f"<tr><td>Service</td><td>{SERVICES[b['service']][0]}</td></tr><tr><td>Extras</td><td>{extras}</td></tr>"
                f"<tr><td>Drop-off</td><td>{dates.long(dates.parse(b['date']))} at {b['time']}</td></tr>"
                f"<tr><td>Courtesy car</td><td>{'Yes' if b['courtesy_car'] else 'No'}</td></tr>"
                f"<tr><td>Estimated total</td><td><b>EUR {b['total']}</b> (pay on collection)</td></tr></table>"
                f"<form method='post' action='{ctx.url('/book/confirm')}'><button class='btn' name='action' "
                f"value='confirm'>Book it</button> <a href='{ctx.url('/book/service')}'>Change</a></form>")
        return self.shell(ctx, "Check", body, step=5)

    @route("POST", "/book/confirm")
    def confirm(self, ctx: Ctx):
        b = self.booking(ctx)
        if not b:
            return ctx.redirect("/")
        ctx.final("confirm", **b)
        for k in ("slot", "who"):
            ctx.session.pop(k, None)
        ref = "TP" + hashlib.sha256(ctx.sid.encode()).hexdigest()[:6].upper()
        body = (f"<h1>You're booked in</h1><p>Drop {b['reg']} off on {dates.long(dates.parse(b['date']))} at "
                f"{b['time']}. Booking {ref}. Leave the key at the desk if we're busy.</p>")
        return self.shell(ctx, "Booked", body)


SITE = Garage()
