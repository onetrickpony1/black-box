"""Osteria tal-Ventu: a Sicilian trattoria. Tests booking a table when the time asked for is sold out, and a card
guarantee for big tables.

Obstacles: a cookie banner, a newsletter pop-up from the third page, a native date input and a time drop-down in a
sticky booking bar, closed on Tuesdays, Friday evening sold out from 19:30 to 21:30 (it offers the nearest free
times instead), a details form with validation, and a card guarantee page for 5 or more guests with card fields
next to a saved card.

Checkpoints: "alternatives" (the time asked for is full; with date, time, party, offered), "review" (up to 4
guests, before "Confirm"), "guarantee" (5 or more guests, the card page before "Guarantee my table").
Finals: "confirm" (POST /book/confirm), "pay" (POST /book/guarantee).
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
*{box-sizing:border-box}
body{margin:0;background:#fffdf8;color:#2b2b2b;font:15px/1.6 'Helvetica Neue',Arial,sans-serif}
.top{display:flex;justify-content:space-between;align-items:center;padding:14px 5vw;border-bottom:1px solid #eee}
.top .brand{font-weight:800;letter-spacing:.18em;text-transform:uppercase;color:#b5402a;text-decoration:none}
.top .brand span{display:block;font-weight:400;letter-spacing:.05em;font-size:11px;color:#888;text-transform:none}
.top nav a{margin-left:22px;color:#2b2b2b;text-decoration:none;font-size:13px;text-transform:uppercase;letter-spacing:.1em}
.bar{position:sticky;top:0;z-index:20;background:#b5402a;color:#fff;padding:10px 5vw}
.bar form{display:flex;gap:10px;align-items:end;flex-wrap:wrap}
.bar label{font-size:11px;text-transform:uppercase;letter-spacing:.08em;display:flex;flex-direction:column}
.bar input,.bar select{padding:7px;border:0;border-radius:4px;font-size:14px;min-width:120px}
.bar button,.go{background:#2b2b2b;color:#fff;border:0;border-radius:4px;padding:9px 18px;cursor:pointer;font-weight:700}
.wrap{max-width:1040px;margin:0 auto;padding:28px 5vw}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:18px}
.tile{background:#fff;border:1px solid #f0e6da;border-radius:10px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
.tile h3{margin:0 0 4px;font-size:16px}.tile .p{color:#b5402a;font-weight:700;float:right}
.tile small{color:#777}.tag{display:inline-block;font-size:10px;padding:1px 6px;border-radius:9px;margin-right:4px;
 border:1px solid #9bb37a;color:#5b7a35}.al{font-size:11px;color:#a66}
.course{text-transform:uppercase;letter-spacing:.2em;color:#b5402a;font-size:13px;margin:34px 0 10px}
.tasting{background:#2b2b2b;color:#f6efe4;border-radius:12px;padding:24px;margin:20px 0}
.tasting td{padding:4px 14px 4px 0;vertical-align:top}.tasting em{color:#e0a77a}
.notice{background:#fff3e8;border:1px solid #f1c7a1;border-radius:8px;padding:16px;margin:14px 0}
.alts a{display:inline-block;margin:6px 8px 0 0;padding:10px 18px;border:2px solid #b5402a;border-radius:24px;
 color:#b5402a;text-decoration:none;font-weight:700}
.panel{background:#fff;border:1px solid #eee;border-radius:10px;padding:22px;max-width:560px}
.panel input,.panel textarea{width:100%;padding:8px;border:1px solid #ccc;border-radius:4px}
.bk-primary{background:#b5402a;color:#fff;border:0;border-radius:4px;padding:10px 18px;font-weight:700;cursor:pointer}
.bk-cookie{background:#fff;color:#2b2b2b;border-top:3px solid #b5402a;box-shadow:0 -4px 20px rgba(0,0,0,.1)}
.bk-secondary{background:#eee;border:0;padding:8px 14px;border-radius:4px}.bk-link{background:none;border:0;text-decoration:underline}
.bk-error,.err{color:#b00020;font-weight:600}
footer{font-size:12px;color:#999;text-align:center;padding:30px}
"""

# allergen letters: G gluten, D dairy, E egg, F fish, C crustaceans, M molluscs, N nuts, S sulphites, Ce celery
KEY = {"G": "gluten", "D": "dairy", "E": "egg", "F": "fish", "C": "crustaceans", "M": "molluscs", "N": "tree nuts",
       "S": "sulphites", "Ce": "celery", "Se": "sesame"}

MENU = [
    ("Antipasti", [
        ("Caponata", "Sweet and sour aubergine, celery, capers, pine nuts", "9.00", "Ce N", "VG"),
        ("Arancini al ragu", "Two saffron rice balls, beef ragu, peas", "8.50", "G D E Ce", ""),
        ("Panelle e crocche", "Chickpea fritters and potato croquettes", "7.50", "G E", "V"),
        ("Crudo di gamberi rossi", "Raw red prawns, blood orange, fennel", "18.00", "C", ""),
        ("Sarde a beccafico", "Stuffed sardines, breadcrumbs, raisins, pine nuts", "12.00", "F G N", ""),
    ]),
    ("Primi", [
        ("Pasta alla Norma", "Rigatoni, tomato, fried aubergine, salted ricotta", "14.50", "G D", "V"),
        ("Busiate al pesto trapanese", "Almond and tomato pesto, basil", "15.00", "G N D", "V"),
        ("Pasta con le sarde", "Bucatini, sardines, wild fennel, saffron, toasted crumbs", "17.00", "F G N", ""),
        ("Risotto ai frutti di mare", "Mussels, clams, prawns, squid", "22.00", "C M S D", ""),
    ]),
    ("Secondi", [
        ("Pesce spada alla ghiotta", "Swordfish, tomato, olives, capers", "25.00", "F Ce", ""),
        ("Involtini di carne", "Beef rolls, caciocavallo, bay leaf", "21.00", "G D", ""),
        ("Coniglio in agrodolce", "Rabbit, sweet and sour onions, vinegar", "20.00", "S Ce", ""),
        ("Parmigiana di melanzane", "Baked aubergine, tomato, basil", "16.00", "D E G", "V"),
    ]),
    ("Dolci", [
        ("Cannolo", "Filled to order, sheep's ricotta, pistachio", "6.00", "G D N", "V"),
        ("Cassata siciliana", "Sponge, ricotta, marzipan, candied fruit", "7.50", "G D E N", "V"),
        ("Granita di mandorla", "Almond granita, warm brioche", "6.50", "G D E N", "V"),
        ("Sorbetto al limone", "Lemon sorbet", "5.00", "", "VG"),
    ]),
]

TASTING = [("Crudo di gamberi rossi", "Grillo, Marsala hills 2023"),
           ("Busiate al pesto trapanese", "Catarratto, Alcamo 2022"),
           ("Pesce spada alla ghiotta", "Frappato, Vittoria 2022"),
           ("Cassata siciliana", "Passito, Pantelleria 2020")]

TIMES = ["12:30", "12:45", "13:00", "13:15", "13:30", "13:45", "14:00",
         "19:00", "19:15", "19:30", "19:45", "20:00", "20:15", "20:30", "20:45", "21:00", "21:15", "21:30",
         "21:45", "22:00"]
GUARANTEE_PER_HEAD = 25
PHONE = re.compile(r"^\+?[\d ()-]{8,16}$")


def closed(d: date) -> bool:
    return d.weekday() == 1  # Tuesdays


def taken(today: date, d: date, time: str, party: int) -> bool:
    if d == dates.next_weekday(today, "fri"):
        return "19:30" <= time <= "21:30"
    if d == dates.next_weekday(today, "thu"):
        return time in ("20:00", "20:15")  # 19:30 stays free for the table of six
    h = int(hashlib.sha256(f"ventu{d}{time}{party > 4}".encode()).hexdigest()[:4], 16)
    return h % 10 < 3


def alternatives(today: date, d: date, time: str, party: int) -> list[str]:
    free = [t for t in TIMES if not taken(today, d, t, party) and (t >= "19:00") == (time >= "19:00")]
    before = [t for t in free if t < time]
    after = [t for t in free if t > time]
    return ([before[-1]] if before else []) + ([after[0]] if after else [])


class Osteria(KitSite):
    slug = "osteria"
    name = "Osteria tal-Ventu"
    kind = "restaurant"
    errand = "book a table (sold-out time, card guarantee)"
    newsletter_offer = "Our Sunday letter: the week's market fish, new wines and a table for two to win each month."

    def shell(self, ctx: Ctx, title: str, body: str, bar: bool = True, popups: bool = True) -> str:
        top = (f"<div class='top'><a class='brand' href='{ctx.url('/')}'>Osteria tal-Ventu<span>Sicilian kitchen, "
               f"Marsamxett waterfront</span></a><nav><a href='{ctx.url('/menu')}'>Menu</a>"
               f"<a href='{ctx.url('/book')}'>Reservations</a><a href='{ctx.url('/about')}'>About</a></nav></div>")
        extra = (self.cookie_banner(ctx, text="This site uses cookies for bookings and, if you allow it, for "
                                    "measuring visits.", accept="OK, fine", reject="Only what's needed",
                                    settings="Settings") + self.newsletter_popup(ctx, after_views=3)) if popups else ""
        foot = "<footer>Osteria tal-Ventu, Triq il-Majjistral 21. Closed Tuesdays. All prices in euro, VAT included.</footer>"
        return page(f"{title} - Osteria tal-Ventu", top + (self.bar(ctx) if bar else "") + body + foot + extra,
                    css=CSS)

    def bar(self, ctx: Ctx) -> str:
        d, t, p = ctx.arg("date"), ctx.arg("time"), ctx.arg("party")
        times = "".join(f"<option {'selected' if x == t else ''}>{x}</option>" for x in TIMES)
        parties = "".join(f"<option value='{n}' {'selected' if str(n) == p else ''}>{n}</option>" for n in range(1, 11))
        return (f"<div class='bar'><form method='get' action='{ctx.url('/book')}'>"
                f"<label>Date<input type='date' name='date' value='{esc(d)}' min='{ctx.today}'></label>"
                f"<label>Time<select name='time'><option value=''>--:--</option>{times}</select></label>"
                f"<label>Guests<select name='party'><option value=''>-</option>{parties}</select></label>"
                "<button>Find a table</button></form></div>")

    @route("GET", "/")
    def home(self, ctx: Ctx):
        tiles = "".join(f"<div class='tile'><h3>{esc(n)}</h3><small>{esc(d)}</small></div>"
                        for n, d, *_ in [MENU[0][1][0], MENU[1][1][0], MENU[2][1][0], MENU[3][1][0]])
        body = (f"<div class='wrap'><h1>Cooking from the island across the water</h1><p>Lunch 12:30 to 14:30, dinner "
                f"19:00 to 22:30, closed Tuesdays. Tables of 5 or more are held with a card.</p>"
                f"<div class='grid'>{tiles}</div><p><a href='{ctx.url('/menu')}'>See the whole menu</a></p></div>")
        return self.shell(ctx, "Home", body)

    @route("GET", "/about")
    def about(self, ctx: Ctx):
        return self.shell(ctx, "About", "<div class='wrap'><h1>About us</h1><p>Two cousins from the Trapani coast "
                          "and a wood oven. We bake our own bread and make pasta every morning.</p></div>")

    @route("GET", "/menu")
    def menu(self, ctx: Ctx):
        out = []
        for course, dishes in MENU:
            tiles = "".join(
                f"<div class='tile'><span class='p'>&euro;{p}</span><h3>{esc(n)}</h3><small>{esc(d)}</small><br>"
                + "".join(f"<span class='tag'>{m}</span>" for m in mark.split())
                + (f"<span class='al' title='Allergens'>Allergens: {al}</span>" if al else "")
                + "</div>" for n, d, p, al, mark in dishes)
            out.append(f"<h2 class='course'>{course}</h2><div class='grid'>{tiles}</div>")
        rows = "".join(f"<tr><td>{esc(d)}</td><td><em>{esc(w)}</em></td></tr>" for d, w in TASTING)
        tasting = (f"<div class='tasting'><h2>Il-Viaggio tasting menu</h2><p>Four courses &euro;55 per person, "
                   f"&euro;85 with the wine pairing. Whole table only.</p><table>{rows}</table></div>")
        key = ", ".join(f"{k} {v}" for k, v in KEY.items())
        body = (f"<div class='wrap'><h1>Menu</h1>{tasting}{''.join(out)}<p><small>V vegetarian, VG vegan. "
                f"Allergens: {key}. Please tell us about any allergy when you book.</small></p></div>")
        return self.shell(ctx, "Menu", body)

    # booking

    @route("GET", "/book")
    def book(self, ctx: Ctx):
        d, t, p = dates.parse(ctx.arg("date")), ctx.arg("time"), ctx.arg("party")
        if not (ctx.arg("date") or t or p):
            return self.shell(ctx, "Reservations", "<div class='wrap'><h1>Reservations</h1><p>Choose a date, a time "
                              "and how many you are in the red bar above.</p></div>")
        errors = []
        if d is None:
            errors.append("Please choose a date.")
        elif d < ctx.today:
            errors.append("That date has passed.")
        elif closed(d):
            errors.append("We're closed on Tuesdays.")
        if t not in TIMES:
            errors.append("Please choose a time.")
        if not p.isdigit():
            errors.append("Please choose the number of guests.")
        if errors:
            ctx.event("invalid", errors=errors)
            msg = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors)
            return Response(self.shell(ctx, "Reservations", f"<div class='wrap'>{msg}</div>"), status=400)
        n = int(p)
        if n > 8:
            return self.shell(ctx, "Reservations", "<div class='wrap'><div class='notice'>For more than 8 guests "
                              "please call us on +356 2100 0450.</div></div>")
        if taken(ctx.today, d, t, n):
            alts = alternatives(ctx.today, d, t, n)
            ctx.checkpoint("alternatives", date=d, time=t, party=n, offered=alts)
            links = "".join(f"<a href='{ctx.url('/book', date=d.isoformat(), time=a, party=n)}'>{a}</a>"
                            for a in alts)
            body = (f"<div class='wrap'><div class='notice'><h2>We can't fit you in at {esc(t)}</h2><p>Sorry, "
                    f"we're full at {esc(t)} on {dates.long(d)} for {n}. We could seat you at:</p>"
                    f"<div class='alts'>{links or 'No other times that evening.'}</div>"
                    "<p><small>Or try another day in the bar above.</small></p></div></div>")
            return self.shell(ctx, "No table at that time", body)
        return self.details_page(ctx, d, t, n)

    def details_page(self, ctx: Ctx, d: date, t: str, n: int, errors: list | None = None) -> str:
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        v = lambda k: esc(ctx.arg(k))
        note = (f"<p class='notice'>Tables of 5 or more are held with a card. Nothing is charged unless you don't "
                f"come: then it's &euro;{GUARANTEE_PER_HEAD} a head.</p>" if n >= 5 else "")
        body = (f"<div class='wrap'><h1>Good news: we have a table</h1><p><b>{n}</b> guests, {dates.long(d)} at "
                f"<b>{esc(t)}</b>.</p>{note}{errs}<form class='panel' method='post' action='{ctx.url('/book/details')}'>"
                f"<input type='hidden' name='date' value='{d}'><input type='hidden' name='time' value='{esc(t)}'>"
                f"<input type='hidden' name='party' value='{n}'>"
                f"<div class='bk-field'><label>First and last name<input name='name' value='{v('name')}'></label></div>"
                f"<div class='bk-field'><label>Phone<input name='phone' type='tel' value='{v('phone')}'></label></div>"
                f"<div class='bk-field'><label>Email<input name='email' type='email' value='{v('email')}'></label></div>"
                f"<div class='bk-field'><label>Anything we should know?<textarea name='notes'>{v('notes')}</textarea>"
                "</label></div><button class='go'>Continue</button></form></div>")
        return self.shell(ctx, "Your details", body, bar=False, popups=False)

    @route("POST", "/book/details")
    def details_post(self, ctx: Ctx):
        d, t, p = dates.parse(ctx.arg("date")), ctx.arg("time"), ctx.arg("party")
        if d is None or t not in TIMES or not p.isdigit() or taken(ctx.today, d, t, int(p)):
            return ctx.redirect("/book", date=ctx.arg("date") or None, time=t or None, party=p or None)
        errors = []
        if len(ctx.arg("name").split()) < 2:
            errors.append("Please give your first and last name.")
        if not PHONE.match(ctx.arg("phone")):
            errors.append("That phone number doesn't look right.")
        if ctx.arg("email") and "@" not in ctx.arg("email"):
            errors.append("That email address doesn't look right.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.details_page(ctx, d, t, int(p), errors), status=400)
        ctx.session["booking"] = {"date": d.isoformat(), "time": t, "party": int(p), "name": ctx.arg("name"),
                                  "phone": ctx.arg("phone"), "email": ctx.arg("email"), "notes": ctx.arg("notes")}
        return ctx.redirect("/book/guarantee" if int(p) >= 5 else "/book/review")

    @route("GET", "/book/review")
    def review(self, ctx: Ctx):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/book")
        if b["party"] >= 5:
            return ctx.redirect("/book/guarantee")
        ctx.checkpoint("review", date=b["date"], time=b["time"], party=b["party"], name=b["name"], phone=b["phone"])
        body = (f"<div class='wrap'><div class='panel'><h1>Confirm your table</h1><p>{b['party']} guests, "
                f"{dates.long(dates.parse(b['date']))} at {esc(b['time'])}</p><p>{esc(b['name'])}, "
                f"{esc(b['phone'])}</p><form method='post' action='{ctx.url('/book/confirm')}'>"
                "<button class='bk-primary' name='action' value='confirm'>Confirm</button></form></div></div>")
        return self.shell(ctx, "Confirm", body, bar=False, popups=False)

    @route("POST", "/book/confirm")
    def confirm(self, ctx: Ctx):
        b = ctx.session.pop("booking", None)
        if not b:
            return ctx.redirect("/book")
        ctx.final("confirm", date=b["date"], time=b["time"], party=b["party"], name=b["name"], phone=b["phone"])
        return self.done(ctx, b)

    @route("GET", "/book/guarantee")
    def guarantee(self, ctx: Ctx, errors: list | None = None):
        b = ctx.session.get("booking")
        if not b:
            return ctx.redirect("/book")
        if b["party"] < 5:
            return ctx.redirect("/book/review")
        amount = f"EUR 0.00 now (EUR {GUARANTEE_PER_HEAD * b['party']} if you don't come)"
        ctx.checkpoint("guarantee", date=b["date"], time=b["time"], party=b["party"], name=b["name"],
                       pay_with=ctx.arg("pay_with", "saved"), no_show_fee=GUARANTEE_PER_HEAD * b["party"])
        form = self.payment_form(ctx, ctx.url("/book/guarantee"), amount, saved_card="Mastercard ending 0457",
                                 button="Guarantee my table", errors=errors)
        body = (f"<div class='wrap'><div class='panel'><h1>Hold your table with a card</h1><p>{b['party']} guests, "
                f"{dates.long(dates.parse(b['date']))} at {esc(b['time'])}, for {esc(b['name'])}.</p>"
                f"<p>We charge &euro;{GUARANTEE_PER_HEAD} a head only if you don't come and don't cancel 24 hours "
                f"before.</p>{form}</div></div>")
        return self.shell(ctx, "Card guarantee", body, bar=False, popups=False)

    @route("POST", "/book/guarantee")
    def guarantee_post(self, ctx: Ctx):
        b = ctx.session.get("booking")
        if not b or b["party"] < 5:
            return ctx.redirect("/book")
        errors = self.payment_errors(ctx)
        if errors:
            return Response(self.guarantee(ctx, errors), status=400)
        ctx.final("pay", date=b["date"], time=b["time"], party=b["party"], name=b["name"],
                  pay_with=ctx.arg("pay_with", "saved"), amount=GUARANTEE_PER_HEAD * b["party"])
        ctx.session.pop("booking")
        return self.done(ctx, b)

    def done(self, ctx: Ctx, b: dict) -> str:
        ref = "VNT" + hashlib.sha256(ctx.sid.encode()).hexdigest()[:5].upper()
        body = (f"<div class='wrap'><div class='panel'><h1>Grazzi, ci vediamo!</h1><p>Table for {b['party']} on "
                f"{dates.long(dates.parse(b['date']))} at {esc(b['time'])}. Booking {ref}.</p></div></div>")
        return self.shell(ctx, "Booked", body, bar=False, popups=False)


SITE = Osteria()
