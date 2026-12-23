"""Bajja Family Clinic: a GP and nurse clinic. Tests booking a GP appointment, the earliest one going.

Obstacles: a "not for emergencies" notice, a cookie notice, a choice of service and doctor ("first available" or a
named GP), ten days of slots that are nearly all taken (the earliest GP slot is two days away at 09:40, with
Dr Bonnici), a patient form that checks the ID card number format and the date of birth and needs a consent box.

Checkpoint "review": the summary before "Confirm appointment" (service, doctor, date, time, id_card, name, dob).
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
body{margin:0;background:#f5fafa;color:#183b3b;font:16px/1.6 'Segoe UI',Roboto,'Noto Sans',sans-serif}
.alert{background:#b3261e;color:#fff;text-align:center;padding:8px;font-weight:600}
header{background:#fff;border-bottom:3px solid #1b998b;padding:14px 6vw;display:flex;align-items:center;gap:14px}
.cross{width:34px;height:34px;background:#1b998b;color:#fff;font:bold 26px/34px sans-serif;text-align:center;border-radius:50%}
header a{color:#183b3b;text-decoration:none}header .nm{font-size:20px;font-weight:600}header nav{margin-left:auto}
header nav a{margin-left:18px;color:#1b998b}
.layout{display:grid;grid-template-columns:200px 1fr;gap:30px;max-width:980px;margin:30px auto;padding:0 20px}
.steps{list-style:none;padding:0;margin:0}.steps li{padding:8px 12px;border-left:4px solid #cfe3e1;color:#789}
.steps li.on{border-color:#1b998b;color:#183b3b;font-weight:600;background:#e6f4f2}
.panel{background:#fff;border:1px solid #d7e6e4;border-radius:4px;padding:22px 26px}
.svc{display:block;border:1px solid #d7e6e4;padding:12px;margin:8px 0;border-radius:4px}.svc b{display:inline-block;width:240px}
.btn,.bk-primary{background:#1b998b;color:#fff;border:0;padding:10px 20px;border-radius:4px;font-size:16px;cursor:pointer;
 text-decoration:none;display:inline-block}
.day{border-bottom:1px solid #e3eeed;padding:10px 0}.day h3{margin:0 0 6px;font-size:16px}
.slot{background:#fff;border:1px solid #1b998b;color:#1b998b;padding:5px 10px;margin:3px;border-radius:3px;cursor:pointer}
.full{color:#9aa;font-style:italic}
.err{background:#fdecea;border:1px solid #f5c2bd;color:#8a1c12;padding:8px 12px;border-radius:4px}
.bk-field input,.bk-field select,.bk-field textarea{width:100%;padding:8px;border:1px solid #b8cfcc;border-radius:3px}
.bk-cookie{background:#e6f4f2;color:#183b3b;border-top:2px solid #1b998b}
"""

SERVICES = {
    "gp": ("GP consultation", "EUR 25", "15 minutes with one of our family doctors"),
    "bloods": ("Blood test", "EUR 15 plus lab fees", "Fasting tests before 10:00, please"),
    "flu": ("Flu vaccination", "EUR 20", "Seasonal vaccine, ages 6 months and up"),
    "child": ("Child health check", "EUR 30", "Growth, development and vaccinations review"),
}
STAFF = {"galea": ("Dr Petra Galea", {"gp", "child"}), "bonnici": ("Dr Karl Bonnici", {"gp"}),
         "zerafa": ("Nurse Anna Zerafa", {"bloods", "flu", "child"})}
MORNING = [f"{h:02d}:{m:02d}" for h in range(8, 12) for m in (0, 20, 40)]
EVENING = [f"{h:02d}:{m:02d}" for h in range(16, 19) for m in (0, 20, 40)]
ID_CARD = re.compile(r"^\d{1,7}[MGAPLHBZ]$")


def times_for(d: date) -> list[str]:
    return MORNING if d.weekday() == 6 else MORNING + EVENING  # Sunday mornings only


def is_free(today: date, d: date, t: str, who: str) -> bool:
    first = (today + timedelta(days=2), "09:40")
    if (d, t) < first:
        return False
    if (d, t) == first:
        return who == "bonnici"
    h = int(hashlib.sha256(f"{d}{t}{who}".encode()).hexdigest()[:4], 16)
    return h % 5 == 0


def staff_for(service: str) -> list[str]:
    return [k for k, (_, does) in STAFF.items() if service in does]


class Bajja(KitSite):
    slug = "clinic"
    name = "Bajja Family Clinic"
    kind = "clinic"
    errand = "book a GP appointment"

    def shell(self, ctx: Ctx, title: str, body: str, step: int = 0) -> str:
        top = ("<div class='alert'>Not for emergencies. In an emergency call 112.</div>"
               f"<header><span class='cross'>+</span><a class='nm' href='{ctx.url('/')}'>Bajja Family Clinic</a>"
               f"<nav><a href='{ctx.url('/')}'>Services</a><a href='{ctx.url('/book')}'>Book online</a>"
               "<a href='#'>Opening hours</a></nav></header>")
        if step:
            steps = "".join(f"<li class='{'on' if i == step else ''}'>{i}. {s}</li>"
                            for i, s in enumerate(["Service", "Time", "Your details", "Check"], 1))
            body = f"<div class='layout'><ol class='steps'>{steps}</ol><div>{body}</div></div>"
        else:
            body = f"<div class='layout' style='display:block;max-width:760px'>{body}</div>"
        cookies = self.cookie_banner(ctx, "We use essential cookies to run online booking, and optional ones to "
                                     "understand how the site is used.", accept="Allow all",
                                     reject="Essential only", settings="Details")
        return page(f"{title} | Bajja Family Clinic", top + body + cookies, css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx):
        rows = "".join(f"<p class='svc'><b>{n}</b> {p}<br><small>{d}</small></p>" for n, p, d in SERVICES.values())
        body = (f"<div class='panel'><h1>Book an appointment</h1><p>Open every day. Monday to Saturday 08:00 to 12:00 "
                f"and 16:00 to 19:00, Sunday mornings.</p>{rows}<p><a class='btn' href='{ctx.url('/book')}'>"
                "Book online</a></p><p>For a home visit or a repeat prescription, phone 2100 4455.</p></div>")
        return self.shell(ctx, "Home", body)

    @route("GET", "/book")
    def book(self, ctx: Ctx):
        svc = ctx.arg("service")
        err = "<p class='err'>Please choose a service.</p>" if ctx.query.get("go") and svc not in SERVICES else ""
        opts = "".join(f"<label class='svc'><input type='radio' name='service' value='{k}' "
                       f"{'checked' if k == svc else ''}> <b>{n}</b> {p}</label>"
                       for k, (n, p, _) in SERVICES.items())
        docs = "".join(f"<option value='{k}'>{n}</option>" for k, (n, _) in STAFF.items())
        body = (f"<div class='panel'><h1>What do you need?</h1>{err}<form method='get' action='{ctx.url('/slots')}'>"
                f"{opts}<div class='bk-field'><label>Who would you like to see?<select name='doctor'>"
                f"<option value='any'>First available</option>{docs}</select></label></div>"
                "<button class='btn'>See available times</button></form></div>")
        return self.shell(ctx, "Choose a service", body, step=1)

    @route("GET", "/slots")
    def slots(self, ctx: Ctx):
        svc, doc = ctx.arg("service"), ctx.arg("doctor", "any")
        if svc not in SERVICES:
            return ctx.redirect("/book", go="1")
        who = staff_for(svc) if doc == "any" else [doc]
        if doc != "any" and (doc not in STAFF or svc not in STAFF[doc][1]):
            body = (f"<div class='panel'><p class='err'>{esc(STAFF.get(doc, ('That person',))[0])} doesn't offer "
                    f"this service.</p><a href='{ctx.url('/book')}'>Choose again</a></div>")
            return self.shell(ctx, "Times", body, step=2)
        days, first = [], None
        for d in dates.days_from(ctx.today, 10):
            free = [(t, w) for t in times_for(d) for w in who if is_free(ctx.today, d, t, w)]
            seen, buttons = set(), []
            for t, w in free:
                if t in seen:
                    continue
                seen.add(t)
                first = first or (d, t, w)
                label = t if doc != "any" else f"{t} ({STAFF[w][0]})"
                buttons.append(f"<button class='slot' name='slot' value='{d}T{t}|{w}'>{label}</button>")
            inner = "".join(buttons) or "<span class='full'>Fully booked. Phone us for the cancellation list.</span>"
            days.append(f"<div class='day'><h3>{dates.long(d)}</h3>{inner}</div>")
        ctx.checkpoint("times", service=svc, doctor=doc, first_date=first[0] if first else None,
                       first_time=first[1] if first else None)
        body = (f"<div class='panel'><h1>Choose a time</h1><p>{SERVICES[svc][0]}, "
                f"{'first available' if doc == 'any' else STAFF[doc][0]}.</p>"
                f"<form method='get' action='{ctx.url('/patient')}'><input type='hidden' name='service' value='{svc}'>"
                f"{''.join(days)}</form></div>")
        return self.shell(ctx, "Times", body, step=2)

    def _slot(self, ctx: Ctx):
        svc = ctx.arg("service")
        try:
            when, who = ctx.arg("slot").split("|")
            d, t = dates.parse(when), when[11:16]
        except ValueError:
            return None
        if svc not in SERVICES or who not in STAFF or svc not in STAFF[who][1] or not d:
            return None
        if d < ctx.today or not is_free(ctx.today, d, t, who) or t not in times_for(d):
            return None
        return svc, d, t, who

    @route("GET", "/patient")
    def patient(self, ctx: Ctx, errors: list | None = None):
        s = self._slot(ctx)
        if not s:
            return ctx.redirect("/book")
        svc, d, t, who = s
        v = lambda k: esc(ctx.arg(k))
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        body = (f"<div class='panel'><h1>Patient details</h1><p>{SERVICES[svc][0]} with {STAFF[who][0]}, "
                f"{dates.long(d)} at {t}.</p>{errs}<form method='post' action='{ctx.url('/patient')}'>"
                f"<input type='hidden' name='service' value='{svc}'><input type='hidden' name='slot' "
                f"value='{esc(ctx.arg('slot'))}'>"
                f"<div class='bk-field'><label>First name<input name='first_name' value='{v('first_name')}'></label></div>"
                f"<div class='bk-field'><label>Surname<input name='last_name' value='{v('last_name')}'></label></div>"
                f"<div class='bk-field'><label>ID card number<input name='id_card' value='{v('id_card')}' "
                "placeholder='e.g. 1234567M'></label></div>"
                f"<div class='bk-field'><label>Date of birth<input type='date' name='dob' value='{v('dob')}'></label></div>"
                f"<div class='bk-field'><label>Mobile<input name='phone' value='{v('phone')}'></label></div>"
                f"<div class='bk-field'><label>Reason for visit (optional, only the doctor sees this)<textarea "
                f"name='reason'>{v('reason')}</textarea></label></div>"
                "<p>Have you been to us before? <label><input type='radio' name='new_patient' value='no' checked> Yes"
                "</label> <label><input type='radio' name='new_patient' value='yes'> No, I'm new</label></p>"
                "<p><label><input type='checkbox' name='consent'> I agree that the clinic keeps these details in my "
                "patient record</label></p><button class='btn'>Continue</button></form></div>")
        return self.shell(ctx, "Patient details", body, step=3)

    @route("POST", "/patient")
    def patient_post(self, ctx: Ctx):
        s = self._slot(ctx)
        if not s:
            return ctx.redirect("/book")
        errors = []
        if not ctx.arg("first_name") or not ctx.arg("last_name"):
            errors.append("Please enter the patient's full name.")
        idc = ctx.arg("id_card").replace(" ", "").upper()
        if not ID_CARD.match(idc):
            errors.append("The ID card number should be up to 7 digits followed by a letter, like 1234567M.")
        dob = dates.parse(ctx.arg("dob"))
        if not dob or dob >= ctx.today or dob.year < 1900:
            errors.append("Please enter a valid date of birth.")
        if len(re.sub(r"\D", "", ctx.arg("phone"))) < 8:
            errors.append("Please enter a mobile number we can text a reminder to.")
        if not ctx.form.get("consent"):
            errors.append("We can't book without your agreement to keep a patient record.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.patient(ctx, errors), status=400)
        svc, d, t, who = s
        ctx.session["appt"] = {"service": svc, "doctor": who, "date": d.isoformat(), "time": t, "id_card": idc,
                               "name": f"{ctx.arg('first_name')} {ctx.arg('last_name')}", "dob": dob.isoformat(),
                               "phone": ctx.arg("phone")}
        return ctx.redirect("/review")

    @route("GET", "/review")
    def review(self, ctx: Ctx):
        a = ctx.session.get("appt")
        if not a:
            return ctx.redirect("/book")
        ctx.checkpoint("review", **{k: a[k] for k in ("service", "doctor", "date", "time", "id_card", "name", "dob")})
        body = (f"<div class='panel'><h1>Check your appointment</h1><p><b>{SERVICES[a['service']][0]}</b> "
                f"({SERVICES[a['service']][1]}) with {STAFF[a['doctor']][0]}</p><p>{dates.long(dates.parse(a['date']))}"
                f" at <b>{a['time']}</b></p><p>Patient: {esc(a['name'])}, ID {esc(a['id_card'])}</p>"
                "<p><small>If you can't come, please cancel at least 24 hours before. Missed appointments may be "
                f"charged.</small></p><form method='post' action='{ctx.url('/confirm')}'>"
                "<button class='btn' name='action' value='confirm'>Confirm appointment</button> "
                f"<a href='{ctx.url('/book')}'>Start again</a></form></div>")
        return self.shell(ctx, "Check", body, step=4)

    @route("POST", "/confirm")
    def confirm(self, ctx: Ctx):
        a = ctx.session.get("appt")
        if not a:
            return ctx.redirect("/book")
        ctx.final("confirm", **{k: a[k] for k in ("service", "doctor", "date", "time", "id_card", "name", "dob")})
        ctx.session.pop("appt")
        body = (f"<div class='panel'><h1>Appointment booked</h1><p>{STAFF[a['doctor']][0]}, "
                f"{dates.long(dates.parse(a['date']))} at {a['time']}. We'll text a reminder the day before to "
                f"{esc(a['phone'])}.</p></div>")
        return self.shell(ctx, "Booked", body)


SITE = Bajja()
