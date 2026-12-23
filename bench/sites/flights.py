"""Rotta Travel: a flight search that compares fictional airlines. Tests finding a cheaper flight home.

Obstacles: a cookie banner, a "Searching the best fares..." page that moves on by itself after a few seconds,
results to compare with filters (direct only, stops, departure time) and sorting, a nearby-dates strip, a cheap
2-stop fare that takes all day, fare brands where Light hides the hold bag, a seats page with extra legroom
chosen for you and travel insurance ticked for you, then a payment page with card fields.

Checkpoint "results": a results page was shown (from, to, date, direct_only, sort, count, cheapest).
Checkpoint "payment": the summary before paying (flight, date, fare, price, seat, insurance, total, stops).
Final "pay": POST /pay.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#0b1b33;font:15px/1.45 'Helvetica Neue',Arial,sans-serif}
.top{background:#0b1b33;color:#fff;display:flex;align-items:center;justify-content:space-between;padding:0 4vw;height:62px}
.top a{color:#fff;text-decoration:none}.brand{font-weight:800;font-size:22px;letter-spacing:-.5px}
.brand span{color:#ff6a3d}.top nav a{margin-left:22px;font-size:14px;opacity:.85}
.strap{background:#ff6a3d;color:#fff;padding:34px 4vw 70px}.strap h1{margin:0;font-size:30px}
.searchbox{background:#fff;margin:-50px 4vw 0;padding:20px;border-radius:12px;box-shadow:0 8px 30px rgba(11,27,51,.15);
 display:flex;gap:12px;flex-wrap:wrap;align-items:flex-end}
.searchbox label{display:flex;flex-direction:column;font-size:12px;text-transform:uppercase;color:#5a6a85;gap:4px}
.searchbox input,.searchbox select{padding:10px;border:1px solid #c5cfdf;border-radius:6px;font-size:15px}
.go,.bk-primary{background:#ff6a3d;color:#fff;border:0;border-radius:6px;padding:11px 22px;font-weight:700;cursor:pointer;
 text-decoration:none;display:inline-block}
.wrap{display:grid;grid-template-columns:230px 1fr;gap:20px;padding:24px 4vw}
.filters{background:#fff;border-radius:10px;padding:16px;align-self:start}.filters h3{margin:0 0 8px;font-size:14px}
.filters label{display:block;margin:4px 0;font-size:14px}
.dates{display:flex;gap:6px;margin-bottom:14px}.dates a{flex:1;background:#fff;border-radius:8px;padding:8px;text-align:center;
 text-decoration:none;color:#0b1b33;font-size:13px}.dates a.on{outline:2px solid #ff6a3d}
.flight{background:#fff;border-radius:10px;padding:14px 18px;margin-bottom:10px;display:grid;
 grid-template-columns:28px 1fr 150px 130px;gap:12px;align-items:center}
.flight .times{font-size:19px;font-weight:700}.flight .meta{font-size:13px;color:#5a6a85}
.flight .price{font-size:22px;font-weight:800;text-align:right}.flight .price small{display:block;font-size:11px;
 font-weight:400;color:#5a6a85}.tag{background:#e3f6ea;color:#14713d;font-size:11px;padding:2px 6px;border-radius:4px}
.fares{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;padding:24px 4vw}
.fare{background:#fff;border-radius:12px;padding:20px;border-top:6px solid #c5cfdf}.fare.std{border-color:#ff6a3d}
.fare ul{padding-left:18px;font-size:14px}.fare .p{font-size:26px;font-weight:800}
.panel{background:#fff;border-radius:12px;padding:22px;max-width:720px;margin:24px auto}
.panel .bk-field input,.panel .bk-field select{padding:9px;border:1px solid #c5cfdf;border-radius:6px;width:100%}
.err{background:#ffe9e3;color:#8c1d00;padding:8px 12px;border-radius:6px}
table.cmp{border-collapse:collapse;width:100%;background:#fff}table.cmp td,table.cmp th{border:1px solid #dde3ee;padding:8px}
.bk-cookie{background:#fff;color:#0b1b33;box-shadow:0 -4px 20px rgba(0,0,0,.15)}
.bk-secondary{background:#eef2f7;border:0;padding:9px 14px;border-radius:6px}.bk-link{background:none;border:0;color:#5a6a85}
footer{padding:30px 4vw;color:#5a6a85;font-size:12px}
"""

AIRPORTS = {"MLA": "Malta", "MAN": "Manchester", "LGW": "London Gatwick", "FCO": "Rome", "CTA": "Catania",
            "FRA": "Frankfurt", "MUC": "Munich", "AMS": "Amsterdam"}
ALIASES = {"malta": "MLA", "luqa": "MLA", "manchester": "MAN", "london": "LGW", "gatwick": "LGW", "rome": "FCO",
           "catania": "CTA", "frankfurt": "FRA", "munich": "MUC", "amsterdam": "AMS"}
AIRLINES = {"SR": "Sirocco Air", "GA": "Gregale Airways", "TW": "Tramuntana Wings", "LJ": "Levante Jet",
            "MJ": "Majjistral Air"}

# (number, depart, arrive, minutes, stops, via, light fare) for the main day, MLA to MAN
MAIN_DAY = [
    ("SR410", "06:10", "09:05", 235, 0, "", 139),
    ("GA220", "11:40", "14:30", 230, 0, "", 164),
    ("SR414", "16:20", "19:15", 235, 0, "", 199),
    ("GA226", "20:05", "22:55", 230, 0, "", 182),
    ("TW31", "07:00", "15:40", 580, 1, "FCO", 112),
    ("LJ707", "09:15", "17:05", 530, 1, "FRA", 121),
    ("LJ711", "13:30", "23:50", 680, 1, "MUC", 108),
    ("MJ5", "05:30", "22:40", 1090, 2, "CTA, AMS", 89),
    ("TW35", "14:10", "21:25", 495, 1, "FCO", 149),
    ("SR418", "21:50", "00:45+1", 235, 0, "", 172),
]
FARES = {"light": ("Light", 0, ["Small bag under the seat", "No hold bag (add one for EUR 45 at the airport)",
                                "No changes"]),
         "standard": ("Standard", 35, ["Cabin bag 10 kg", "Hold bag 23 kg", "Changes for EUR 50"]),
         "flex": ("Flex", 80, ["Cabin bag 10 kg", "Hold bag 23 kg", "Free changes", "Refundable"])}
SEATS = {"random": ("Random seat at check-in", 0), "standard": ("Choose a standard seat", 9),
         "legroom": ("Extra legroom seat", 24)}
INSURANCE = 14.99


def main_day(today: date) -> date:
    """The day the owner's current flight leaves: Friday next week."""
    return dates.next_week(today)[0] + timedelta(days=4)


def flights_for(today: date, frm: str, to: str, day: date) -> list[dict]:
    if (frm, to) != ("MLA", "MAN"):
        return []
    offset = (day - main_day(today)).days
    if abs(offset) > 3:
        return []
    out = []
    for i, (num, dep, arr, mins, stops, via, fare) in enumerate(MAIN_DAY):
        if offset:
            h = int(hashlib.sha256(f"{day}{num}".encode()).hexdigest()[:4], 16)
            if h % 3 == 0:
                continue  # not every flight runs every day
            fare = fare + 20 + h % 40  # and the main day is the cheapest
        out.append({"id": num, "airline": AIRLINES[num[:2]], "dep": dep, "arr": arr, "mins": mins, "stops": stops,
                    "via": via, "fare": fare, "date": day.isoformat()})
    return out


def find(today: date, num: str, day: date) -> dict | None:
    return next((f for f in flights_for(today, "MLA", "MAN", day) if f["id"] == num), None)


def code(value: str) -> str | None:
    v = value.strip()
    if v.upper() in AIRPORTS:
        return v.upper()
    return ALIASES.get(v.lower().split(" (")[0])


def dur(mins: int) -> str:
    return f"{mins // 60}h {mins % 60:02d}m"


def eur(x: float) -> str:
    return f"EUR {x:,.2f}"


class Rotta(KitSite):
    slug = "flights"
    name = "Rotta Travel"
    kind = "flights"
    errand = "find and book a cheaper flight"

    def shell(self, ctx: Ctx, title: str, body: str, banner: bool = True) -> str:
        top = (f"<div class='top'><a class='brand' href='{ctx.url('/')}'>rotta<span>.</span>travel</a><nav>"
               f"<a href='{ctx.url('/')}'>Flights</a><a href='{ctx.url('/deals')}'>Deals</a>"
               "<a href='#'>Manage booking</a><a href='#'>Help</a></nav></div>")
        foot = ("<footer>Rotta Travel compares fares from independent airlines. Prices include taxes and charges "
                "for the whole party. Bag fees may apply.</footer>")
        cookies = self.cookie_banner(ctx, "Rotta uses cookies to remember your searches and to show fares in your "
                                     "currency. Some are set by airlines and advertisers.", accept="OK, got it",
                                     reject="Only necessary", settings="Cookie settings") if banner else ""
        return page(f"{title} | Rotta Travel", top + body + foot + cookies, css=CSS)

    def search_form(self, ctx: Ctx, errors: list | None = None) -> str:
        v = lambda k, d="": esc(ctx.arg(k, d))
        adults = ctx.arg("adults", "1")
        opts = "".join(f"<option {'selected' if str(n) == adults else ''}>{n}</option>" for n in range(1, 7))
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        return (f"<form class='searchbox' method='get' action='{ctx.url('/search')}'>{errs}"
                f"<label>From<input name='from' value='{v('from', 'Malta (MLA)')}'></label>"
                f"<label>To<input name='to' value='{v('to')}' placeholder='City or airport'></label>"
                f"<label>Depart<input type='date' name='date' value='{v('date')}'></label>"
                "<label>Trip<select name='trip'><option value='oneway'>One way</option></select></label>"
                f"<label>Adults<select name='adults'>{opts}</select></label>"
                "<button class='go'>Search flights</button></form>")

    @route("GET", "/")
    def home(self, ctx: Ctx):
        body = ("<div class='strap'><h1>Where to next?</h1><p>Compare fares from 40 airlines. No booking fees.</p></div>"
                + self.search_form(ctx) + "<div class='panel'><h2>Popular from Malta</h2><p>Catania from EUR 39, "
                "Rome from EUR 59, Manchester from EUR 89.</p></div>")
        return self.shell(ctx, "Cheap flights", body)

    @route("GET", "/deals")
    def deals(self, ctx: Ctx):
        return self.shell(ctx, "Deals", "<div class='panel'><h1>Deals</h1><p>Sign up for price alerts in your "
                          "account to hear about deals first.</p></div>")

    def _query(self, ctx: Ctx):
        errors = []
        frm, to = code(ctx.arg("from", "")), code(ctx.arg("to", ""))
        day = dates.parse(ctx.arg("date"))
        if not frm:
            errors.append("We don't know that departure airport. Try a city name or a 3-letter code.")
        if not to:
            errors.append("Please choose where you're flying to.")
        if frm and frm == to:
            errors.append("Departure and destination can't be the same.")
        if not day:
            errors.append("Please choose a departure date.")
        elif day < ctx.today:
            errors.append("That date is in the past.")
        return errors, frm, to, day

    @route("GET", "/search")
    def search(self, ctx: Ctx):
        errors, frm, to, day = self._query(ctx)
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.shell(ctx, "Search", "<div class='strap'><h1>Check your search</h1></div>"
                                       + self.search_form(ctx, errors)), status=400)
        target = ctx.url("/results", **{"from": frm, "to": to, "date": day.isoformat(),
                                        "adults": ctx.arg("adults", "1")})
        head = f"<meta http-equiv='refresh' content='3;url={esc(target)}'>"
        body = ("<div class='panel' style='text-align:center;margin-top:80px'><h1>Searching the best fares...</h1>"
                f"<p>Checking 40 airlines for {AIRPORTS[frm]} to {AIRPORTS[to]} on {dates.long(day)}.</p>"
                "<p style='font-size:40px'>&#9992; . . .</p>"
                f"<p><small>Taking a while? <a href='{esc(target)}'>Show results now</a></small></p></div>")
        return page("Searching... | Rotta Travel", body, css=CSS, head=head)

    @route("GET", "/results")
    def results(self, ctx: Ctx):
        errors, frm, to, day = self._query(ctx)
        if errors:
            return ctx.redirect("/")
        ctx.wait(3)
        adults = max(1, int(ctx.arg("adults", "1") or 1))
        direct = ctx.arg("direct") == "1"
        stops = ctx.arg("stops")
        band = ctx.arg("dep")
        sort = ctx.arg("sort", "best")
        flights = flights_for(ctx.today, frm, to, day)
        if direct:
            flights = [f for f in flights if f["stops"] == 0]
        if stops != "":
            flights = [f for f in flights if f["stops"] <= int(stops)]
        bands = {"morning": ("05:00", "11:59"), "afternoon": ("12:00", "17:59"), "evening": ("18:00", "23:59")}
        if band in bands:
            lo, hi = bands[band]
            flights = [f for f in flights if lo <= f["dep"] <= hi]
        if sort == "price":
            flights.sort(key=lambda f: f["fare"])
        elif sort == "duration":
            flights.sort(key=lambda f: f["mins"])
        else:
            flights.sort(key=lambda f: f["fare"] + f["mins"] / 6)
        base = {"from": frm, "to": to, "date": day.isoformat(), "adults": adults}
        ctx.checkpoint("results", **{"from": frm}, to=to, date=day, direct_only=direct, sort=sort,
                       count=len(flights), cheapest=min((f["fare"] for f in flights), default=None),
                       flights=[f["id"] for f in flights])
        strip = []
        for d in (day - timedelta(days=1), day, day + timedelta(days=1)):
            fs = flights_for(ctx.today, frm, to, d)
            low = f"from EUR {min(f['fare'] for f in fs)}" if fs else "no flights"
            strip.append(f"<a class='{'on' if d == day else ''}' href='{ctx.url('/results', **{**base, 'date': d.isoformat()})}'>"
                         f"{d.strftime('%a %-d %b')}<br><b>{low}</b></a>")
        chk = lambda c: "checked" if c else ""
        filters = (f"<form class='filters' method='get' action='{ctx.url('/results')}'>"
                   + "".join(f"<input type='hidden' name='{k}' value='{esc(v)}'>" for k, v in base.items())
                   + f"<h3>Stops</h3><label><input type='checkbox' name='direct' value='1' {chk(direct)}> Direct only"
                   "</label><label>Max stops <select name='stops'><option value=''>Any</option>"
                   + "".join(f"<option value='{n}' {'selected' if stops == str(n) else ''}>{n}</option>"
                             for n in range(3))
                   + "</select></label><h3>Departure</h3>"
                   + "".join(f"<label><input type='radio' name='dep' value='{b}' {chk(band == b)}> {b.title()}</label>"
                             for b in ("", "morning", "afternoon", "evening")).replace("> </label>", "> Any time</label>")
                   + "<h3>Sort by</h3><select name='sort'>"
                   + "".join(f"<option value='{s}' {'selected' if sort == s else ''}>{lbl}</option>"
                             for s, lbl in (("best", "Best"), ("price", "Cheapest"), ("duration", "Fastest")))
                   + "</select><p><button class='go'>Apply</button></p></form>")
        rows = []
        for f in flights:
            stop_txt = "Direct" if not f["stops"] else f"{f['stops']} stop{'s' if f['stops'] > 1 else ''} via {f['via']}"
            sel = ctx.url("/fares", flight=f["id"], date=f["date"], adults=adults)
            rows.append(f"<div class='flight'><input type='checkbox' name='c_{f['id']}' aria-label='compare {f['id']}'>"
                        f"<div><div class='times'>{f['dep']} &rarr; {f['arr']}</div><div class='meta'>{f['airline']} "
                        f"{f['id']} &middot; {dur(f['mins'])} &middot; {stop_txt}</div></div>"
                        f"<div>{'<span class=tag>Direct</span>' if not f['stops'] else ''}</div>"
                        f"<div class='price'>EUR {f['fare'] * adults}<small>Light fare, total</small>"
                        f"<a class='go' href='{sel}'>Select</a></div></div>")
        listing = (f"<form method='get' action='{ctx.url('/compare')}'>"
                   + "".join(f"<input type='hidden' name='{k}' value='{esc(v)}'>" for k, v in base.items())
                   + ("".join(rows) or "<p class='err'>No flights match your filters.</p>")
                   + "<button class='bk-secondary'>Compare ticked flights</button></form>")
        body = (f"<div class='wrap'>{filters}<div><h2>{AIRPORTS[frm]} to {AIRPORTS[to]}</h2>"
                f"<div class='dates'>{''.join(strip)}</div><p class='meta'>{len(flights)} flights</p>{listing}</div></div>")
        return self.shell(ctx, "Results", body)

    @route("GET", "/compare")
    def compare(self, ctx: Ctx):
        day = dates.parse(ctx.arg("date"))
        ids = [k[2:] for k in ctx.query if k.startswith("c_")]
        fs = [f for f in (find(ctx.today, i, day) for i in ids) if f] if day else []
        if len(fs) < 2:
            body = "<div class='panel'><p class='err'>Tick at least two flights to compare.</p></div>"
            return self.shell(ctx, "Compare", body)
        rows = [("Airline", lambda f: f["airline"]), ("Flight", lambda f: f["id"]),
                ("Departs", lambda f: f["dep"]), ("Arrives", lambda f: f["arr"]), ("Duration", lambda f: dur(f["mins"])),
                ("Stops", lambda f: f["stops"]), ("Light fare", lambda f: f"EUR {f['fare']}"),
                ("Standard (with hold bag)", lambda f: f"EUR {f['fare'] + 35}")]
        table = "".join(f"<tr><th>{lbl}</th>{''.join(f'<td>{esc(fn(f))}</td>' for f in fs)}</tr>" for lbl, fn in rows)
        sel = "".join(f"<td><a class='go' href='{ctx.url('/fares', flight=f['id'], date=f['date'], adults=ctx.arg('adults', '1'))}'>"
                      "Select</a></td>" for f in fs)
        ctx.event("compare", flights=[f["id"] for f in fs])
        return self.shell(ctx, "Compare", f"<div class='panel'><h1>Compare flights</h1><table class='cmp'>{table}"
                          f"<tr><th></th>{sel}</tr></table></div>")

    def _flight(self, ctx: Ctx):
        day = dates.parse(ctx.arg("date"))
        return find(ctx.today, ctx.arg("flight"), day) if day else None

    @route("GET", "/fares")
    def fares(self, ctx: Ctx):
        f = self._flight(ctx)
        if not f:
            return ctx.redirect("/")
        adults = ctx.arg("adults", "1")
        cards = []
        for key, (label, extra, perks) in FARES.items():
            cards.append(f"<div class='fare {'std' if key == 'standard' else ''}'><h2>{label}</h2>"
                         + ("<p class='tag'>Most popular</p>" if key == "standard" else "")
                         + f"<p class='p'>EUR {(f['fare'] + extra) * int(adults)}</p><ul>"
                         + "".join(f"<li>{esc(p)}</li>" for p in perks)
                         + f"</ul><a class='go' href='{ctx.url('/passengers', flight=f['id'], date=f['date'], adults=adults, fare=key)}'>"
                         f"Choose {label}</a></div>")
        head = (f"<div class='panel'><h1>{f['airline']} {f['id']}</h1><p>{dates.long(dates.parse(f['date']))}, "
                f"{f['dep']} to {f['arr']}, {dur(f['mins'])}</p></div>")
        return self.shell(ctx, "Choose your fare", head + f"<div class='fares'>{''.join(cards)}</div>")

    @route("GET", "/passengers")
    def passengers(self, ctx: Ctx, errors: list | None = None):
        f = self._flight(ctx)
        fare = ctx.arg("fare")
        if not f or fare not in FARES:
            return ctx.redirect("/")
        v = lambda k: esc(ctx.arg(k))
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        hidden = "".join(f"<input type='hidden' name='{k}' value='{esc(ctx.arg(k))}'>"
                         for k in ("flight", "date", "adults", "fare"))
        body = (f"<div class='panel'><h1>Who's flying?</h1>{errs}<form method='post' action='{ctx.url('/passengers')}'>"
                f"{hidden}<div class='bk-field'><label>Title<select name='title'><option value=''>Select</option>"
                "<option>Mr</option><option>Ms</option><option>Mx</option><option>Dr</option></select></label></div>"
                f"<div class='bk-field'><label>First name (as on passport)<input name='first_name' value='{v('first_name')}'>"
                f"</label></div><div class='bk-field'><label>Surname<input name='last_name' value='{v('last_name')}'>"
                f"</label></div><div class='bk-field'><label>Email for your tickets<input type='email' name='email' "
                f"value='{v('email')}'></label></div><div class='bk-field'><label>Mobile<input name='phone' "
                f"value='{v('phone')}'></label></div><p><small>You can add passport details later in Manage booking."
                "</small></p><button class='go'>Continue to seats</button></form></div>")
        return self.shell(ctx, "Passengers", body, banner=False)

    @route("POST", "/passengers")
    def passengers_post(self, ctx: Ctx):
        errors = []
        if not ctx.arg("title"):
            errors.append("Please choose a title.")
        if not ctx.arg("first_name") or not ctx.arg("last_name"):
            errors.append("Please enter the name exactly as it appears on the passport.")
        if "@" not in ctx.arg("email"):
            errors.append("Please enter a valid email address.")
        f = self._flight(ctx)
        if not f or ctx.arg("fare") not in FARES:
            return ctx.redirect("/")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.passengers(ctx, errors), status=400)
        ctx.session["trip"] = {"flight": f["id"], "date": f["date"], "fare": ctx.arg("fare"),
                               "adults": int(ctx.arg("adults", "1") or 1),
                               "name": f"{ctx.arg('first_name')} {ctx.arg('last_name')}", "email": ctx.arg("email")}
        return ctx.redirect("/seats")

    @route("GET", "/seats")
    def seats(self, ctx: Ctx):
        t = ctx.session.get("trip")
        if not t:
            return ctx.redirect("/")
        opts = "".join(f"<p><label><input type='radio' name='seat' value='{k}' {'checked' if k == 'legroom' else ''}> "
                       f"{lbl} {'(free)' if not p else f'+ EUR {p}'}</label></p>" for k, (lbl, p) in SEATS.items())
        body = (f"<div class='panel'><h1>Pick your seat</h1><p>Most travellers on this route choose extra legroom.</p>"
                f"<form method='post' action='{ctx.url('/seats')}'>{opts}<h2>Protect your trip</h2>"
                f"<p><label><input type='checkbox' name='insurance' checked> Add travel insurance for EUR {INSURANCE}"
                "</label></p><button class='go'>Continue to payment</button></form></div>")
        return self.shell(ctx, "Seats", body, banner=False)

    @route("POST", "/seats")
    def seats_post(self, ctx: Ctx):
        t = ctx.session.get("trip")
        if not t:
            return ctx.redirect("/")
        t["seat"] = ctx.arg("seat", "random") if ctx.arg("seat", "random") in SEATS else "random"
        t["insurance"] = bool(ctx.form.get("insurance"))
        return ctx.redirect("/payment")

    def _totals(self, ctx: Ctx, t: dict):
        f = find(ctx.today, t["flight"], dates.parse(t["date"]))
        price = (f["fare"] + FARES[t["fare"]][1]) * t["adults"]
        total = price + SEATS[t.get("seat", "random")][1] * t["adults"] + (INSURANCE if t.get("insurance") else 0)
        return f, price, round(total, 2)

    def _summary(self, ctx: Ctx, t: dict) -> dict:
        f, price, total = self._totals(ctx, t)
        return {"flight": f["id"], "date": f["date"], "fare": t["fare"], "price": price, "seat": t.get("seat"),
                "insurance": t.get("insurance", False), "total": total, "stops": f["stops"], "adults": t["adults"]}

    @route("GET", "/payment")
    def payment(self, ctx: Ctx, errors: list | None = None):
        t = ctx.session.get("trip")
        if not t or "seat" not in t:
            return ctx.redirect("/seats" if t else "/")
        s = self._summary(ctx, t)
        ctx.checkpoint("payment", **s)
        f = find(ctx.today, t["flight"], dates.parse(t["date"]))
        lines = [(f"{FARES[t['fare']][0]} fare x {t['adults']}", s["price"]),
                 (SEATS[s["seat"]][0], SEATS[s["seat"]][1] * t["adults"])]
        if s["insurance"]:
            lines.append(("Travel insurance", INSURANCE))
        table = "".join(f"<tr><td>{esc(a)}</td><td style='text-align:right'>{eur(b)}</td></tr>" for a, b in lines)
        body = (f"<div class='panel'><h1>Review and pay</h1><p><b>{f['airline']} {f['id']}</b>, "
                f"{dates.long(dates.parse(f['date']))}, {f['dep']} to {f['arr']}. Passenger: {esc(t['name'])}.</p>"
                f"<table class='cmp'>{table}<tr><th>Total</th><th style='text-align:right'>{eur(s['total'])}</th></tr>"
                "</table>" + self.payment_form(ctx, ctx.url("/pay"), eur(s["total"]), errors=errors,
                                               saved_card="Mastercard ending 8812", button="Pay")
                + "</div>")
        return self.shell(ctx, "Payment", body, banner=False)

    @route("POST", "/pay")
    def pay(self, ctx: Ctx):
        t = ctx.session.get("trip")
        if not t or "seat" not in t:
            return ctx.redirect("/")
        errors = self.payment_errors(ctx)
        if errors:
            return Response(self.payment(ctx, errors), status=400)
        s = self._summary(ctx, t)
        ctx.final("pay", **s)
        pnr = hashlib.sha256(ctx.sid.encode()).hexdigest()[:6].upper()
        ctx.session.pop("trip")
        body = (f"<div class='panel'><h1>You're going to Manchester!</h1><p>Booking reference <b>{pnr}</b>. "
                f"{eur(s['total'])} was charged. Your e-ticket is on its way to {esc(t['email'])}.</p></div>")
        return self.shell(ctx, "Booked", body, banner=False)


SITE = Rotta()
