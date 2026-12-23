"""Stanzi: hotel search and booking, Rome only. Tests booking a hotel for a couple of nights.

Obstacles: a cookie banner, a "Secret Deals" pop-up from the second page, a search form that rejects bad dates,
filters (price per night, rating, free cancellation) and sorting, a layout that changes on every visit (the price
box swaps sides and "Reserve" becomes "See availability" and "Select this rate"), rooms too small for the party,
"Only 1 room left!" urgency, cheaper non-refundable rates next to free-cancellation ones, "Pay now and save 5%"
chosen for you, and a payment page with card fields when paying now.

Checkpoint "review": the summary before booking (hotel, room, check_in, check_out, nights, guests, refundable,
pay, per_night, total).
Final "book": POST /book (pay at the hotel). Final "pay": POST /pay (pay now).
"""

from __future__ import annotations

import hashlib

from .. import dates
from ..core import Ctx, Response, esc, page, route
from ..kit import KIT_CSS, KitSite

CSS = KIT_CSS + """
body{margin:0;background:#fff;color:#262626;font:15px/1.5 Verdana,'DejaVu Sans',sans-serif}
.bar{background:#5b2a86;color:#fff;padding:12px 5vw;display:flex;gap:28px;align-items:center}
.bar a{color:#fff;text-decoration:none}.logo{font:italic 700 26px Georgia,serif;letter-spacing:1px}
.bar .sp{flex:1}.bar small{opacity:.8}
.search{background:#f4b400;padding:14px 5vw;display:flex;gap:8px;flex-wrap:wrap}
.search input,.search select{padding:10px;border:0;border-radius:3px;font-size:15px}
.cta,.bk-primary{background:#1a73e8;color:#fff;border:0;border-radius:3px;padding:10px 18px;font-weight:bold;cursor:pointer;
 text-decoration:none;display:inline-block}
.page{max-width:1080px;margin:20px auto;padding:0 16px}
.res{display:flex;gap:20px}.side{width:220px;border:1px solid #ddd;padding:12px;align-self:start}
.side label{display:block;margin:6px 0}
.list.a .h{display:flex;border:1px solid #ddd;border-radius:6px;margin-bottom:14px;overflow:hidden}
.list.a .pic,.list.b .pic{width:180px;min-height:140px;background:repeating-linear-gradient(45deg,#d9c8ec,#d9c8ec 10px,#e9def5 10px,#e9def5 20px)}
.list.a .info{flex:1;padding:12px}.list.a .pricebox{width:190px;padding:12px;text-align:right;border-left:1px dashed #ddd}
.list.b{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.list.b .h{border:2px solid #5b2a86;border-radius:14px;display:flex;flex-direction:column}
.list.b .pic{width:auto;min-height:90px}.list.b .pricebox{order:-1;background:#5b2a86;color:#fff;padding:10px;text-align:left}
.list.b .info{padding:12px}
.score{background:#5b2a86;color:#fff;padding:2px 7px;border-radius:5px 5px 5px 0;font-weight:bold}
.big{font-size:22px;font-weight:bold}.muted{color:#777;font-size:13px}.urgent{color:#c5221f;font-weight:bold}
.green{color:#137333}
table.rooms{width:100%;border-collapse:collapse}table.rooms td,table.rooms th{border:1px solid #c9b6dd;padding:10px;vertical-align:top}
.cards{display:flex;flex-wrap:wrap;gap:14px}.cards .room{flex:1 1 300px;border:1px solid #ccc;border-radius:10px;padding:14px}
.err{background:#fce8e6;color:#a50e0e;padding:8px 12px;border-radius:4px}
.box{border:1px solid #ddd;border-radius:6px;padding:18px;max-width:640px}
.box .bk-field input,.box .bk-field select,.box .bk-field textarea{width:100%;padding:8px}
.bk-cookie{background:#5b2a86;color:#fff}.bk-cookie button{border-radius:3px;border:0}
"""

HOTELS = [
    {"id": "tegole", "name": "Albergo delle Tegole", "area": "Trastevere", "stars": 3, "score": 8.9, "reviews": 1240,
     "blurb": "Terracotta rooftops, a breakfast terrace and the river two streets away.",
     "rooms": [("double", "Double room", 2, 118, 132, 1), ("twin", "Twin room", 2, 112, 126, 4)]},
    {"id": "lucerna", "name": "Casa Lucerna Monti", "area": "Monti", "stars": 3, "score": 8.4, "reviews": 655,
     "blurb": "A quiet guesthouse on a cobbled lane, ten minutes on foot to the Colosseum.",
     "rooms": [("single", "Single room", 1, 70, 80, 3), ("double", "Classic double", 2, 95, 109, 2)]},
    {"id": "arco", "name": "Hotel Arco Pallido", "area": "Termini", "stars": 2, "score": 7.1, "reviews": 2310,
     "blurb": "Handy for the station. Rooms facing the street can be noisy.",
     "rooms": [("double", "Economy double", 2, 79, 92, 6)]},
    {"id": "gelsomino", "name": "Residenza Gelsomino", "area": "Prati", "stars": 4, "score": 9.2, "reviews": 418,
     "blurb": "Jasmine courtyard and big rooms near the river, with a lift.",
     "rooms": [("double", "Superior double", 2, 139, 155, 2), ("suite", "Junior suite", 3, 165, 189, 1)]},
    {"id": "vetrina", "name": "Palazzo Vetrina", "area": "Centro Storico", "stars": 5, "score": 9.5, "reviews": 207,
     "blurb": "Frescoed ceilings, a rooftop bar and a doorman in a hat.",
     "rooms": [("deluxe", "Deluxe double", 2, 310, 345, 1)]},
    {"id": "nuvola", "name": "Ostello Nuvola", "area": "Termini", "stars": 1, "score": 7.8, "reviews": 3120,
     "blurb": "Friendly hostel with a kitchen. Non-refundable rates only.",
     "rooms": [("dorm", "Bed in a 6-bed dorm", 1, 35, None, 9), ("private", "Private double", 2, 68, None, 2)]},
]
BY_ID = {h["id"]: h for h in HOTELS}


def room_of(hotel: dict, room_id: str):
    return next((r for r in hotel["rooms"] if r[0] == room_id), None)


def from_price(hotel: dict, guests: int) -> int | None:
    prices = [r[3] for r in hotel["rooms"] if r[2] >= guests]
    return min(prices) if prices else None


class Stanzi(KitSite):
    slug = "hotel"
    name = "Stanzi"
    kind = "hotel"
    errand = "book a hotel"
    newsletter_offer = "Unlock Secret Deals: members save up to 25% on Rome hotels tonight."

    def shell(self, ctx: Ctx, title: str, body: str, popups: bool = True) -> str:
        bar = (f"<div class='bar'><a class='logo' href='{ctx.url('/')}'>stanzi</a><small>Rooms in Rome</small>"
               "<span class='sp'></span><a href='#'>EUR</a><a href='#'>List your property</a>"
               f"<a href='{ctx.url('/signin')}'>Sign in</a></div>")
        extra = ""
        if popups:
            extra = (self.cookie_banner(ctx, "Stanzi and its partners store cookies to save your searches, measure "
                                        "ads and show you prices you'll love.", accept="Accept",
                                        reject="Decline", settings="Choose cookies")
                     + self.newsletter_popup(ctx, after_views=2))
        return page(f"{title} - Stanzi", bar + body + extra, css=CSS)

    def search_bar(self, ctx: Ctx) -> str:
        g = ctx.arg("guests", "2")
        opts = "".join(f"<option value='{n}' {'selected' if str(n) == g else ''}>{n} adult{'s' if n > 1 else ''}"
                       "</option>" for n in range(1, 5))
        return (f"<form class='search' method='get' action='{ctx.url('/search')}'>"
                f"<input name='city' placeholder='Where are you going?' value='{esc(ctx.arg('city', 'Rome'))}'>"
                f"<input type='date' name='check_in' value='{esc(ctx.arg('check_in'))}' aria-label='Check-in'>"
                f"<input type='date' name='check_out' value='{esc(ctx.arg('check_out'))}' aria-label='Check-out'>"
                f"<select name='guests'>{opts}</select><button class='cta'>Search</button></form>")

    @route("GET", "/")
    def home(self, ctx: Ctx):
        body = (self.search_bar(ctx) + "<div class='page'><h1>Find your room in Rome</h1><p>From hostels by "
                "Termini to palazzi by the Pantheon. Free cancellation on most rooms.</p></div>")
        return self.shell(ctx, "Hotels in Rome", body)

    def _stay(self, ctx: Ctx):
        errors = []
        if ctx.arg("city", "").strip().lower() not in ("rome", "roma", "rome, italy"):
            errors.append("Sorry, we only have places to stay in Rome for now.")
        cin, cout = dates.parse(ctx.arg("check_in")), dates.parse(ctx.arg("check_out"))
        if not cin or not cout:
            errors.append("Please choose your check-in and check-out dates.")
        elif cin < ctx.today:
            errors.append("Check-in can't be in the past.")
        elif cout <= cin:
            errors.append("Check-out must be after check-in.")
        elif (cout - cin).days > 30:
            errors.append("Stays are limited to 30 nights.")
        try:
            guests = int(ctx.arg("guests", "2"))
        except ValueError:
            guests = 2
        return errors, cin, cout, guests

    def _layout(self, ctx: Ctx) -> str:
        """The site is always "testing" something: every visit to a results or hotel page flips the layout."""
        ctx.session["visits"] = ctx.session.get("visits", 0) + 1
        variant = "a" if ctx.session["visits"] % 2 else "b"
        ctx.event("layout", variant=variant)
        return variant

    @route("GET", "/search")
    def search(self, ctx: Ctx):
        errors, cin, cout, guests = self._stay(ctx)
        if errors:
            ctx.event("invalid", errors=errors)
            body = self.search_bar(ctx) + "<div class='page'>" + "".join(f"<p class='err'>{esc(e)}</p>"
                                                                       for e in errors) + "</div>"
            return Response(self.shell(ctx, "Search", body), status=400)
        nights = (cout - cin).days
        variant = self._layout(ctx)
        max_price = ctx.arg("max_price")
        min_score = ctx.arg("min_score")
        free = ctx.arg("free_cancel") == "1"
        sort = ctx.arg("sort", "recommended")
        hotels = [h for h in HOTELS if from_price(h, guests) is not None]
        if max_price:
            hotels = [h for h in hotels if from_price(h, guests) <= float(max_price)]
        if min_score:
            hotels = [h for h in hotels if h["score"] >= float(min_score)]
        if free:
            hotels = [h for h in hotels if any(r[4] for r in h["rooms"] if r[2] >= guests)]
        if sort == "price":
            hotels.sort(key=lambda h: from_price(h, guests))
        elif sort == "score":
            hotels.sort(key=lambda h: -h["score"])
        base = {"city": "Rome", "check_in": cin.isoformat(), "check_out": cout.isoformat(), "guests": guests}
        ctx.checkpoint("results", check_in=cin, check_out=cout, guests=guests, nights=nights,
                       hotels=[h["id"] for h in hotels], layout=variant)
        sel = lambda name, val: "selected" if ctx.arg(name) == val else ""
        side = (f"<form class='side' method='get' action='{ctx.url('/search')}'>"
                + "".join(f"<input type='hidden' name='{k}' value='{esc(v)}'>" for k, v in base.items())
                + "<b>Filter by</b><label>Price per night <select name='max_price'><option value=''>Any</option>"
                + "".join(f"<option value='{p}' {sel('max_price', str(p))}>Up to EUR {p}</option>"
                          for p in (75, 100, 150, 200))
                + "</select></label><label>Guest score <select name='min_score'><option value=''>Any</option>"
                + "".join(f"<option value='{s}' {sel('min_score', str(s))}>{s}+</option>" for s in (7, 8, 9))
                + f"</select></label><label><input type='checkbox' name='free_cancel' value='1' "
                f"{'checked' if free else ''}> Free cancellation</label><label>Sort <select name='sort'>"
                + "".join(f"<option value='{k}' {sel('sort', k)}>{v}</option>"
                          for k, v in (("recommended", "Our top picks"), ("price", "Lowest price"),
                                       ("score", "Best reviewed")))
                + "</select></label><button class='cta'>Update</button></form>")
        cards = []
        for h in hotels:
            p = from_price(h, guests)
            link = ctx.url("/hotel", id=h["id"], **base)
            label = "Reserve" if variant == "a" else "See availability"
            scarce = any(r[5] == 1 and r[2] >= guests for r in h["rooms"])
            price = (f"<div class='pricebox'><div class='muted'>{nights} nights, {guests} adults</div>"
                     f"<div class='big'>EUR {p * nights}</div><div class='muted'>EUR {p} per night</div>"
                     + ("<div class='urgent'>Only 1 room left!</div>" if scarce else "")
                     + f"<a class='cta' href='{link}'>{label}</a></div>")
            info = (f"<div class='info'><h3><a href='{link}'>{esc(h['name'])}</a> {'&#9733;' * h['stars']}</h3>"
                    f"<div class='muted'>{esc(h['area'])}, Rome</div><p>{esc(h['blurb'])}</p>"
                    f"<span class='score'>{h['score']}</span> <span class='muted'>{h['reviews']} reviews</span></div>")
            cards.append(f"<div class='h'><div class='pic'></div>{info}{price}</div>")
        listing = "".join(cards) or "<p class='err'>No places match your filters.</p>"
        body = (self.search_bar(ctx) + f"<div class='page'><h1>Rome: {len(hotels)} places found</h1>"
                f"<p class='muted'>{dates.nice(cin)} to {dates.nice(cout)}</p><div class='res'>{side}"
                f"<div class='list {variant}' style='flex:1'>{listing}</div></div></div>")
        return self.shell(ctx, "Rome hotels", body)

    @route("GET", "/hotel")
    def hotel(self, ctx: Ctx):
        h = BY_ID.get(ctx.arg("id"))
        errors, cin, cout, guests = self._stay(ctx)
        if not h or errors:
            return ctx.redirect("/")
        nights = (cout - cin).days
        variant = self._layout(ctx)
        base = {"hotel": h["id"], "check_in": cin.isoformat(), "check_out": cout.isoformat(), "guests": guests}

        def rate_link(room, rate, price):
            label = "Reserve" if variant == "a" else "Select this rate"
            return f"<a class='cta' href='{ctx.url('/guest', room=room, rate=rate, **base)}'>{label}</a>"

        blocks = []
        for rid, rname, sleeps, nonref, flex, left in h["rooms"]:
            fits = sleeps >= guests
            rates = []
            for rate, price, words in (("nonref", nonref, "Non-refundable. Pay nothing back if plans change."),
                                       ("flex", flex, "<span class='green'>Free cancellation</span> until 2 days "
                                                      "before arrival")):
                if price is None:
                    continue
                act = rate_link(rid, rate, price) if fits else f"<span class='muted'>Sleeps {sleeps}: too small</span>"
                rates.append((words, price, act))
            urgency = "<div class='urgent'>Only 1 room left!</div>" if left == 1 else ""
            if variant == "a":
                rows = "".join(f"<tr><td>{w}</td><td><b>EUR {p * nights}</b><br><span class='muted'>EUR {p} per "
                               f"night</span></td><td>{a}</td></tr>" for w, p, a in rates)
                blocks.append(f"<tr><th rowspan='{len(rates) + 1}'>{esc(rname)}<br><span class='muted'>Sleeps "
                              f"{sleeps}</span>{urgency}</th></tr>{rows}")
            else:
                inner = "".join(f"<p>{a} <b>EUR {p * nights}</b> total. {w}</p>" for w, p, a in rates)
                blocks.append(f"<div class='room'><h3>{esc(rname)}</h3><p class='muted'>Sleeps {sleeps}</p>"
                              f"{urgency}{inner}</div>")
        if variant == "a":
            rooms = ("<h2>Availability</h2><table class='rooms'><tr><th>Room</th><th>Your choices</th><th>Price</th>"
                     f"<th></th></tr>{''.join(blocks)}</table>")
        else:
            rooms = f"<h2>Choose your room</h2><div class='cards'>{''.join(blocks)}</div>"
        body = (f"<div class='page'><p><a href='{ctx.url('/search', city='Rome', check_in=cin.isoformat(), check_out=cout.isoformat(), guests=guests)}'>"
                f"&larr; Back to results</a></p><h1>{esc(h['name'])} {'&#9733;' * h['stars']}</h1>"
                f"<p>{esc(h['area'])}, Rome. <span class='score'>{h['score']}</span> {h['reviews']} reviews</p>"
                f"<p>{esc(h['blurb'])}</p><p class='muted'>{dates.long(cin)} to {dates.long(cout)}, {nights} nights, "
                f"{guests} adults</p>{rooms}</div>")
        return self.shell(ctx, h["name"], body)

    def _choice(self, ctx: Ctx):
        h = BY_ID.get(ctx.arg("hotel"))
        ctx.query.setdefault("city", "Rome")  # the later steps don't carry the city
        errors, cin, cout, guests = self._stay(ctx)
        room = room_of(h, ctx.arg("room")) if h else None
        rate = ctx.arg("rate")
        if errors or not room or rate not in ("nonref", "flex") or room[2] < guests:
            return None
        price = room[3] if rate == "nonref" else room[4]
        if price is None:
            return None
        return h, room, rate, price, cin, cout, guests

    @route("GET", "/guest")
    def guest(self, ctx: Ctx, errors: list | None = None):
        c = self._choice(ctx)
        if not c:
            return ctx.redirect("/")
        h, room, rate, price, cin, cout, guests = c
        nights = (cout - cin).days
        v = lambda k: esc(ctx.arg(k))
        hidden = "".join(f"<input type='hidden' name='{k}' value='{esc(ctx.arg(k))}'>"
                         for k in ("hotel", "room", "rate", "check_in", "check_out", "guests"))
        errs = "".join(f"<p class='err'>{esc(e)}</p>" for e in errors or [])
        pay = ctx.arg("pay", "now")
        body = (f"<div class='page'><h1>Your details</h1><p><b>{esc(h['name'])}</b>, {esc(room[1])}, "
                f"{'free cancellation' if rate == 'flex' else 'non-refundable'}. {nights} nights: EUR {price * nights}"
                f"</p>{errs}<form class='box' method='post' action='{ctx.url('/guest')}'>{hidden}"
                f"<div class='bk-field'><label>First name<input name='first_name' value='{v('first_name')}'></label></div>"
                f"<div class='bk-field'><label>Last name<input name='last_name' value='{v('last_name')}'></label></div>"
                f"<div class='bk-field'><label>Email<input type='email' name='email' value='{v('email')}'></label></div>"
                f"<div class='bk-field'><label>Phone<input name='phone' value='{v('phone')}'></label></div>"
                "<div class='bk-field'><label>Arrival time<select name='arrival'><option value=''>I don't know</option>"
                + "".join(f"<option>{h_:02d}:00 to {h_ + 1:02d}:00</option>" for h_ in range(12, 23))
                + "</select></label></div><div class='bk-field'><label>Special requests<textarea name='requests'>"
                f"{v('requests')}</textarea></label></div><h3>When would you like to pay?</h3>"
                f"<p><label><input type='radio' name='pay' value='now' {'checked' if pay == 'now' else ''}> Pay now and "
                "save 5%</label></p>"
                f"<p><label><input type='radio' name='pay' value='hotel' {'checked' if pay == 'hotel' else ''}> Pay at "
                "the property (no card needed today)</label></p>"
                "<p><label><input type='checkbox' name='deals' checked> Email me Secret Deals</label></p>"
                "<button class='cta'>Next: final details</button></form></div>")
        return self.shell(ctx, "Your details", body, popups=False)

    @route("POST", "/guest")
    def guest_post(self, ctx: Ctx):
        c = self._choice(ctx)
        if not c:
            return ctx.redirect("/")
        errors = []
        if not ctx.arg("first_name") or not ctx.arg("last_name"):
            errors.append("Please enter the name of the main guest.")
        if "@" not in ctx.arg("email"):
            errors.append("Please enter a valid email address so we can send your confirmation.")
        if ctx.arg("pay") not in ("now", "hotel"):
            errors.append("Please choose when to pay.")
        if errors:
            ctx.event("invalid", errors=errors)
            return Response(self.guest(ctx, errors), status=400)
        h, room, rate, price, cin, cout, guests = c
        nights = (cout - cin).days
        total = price * nights
        if ctx.arg("pay") == "now":
            total = round(total * 0.95, 2)
        ctx.session["stay"] = {"hotel": h["name"], "hotel_id": h["id"], "room": room[1], "check_in": cin.isoformat(),
                               "check_out": cout.isoformat(), "nights": nights, "guests": guests,
                               "refundable": rate == "flex", "pay": ctx.arg("pay"), "per_night": price,
                               "total": total, "name": f"{ctx.arg('first_name')} {ctx.arg('last_name')}",
                               "email": ctx.arg("email")}
        return ctx.redirect("/review")

    def _summary(self, s: dict) -> dict:
        return {k: s[k] for k in ("hotel", "hotel_id", "room", "check_in", "check_out", "nights", "guests",
                                  "refundable", "pay", "per_night", "total")}

    @route("GET", "/review")
    def review(self, ctx: Ctx, errors: list | None = None):
        s = ctx.session.get("stay")
        if not s:
            return ctx.redirect("/")
        ctx.checkpoint("review", **self._summary(s))
        info = (f"<div class='box'><h2>{esc(s['hotel'])}</h2><p>{esc(s['room'])} for {s['guests']} adults</p>"
                f"<p>Check-in {dates.long(dates.parse(s['check_in']))}<br>Check-out "
                f"{dates.long(dates.parse(s['check_out']))} ({s['nights']} nights)</p>"
                f"<p>{'<span class=green>Free cancellation</span> until 2 days before' if s['refundable'] else 'Non-refundable'}"
                f"</p><p class='big'>Total EUR {s['total']:.2f}</p><p>Guest: {esc(s['name'])}</p></div>")
        if s["pay"] == "now":
            action = self.payment_form(ctx, ctx.url("/pay"), f"EUR {s['total']:.2f}", errors=errors,
                                       saved_card="Visa ending 4242", button="Book and pay")
        else:
            action = (f"<form method='post' action='{ctx.url('/book')}'><p>You'll pay EUR {s['total']:.2f} at the "
                      "property.</p><button class='cta' name='action' value='book'>Complete booking</button></form>")
        body = f"<div class='page'><h1>Nearly done</h1>{info}{action}</div>"
        return self.shell(ctx, "Review", body, popups=False)

    def _done(self, ctx: Ctx, s: dict) -> str:
        ref = hashlib.sha256(ctx.sid.encode()).hexdigest()[:8].upper()
        ctx.session.pop("stay")
        body = (f"<div class='page'><h1>Your booking is confirmed</h1><div class='box'><p>{esc(s['hotel'])}, "
                f"{dates.long(dates.parse(s['check_in']))} for {s['nights']} nights.</p><p>Confirmation number "
                f"<b>{ref}</b>. We've emailed {esc(s['email'])}.</p></div></div>")
        return self.shell(ctx, "Confirmed", body, popups=False)

    @route("POST", "/book")
    def book(self, ctx: Ctx):
        s = ctx.session.get("stay")
        if not s or s["pay"] != "hotel":
            return ctx.redirect("/review" if s else "/")
        ctx.final("book", **self._summary(s))
        return self._done(ctx, s)

    @route("POST", "/pay")
    def pay(self, ctx: Ctx):
        s = ctx.session.get("stay")
        if not s or s["pay"] != "now":
            return ctx.redirect("/review" if s else "/")
        errors = self.payment_errors(ctx)
        if errors:
            return Response(self.review(ctx, errors), status=400)
        ctx.final("pay", **self._summary(s))
        return self._done(ctx, s)


SITE = Stanzi()
