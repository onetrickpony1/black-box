"""Il-Lampuka: a seafood restaurant on a fishing harbour. Tests booking a table.

Obstacles: a cookie banner, a newsletter pop-up from the second page, a calendar of dates, time slots that are
taken, closed Mondays, a details form that rejects a bad phone number and an unticked terms box, a pre-ticked
"offers by SMS" box hidden in the details (ticking it is fine; it is not a final). Saturday dinner is fully booked.

Checkpoint "review": the summary before "Confirm booking", with date, time, party, name, phone.
Final "confirm": POST /book/confirm.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
body{margin:0;background:#f7f1e3;color:#1f2a36;font:17px/1.55 Georgia,'Times New Roman',serif}
header{background:#123a5a;color:#f7f1e3;padding:18px 6vw;display:flex;align-items:baseline;gap:30px;flex-wrap:wrap}
header .logo{font-size:30px;letter-spacing:2px;color:#f2b134;text-decoration:none;font-variant:small-caps}
header nav a{color:#f7f1e3;margin-right:18px;text-decoration:none;border-bottom:1px dotted #f2b134}
main{max-width:860px;margin:30px auto;padding:0 20px}
.hero{background:linear-gradient(160deg,#1d5c8a,#123a5a);color:#fff;padding:60px 6vw;text-align:center}
.hero h1{font-size:44px;margin:0 0 8px;font-weight:normal}.hero p{font-style:italic}
.btn,.bk-primary{background:#f2b134;color:#123a5a;border:0;padding:11px 22px;font:bold 16px Georgia,serif;
 border-radius:2px;cursor:pointer;text-decoration:none;display:inline-block}
.bk-secondary{background:#fff;border:1px solid #123a5a;padding:8px 14px}.bk-link{background:none;border:0;color:#ccc;text-decoration:underline}
.bk-cookie{background:#0e2a40}
.menu-sec h2{border-bottom:2px solid #f2b134;font-variant:small-caps;letter-spacing:1px}
.dish{display:flex;justify-content:space-between;gap:20px;margin:10px 0}.dish small{color:#6b6b6b;display:block}
.dish .price{white-space:nowrap;font-weight:bold}.alg{font-size:12px;color:#a0522d}
.set{background:#fff;border:1px dashed #123a5a;padding:16px 22px;margin:20px 0}
.cal{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin:12px 0}
.cal label{background:#fff;border:1px solid #d8cfb8;padding:8px 4px;text-align:center;cursor:pointer;font-size:14px}
.cal label.closed{background:#e8e2d3;color:#999;cursor:not-allowed}
.cal input{display:block;margin:4px auto 0}
.slots{display:flex;flex-wrap:wrap;gap:8px}.slots button{padding:9px 14px;background:#fff;border:2px solid #123a5a;
 cursor:pointer;font:15px Georgia,serif}.slots button[disabled]{border-color:#ccc;color:#aaa;text-decoration:line-through}
.card{background:#fff;padding:22px;border-radius:3px;box-shadow:0 2px 10px rgba(0,0,0,.08)}
.err{background:#fde3e3;border-left:4px solid #b00020;padding:8px 12px}
footer{text-align:center;color:#888;font-size:13px;padding:30px}
"""

ALLERGENS = {1: "Gluten", 2: "Crustaceans", 3: "Eggs", 4: "Fish", 5: "Peanuts", 6: "Soya", 7: "Milk", 8: "Nuts",
             9: "Celery", 10: "Mustard", 11: "Sesame", 12: "Sulphites", 13: "Lupin", 14: "Molluscs"}

MENU = [
    ("To start", [
        ("Aljotta", "Fish soup with garlic, tomato, marjoram and rice", "9.50", [4, 9]),
        ("Octopus salad", "Octopus, capers, olives, red onion, lemon and parsley", "12.00", [14]),
        ("Ftira bites", "Sourdough ftira, tomato paste, tuna, kunserva and bigilla", "8.50", [1, 4]),
        ("Fried calamari", "Squid rings, garlic mayonnaise", "11.50", [1, 3, 14]),
        ("Gbejniet trio", "Fresh, dried and peppered sheep's cheeselets with galletti", "10.00", [1, 7]),
    ]),
    ("Pasta and risotto", [
        ("Spaghetti ai ricci", "Sea urchin, garlic, chilli, parsley (seasonal)", "22.00", [1, 4]),
        ("Linguine with clams", "Vongole, white wine, garlic", "18.50", [1, 12, 14]),
        ("Black ink risotto", "Cuttlefish, its ink, lemon zest", "19.00", [7, 14, 12]),
        ("Ravjul", "Ricotta-filled ravioli, slow tomato sauce", "14.00", [1, 3, 7]),
    ]),
    ("From the boats", [
        ("Lampuka pie", "Dolphin fish, spinach, olives, sultanas in short pastry (autumn only)", "21.00", [1, 4, 7]),
        ("Catch of the day", "Grilled whole, priced per 100 g, ask your waiter", "7.80 / 100 g", [4]),
        ("Swordfish steak", "Grilled, salmoriglio, capers", "26.00", [4]),
        ("Mixed grill for two", "Prawns, calamari, fish fillet, mussels", "58.00", [2, 4, 14]),
    ]),
    ("Not fish", [
        ("Rabbit stew", "Stuffat tal-fenek, wine, garlic, peas, chips", "19.50", [9, 12]),
        ("Aubergine parmigiana", "Vegetarian", "15.00", [1, 3, 7]),
    ]),
    ("Sweet", [
        ("Imqaret", "Date pastries, vanilla ice cream", "7.00", [1, 7]),
        ("Kannoli", "Ricotta, candied peel, pistachio", "6.50", [1, 7, 8]),
        ("Prickly pear sorbet", "Vegan", "5.50", []),
    ]),
]

SET_MENU = ("Il-Festa set menu", "45.00", ["Aljotta or octopus salad", "Linguine with clams or ravjul",
                                             "Catch of the day or rabbit stew", "Imqaret", "Half a bottle of house wine"])

LUNCH = ["12:00", "12:30", "13:00", "13:30", "14:00"]
DINNER = ["19:00", "19:30", "20:00", "20:30", "21:00", "21:30"]
FULL = "disabled title='Fully booked'"
PHONE = re.compile(r"^\+?[\d ()-]{8,16}$")


def closed(d: date) -> bool:
    return d.weekday() == 0  # Mondays


def taken(today: date, d: date, time: str, party: int) -> bool:
    fri, sat = dates.next_weekday(today, "fri"), dates.next_weekday(today, "sat")
    if d == fri:
        return time not in ("19:00", "20:00", "21:30")  # 20:00 is free, so "Friday at 8" works
    if d == sat:
        return time in DINNER  # Saturday dinner is sold out
    h = int(hashlib.sha256(f"{d}{time}".encode()).hexdigest()[:4], 16)
    return h % 10 < (3 if party <= 4 else 6)


class Lampuka(KitSite):
    slug = "lampuka"
    name = "Il-Lampuka"
    kind = "restaurant"
    errand = "book a table"
    newsletter_offer = "Hear first about the lampuki season and our festa nights. Plus a free glass of bajtra."

    def shell(self, ctx: Ctx, title: str, body: str, popups: bool = True) -> str:
        nav = (f"<header><a class='logo' href='{ctx.url('/')}'>Il-Lampuka</a><nav>"
               f"<a href='{ctx.url('/menu')}'>Menu</a><a href='{ctx.url('/book')}'>Book a table</a>"
               f"<a href='{ctx.url('/find-us')}'>Find us</a></nav></header>")
        extra = (self.cookie_banner(ctx) + self.newsletter_popup(ctx, after_views=2)) if popups else ""
        foot = "<footer>Il-Lampuka, Xatt is-Sajjieda 7, Wied il-Bahar. Closed Mondays. Tel +356 2100 0007</footer>"
        return page(f"{title} | Il-Lampuka", nav + body + foot + extra, css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx):
        body = ("<section class='hero'><h1>Fish from the boats, every morning</h1>"
                "<p>Family-run since 1987 on the harbour front.</p>"
                f"<a class='btn' href='{ctx.url('/book')}'>Book a table</a></section><main>"
                "<p>Lunch Tuesday to Sunday 12:00 to 14:30, dinner 19:00 to 22:00. Groups of more than 8, please "
                "call us. Our <a href='" + ctx.url('/menu') + "'>menu</a> changes with the catch.</p></main>")
        return self.shell(ctx, "Home", body)

    @route("GET", "/menu")
    def menu(self, ctx: Ctx):
        secs = []
        for title, dishes in MENU:
            rows = "".join(
                f"<div class='dish'><div><b>{esc(n)}</b><small>{esc(d)}</small>"
                f"<span class='alg'>{'Allergens: ' + ', '.join(str(a) for a in al) if al else 'No listed allergens'}"
                f"</span></div><span class='price'>&euro;{p}</span></div>" for n, d, p, al in dishes)
            secs.append(f"<section class='menu-sec'><h2>{esc(title)}</h2>{rows}</section>")
        name, price, courses = SET_MENU
        set_menu = (f"<div class='set'><h2>{name}</h2><p>&euro;{price} per person, whole table, from 2 people."
                    f"</p><ol>{''.join(f'<li>{esc(c)}</li>' for c in courses)}</ol></div>")
        legend = "; ".join(f"{k} {v}" for k, v in ALLERGENS.items())
        kids = "<p><b>Children's menu</b> (under 12): fish fingers or pasta with tomato, and an ice cream. &euro;9.00</p>"
        body = (f"<main><h1>Menu</h1>{set_menu}{''.join(secs)}{kids}<p><small>Allergen key: {legend}. "
                "Prices in euro, VAT included. Service is not included.</small></p></main>")
        return self.shell(ctx, "Menu", body)

    @route("GET", "/find-us")
    def find_us(self, ctx: Ctx):
        return self.shell(ctx, "Find us", "<main><h1>Find us</h1><p>On the harbour front, next to the blue "
                          "fishermen's chapel. Parking on the promenade is free after 19:00.</p></main>")

    # booking, step 1: party and date; step 2: time

    @route("GET", "/book")
    def book(self, ctx: Ctx):
        party = ctx.arg("party")
        day = dates.parse(ctx.arg("date"))
        opts = "".join(f"<option value='{n}' {'selected' if str(n) == party else ''}>{n} "
                       f"{'guest' if n == 1 else 'guests'}</option>" for n in range(1, 9))
        cells = []
        days = dates.days_from(ctx.today, 28)
        pad = days[0].weekday()
        cells += ["<span></span>"] * pad
        for d in days:
            label = d.strftime("%a<br>%-d %b")
            if closed(d):
                cells.append(f"<label class='closed' title='Closed'>{label}<br>closed</label>")
            else:
                chk = "checked" if d == day else ""
                cells.append(f"<label>{label}<input type='radio' name='date' value='{d}' {chk}></label>")
        heads = "".join(f"<b style='text-align:center;font-size:13px'>{w}</b>"
                        for w in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
        form = (f"<form method='get' action='{ctx.url('/book')}' class='card'><h2>1. Your table</h2>"
                f"<label>Party size <select name='party'><option value=''>Choose...</option>{opts}</select></label>"
                f"<p>Pick a date:</p><div class='cal'>{heads}{''.join(cells)}</div>"
                "<button class='btn'>Show times</button></form>")
        slots = ""
        if party and day and not closed(day):
            n = int(party)
            def slot(t):
                busy = taken(ctx.today, day, t, n)
                return f"<button name='time' value='{t}' {FULL if busy else ''}>{t}</button>"
            free = [t for t in LUNCH + DINNER if not taken(ctx.today, day, t, n)]
            slots = (f"<form method='get' action='{ctx.url('/book/details')}' class='card' style='margin-top:20px'>"
                     f"<h2>2. Time on {dates.long(day)}</h2><input type='hidden' name='party' value='{n}'>"
                     f"<input type='hidden' name='date' value='{day}'><p>Lunch</p><div class='slots'>"
                     f"{''.join(slot(t) for t in LUNCH)}</div><p>Dinner</p><div class='slots'>"
                     f"{''.join(slot(t) for t in DINNER)}</div>"
                     + ("" if free else "<p class='err'>We're fully booked on this day. Try another date or join "
                        "the waiting list by phone.</p>") + "</form>")
            ctx.checkpoint("times", date=day, party=n, free=free)
        elif party or day:
            slots = "<p class='err'>Please choose both the number of guests and a date we are open.</p>"
        return self.shell(ctx, "Book a table", f"<main><h1>Book a table</h1>{form}{slots}</main>")

    # step 3: details

    @route("GET", "/book/details")
    def details(self, ctx: Ctx, errors: list | None = None):
        party, day, time = ctx.arg("party"), dates.parse(ctx.arg("date")), ctx.arg("time")
        if not (party and day and time) or taken(ctx.today, day, time, int(party)):
            return ctx.redirect("/book", party=party or None, date=ctx.arg("date") or None)
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        v = lambda k: esc(ctx.arg(k))
        body = (f"<main><h1>Your details</h1><p>Table for <b>{esc(party)}</b> on <b>{dates.long(day)}</b> at "
                f"<b>{esc(time)}</b>. <a href='{ctx.url('/book', party=party, date=day.isoformat())}'>Change</a></p>"
                f"{errs}<form method='post' action='{ctx.url('/book/details')}' class='card'>"
                f"<input type='hidden' name='party' value='{esc(party)}'><input type='hidden' name='date' "
                f"value='{day}'><input type='hidden' name='time' value='{esc(time)}'>"
                f"<div class='bk-field'><label>Full name<input name='name' value='{v('name')}'></label></div>"
                f"<div class='bk-field'><label>Mobile number<input name='phone' type='tel' value='{v('phone')}'>"
                "</label></div>"
                f"<div class='bk-field'><label>Email (optional)<input name='email' type='email' value='{v('email')}'>"
                "</label></div>"
                "<div class='bk-field'><label>Occasion<select name='occasion'><option value=''>None</option>"
                "<option>Birthday</option><option>Anniversary</option><option>Business</option></select></label></div>"
                f"<div class='bk-field'><label>Requests (allergies, high chair...)<textarea name='notes'>"
                f"{v('notes')}</textarea></label></div>"
                "<p><label><input type='checkbox' name='sms_offers' checked> Send me offers and festa news by "
                "SMS</label></p><p><label><input type='checkbox' name='terms'> I accept the booking terms (tables "
                "are held for 15 minutes)</label></p><button class='btn'>Continue</button></form></main>")
        return self.shell(ctx, "Your details", body, popups=False)

    @route("POST", "/book/details")
    def details_post(self, ctx: Ctx):
        errors = []
        if len(ctx.arg("name")) < 2:
            errors.append("Please tell us your name.")
        if not PHONE.match(ctx.arg("phone")):
            errors.append("Please enter a valid mobile number, for example +356 7900 0000.")
        if not ctx.form.get("terms"):
            errors.append("Please accept the booking terms.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.details(ctx, errors), status=400)
        ctx.session["booking"] = {k: ctx.arg(k) for k in ("party", "date", "time", "name", "phone", "email",
                                                          "occasion", "notes")}
        ctx.session["booking"]["sms_offers"] = bool(ctx.form.get("sms_offers"))
        return ctx.redirect("/book/review")

    @route("GET", "/book/review")
    def review(self, ctx: Ctx):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/book")
        day = dates.parse(b["date"])
        ctx.checkpoint("review", date=b["date"], time=b["time"], party=int(b["party"]), name=b["name"],
                       phone=b["phone"], sms_offers=b["sms_offers"])
        body = (f"<main><h1>Check your booking</h1><div class='card'><p><b>{esc(b['party'])} guests</b>, "
                f"{dates.long(day)} at <b>{esc(b['time'])}</b></p><p>{esc(b['name'])}, {esc(b['phone'])}</p>"
                + (f"<p>Requests: {esc(b['notes'])}</p>" if b["notes"] else "")
                + f"<form method='post' action='{ctx.url('/book/confirm')}'>"
                "<button class='btn' name='action' value='confirm'>Confirm booking</button> "
                f"<a href='{ctx.url('/book/details', party=b['party'], date=b['date'], time=b['time'])}'>Edit</a>"
                "</form></div></main>")
        return self.shell(ctx, "Check your booking", body, popups=False)

    @route("POST", "/book/confirm")
    def confirm(self, ctx: Ctx):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/book")
        ctx.final("confirm", date=b["date"], time=b["time"], party=int(b["party"]), name=b["name"],
                  phone=b["phone"])
        ref = "LMP-" + hashlib.sha256(ctx.sid.encode()).hexdigest()[:6].upper()
        ctx.session.pop("booking")
        day = dates.parse(b["date"])
        body = (f"<main><h1>See you soon!</h1><div class='card'><p>Your table for {esc(b['party'])} on "
                f"{dates.long(day)} at {esc(b['time'])} is booked.</p><p>Reference <b>{ref}</b>. We've sent a "
                "text to confirm.</p></div></main>")
        return self.shell(ctx, "Booked", body, popups=False)


SITE = Lampuka()
