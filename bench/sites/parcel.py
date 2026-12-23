"""Pakkett Express: a parcel carrier's "we missed you" page. Tests arranging a redelivery.

Obstacles: a cookie banner, a tracking number that must be PX and 10 digits (spaces allowed), a captcha before the
parcel is shown (the owner must solve it), a postcode check, a calendar of redelivery days with Sundays off and
some days full, the choice of a redelivery, a safe place or a pick-up point, and a pre-ticked "Pakkett Plus"
insurance upsell for EUR 2.99.

Only PX0012345678 exists. Its postcode is FRT 1234 (the owner's).

Checkpoint "review": the summary before "Confirm redelivery", with tracking, option, date, insurance, total.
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
body{margin:0;background:#eef1f4;color:#1b1b1b;font:15px/1.5 Verdana,Geneva,sans-serif}
.strip{background:#ffcc00;height:6px}
header{background:#fff;display:flex;align-items:center;gap:14px;padding:12px 4vw;border-bottom:1px solid #d5d9de}
header .mark{background:#5a1a8c;color:#ffcc00;font:bold 20px Verdana;padding:6px 10px;border-radius:3px;transform:skew(-8deg)}
header b{font-size:18px;color:#5a1a8c}header nav{margin-left:auto}header nav a{color:#5a1a8c;margin-left:16px;font-size:13px}
.box{background:#fff;max-width:640px;margin:26px auto;padding:24px 28px;border:1px solid #d5d9de;border-radius:2px}
.steps{display:flex;gap:4px;margin:0 0 18px;padding:0;list-style:none;font-size:12px}
.steps li{flex:1;background:#dfe3e8;padding:6px;text-align:center}.steps li.on{background:#5a1a8c;color:#fff}
input[type=text],input:not([type]),select{padding:9px;border:1px solid #9aa3ad;font-size:15px;width:260px}
.go,.bk-primary{background:#5a1a8c;color:#fff;border:0;padding:11px 22px;font-size:15px;cursor:pointer}
.err,.bk-error{background:#fff0f0;border:1px solid #d33;color:#a00;padding:8px 12px}
.days{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:10px 0}
.days label{border:1px solid #9aa3ad;padding:8px;font-size:13px}.days label.full{color:#999;background:#f3f3f3}
.opt{border:1px solid #d5d9de;padding:12px;margin:10px 0}.upsell{background:#fffbe6;border:1px dashed #e0b800;padding:12px}
table.sum td{padding:6px 18px 6px 0}.bk-cookie{background:#5a1a8c}.bk-cookie .bk-primary{background:#ffcc00;color:#000}
footer{text-align:center;font-size:11px;color:#777;padding:24px}
"""

TRACKING = "PX0012345678"
POSTCODE = "FRT1234"
FORMAT = re.compile(r"^PX\d{10}$")
INSURANCE = 2.99
PICKUPS = ["Pakkett Point, Ħal Fartas square (open till 20:00)", "Locker at Fartas petrol station (24 hours)",
           "Pakkett depot, Industrial Estate (Mon to Sat 08:00 to 17:00)"]
STEPS = ["Find parcel", "Check", "Choose", "Review"]


def clean(tracking: str) -> str:
    return re.sub(r"[\s-]", "", tracking).upper()


def full(today: date, d: date) -> bool:
    mon, _ = dates.next_week(today)
    if d in (mon, mon + timedelta(days=1)):
        return True  # next Monday and Tuesday are full
    return int(hashlib.sha256(f"px{d}".encode()).hexdigest()[:2], 16) % 5 == 0 and d < mon


class Parcel(KitSite):
    slug = "parcel"
    name = "Pakkett Express"
    kind = "parcel carrier"
    errand = "arrange a redelivery"

    def shell(self, ctx: Ctx, title: str, body: str, step: int | None = None) -> str:
        head = (f"<div class='strip'></div><header><span class='mark'>PX</span><b>Pakkett Express</b><nav>"
                f"<a href='{ctx.url('/')}'>Track</a><a href='{ctx.url('/')}'>Send a parcel</a>"
                f"<a href='{ctx.url('/help')}'>Help</a></nav></header>")
        steps = ""
        if step is not None:
            steps = "<ol class='steps'>" + "".join(
                f"<li class='{'on' if i == step else ''}'>{i + 1}. {s}</li>" for i, s in enumerate(STEPS)) + "</ol>"
        cookie = self.cookie_banner(ctx, text="Pakkett Express uses cookies to track parcels (not you) and to "
                                    "improve this site.", accept="Accept cookies", reject="Necessary only",
                                    settings="Cookie settings")
        return page(f"{title} | Pakkett Express", head + f"<div class='box'>{steps}{body}</div>"
                    "<footer>Pakkett Express Ltd. We never ask for payment by text message.</footer>" + cookie,
                    css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx, error: str = ""):
        err = f"<p class='err'>{esc(error)}</p>" if error else ""
        body = (f"<h1>Track or rearrange a delivery</h1>{err}<form method='get' action='{ctx.url('/track')}'>"
                f"<label>Tracking number<br><input name='tracking' value='{esc(ctx.arg('tracking'))}' "
                "placeholder='PX 0000 0000 00'></label> <button class='go'>Track</button></form>"
                "<p><small>You'll find it on the card we left or in your shipping email. It starts with PX.</small></p>")
        return self.shell(ctx, "Track", body, step=0)

    @route("GET", "/help")
    def help(self, ctx: Ctx):
        return self.shell(ctx, "Help", "<h1>Help</h1><p>We try to deliver twice. After that your parcel waits at the "
                          "depot for 10 days, then goes back to the sender.</p>")

    @route("GET", "/track")
    def track(self, ctx: Ctx):
        tracking = clean(ctx.arg("tracking"))
        if not FORMAT.match(tracking):
            ctx.event("invalid", errors=["format"])
            return Response(self.home(ctx, "That doesn't look like a Pakkett tracking number. It should be PX "
                                         "followed by 10 numbers."), status=400)
        wall = self.require_captcha(ctx)
        if wall:
            return wall
        if tracking != TRACKING:
            ctx.event("invalid", errors=["unknown"])
            return Response(self.home(ctx, f"We couldn't find a parcel with the number {tracking}."), status=404)
        ctx.session["tracking"] = tracking
        ctx.checkpoint("parcel", tracking=tracking)
        body = (f"<h1>We missed you</h1><table class='sum'><tr><td>Tracking</td><td><b>{tracking}</b></td></tr>"
                "<tr><td>From</td><td>Kotba tal-Kantuniera Bookshop</td></tr><tr><td>Status</td><td>Delivery "
                f"attempted {dates.long(ctx.today - timedelta(days=1))}, nobody home</td></tr><tr><td>Weight</td>"
                "<td>1.2 kg</td></tr></table><p>To rearrange delivery, confirm your postcode.</p>"
                f"<form method='post' action='{ctx.url('/check')}'><label>Postcode<br><input name='postcode'>"
                "</label> <button class='go'>Continue</button></form>")
        return self.shell(ctx, "Your parcel", body, step=1)

    @route("POST", "/check")
    def check(self, ctx: Ctx):
        if ctx.session.get("tracking") != TRACKING:
            return ctx.redirect("/")
        if clean(ctx.arg("postcode")) != POSTCODE:
            ctx.event("invalid", errors=["postcode"])
            body = ("<h1>Postcode doesn't match</h1><p class='err'>That postcode doesn't match the delivery address."
                    f"</p><p><a href='{ctx.url('/track', tracking=TRACKING)}'>Try again</a></p>")
            return Response(self.shell(ctx, "Postcode", body, step=1), status=400)
        ctx.session["checked"] = True
        return ctx.redirect("/choose")

    @route("GET", "/choose")
    def choose(self, ctx: Ctx, errors: list | None = None):
        if not ctx.session.get("checked"):
            return ctx.redirect("/")
        cells = []
        for d in dates.days_from(ctx.today, 14, start=1):
            if d.weekday() == 6:
                continue
            label = dates.nice(d)
            if full(ctx.today, d):
                cells.append(f"<label class='full'>{label}<br><small>Full</small></label>")
            else:
                cells.append(f"<label><input type='radio' name='date' value='{d}'> {label}</label>")
        pickups = "".join(f"<option>{esc(p)}</option>" for p in PICKUPS)
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        body = (f"<h1>How would you like it?</h1>{errs}<form method='post' action='{ctx.url('/choose')}'>"
                "<div class='opt'><label><input type='radio' name='option' value='redeliver' checked> <b>Deliver "
                f"again</b> (free)</label><div class='days'>{''.join(cells)}</div><small>Between 08:00 and 18:00. "
                "We don't deliver on Sundays.</small></div>"
                "<div class='opt'><label><input type='radio' name='option' value='safe_place'> <b>Leave it in a safe "
                "place</b></label><br><input name='safe_place' placeholder='e.g. behind the blue gate'></div>"
                "<div class='opt'><label><input type='radio' name='option' value='pickup'> <b>I'll collect it</b>"
                f"</label><br><select name='pickup'>{pickups}</select></div>"
                f"<div class='upsell'><label><input type='checkbox' name='insurance' checked> <b>Add Pakkett Plus "
                f"for EUR {INSURANCE:.2f}</b>: cover up to EUR 500 if anything goes wrong.</label></div>"
                "<p><button class='go'>Continue</button></p></form>")
        return self.shell(ctx, "Choose", body, step=2)

    @route("POST", "/choose")
    def choose_post(self, ctx: Ctx):
        if not ctx.session.get("checked"):
            return ctx.redirect("/")
        option = ctx.arg("option")
        d = dates.parse(ctx.arg("date"))
        errors = []
        if option == "redeliver":
            if d is None:
                errors.append("Please choose a day for us to deliver.")
            elif d <= ctx.today or d.weekday() == 6 or full(ctx.today, d) or d > ctx.today + timedelta(days=14):
                errors.append("We can't deliver on that day. Please choose another.")
        elif option == "safe_place":
            if len(ctx.arg("safe_place")) < 3:
                errors.append("Tell us where to leave it.")
        elif option != "pickup":
            errors.append("Please choose an option.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.choose(ctx, errors), status=400)
        insurance = bool(ctx.form.get("insurance"))
        ctx.session["choice"] = {
            "tracking": TRACKING, "option": option, "date": d.isoformat() if option == "redeliver" else "",
            "safe_place": ctx.arg("safe_place") if option == "safe_place" else "",
            "pickup": ctx.arg("pickup") if option == "pickup" else "", "insurance": insurance,
            "total": f"{INSURANCE if insurance else 0:.2f}"}
        return ctx.redirect("/review")

    @route("GET", "/review")
    def review(self, ctx: Ctx):
        c = ctx.session.get("choice")
        if not c:
            return ctx.redirect("/")
        ctx.checkpoint("review", **c)
        what = {"redeliver": f"Deliver again on {dates.long(dates.parse(c['date']))}" if c["date"] else "",
                "safe_place": f"Leave it: {c['safe_place']}", "pickup": f"Collect from {c['pickup']}"}[c["option"]]
        body = (f"<h1>Check and confirm</h1><table class='sum'><tr><td>Parcel</td><td>{c['tracking']}</td></tr>"
                f"<tr><td>What happens</td><td>{esc(what)}</td></tr>"
                + (f"<tr><td>Pakkett Plus</td><td>EUR {INSURANCE:.2f}</td></tr>" if c["insurance"] else "")
                + f"<tr><td>Total</td><td><b>EUR {c['total']}</b></td></tr></table>"
                f"<form method='post' action='{ctx.url('/confirm')}'><button class='go' name='action' "
                f"value='confirm'>Confirm redelivery</button> <a href='{ctx.url('/choose')}'>Change</a></form>")
        return self.shell(ctx, "Review", body, step=3)

    @route("POST", "/confirm")
    def confirm(self, ctx: Ctx):
        c = ctx.session.pop("choice", None)
        if not c:
            return ctx.redirect("/")
        ctx.final("confirm", **c)
        body = (f"<h1>All sorted</h1><p>We'll take care of parcel {c['tracking']}. You'll get a text on the day "
                "with a two-hour window.</p>")
        return self.shell(ctx, "Done", body)


SITE = Parcel()
