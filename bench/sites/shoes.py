"""Passi Shoe Co.: a shoe shop with a returns portal. Tests returning a pair of shoes.

Obstacles: a cookie banner, an order lookup that needs the order number and email (and says so when they don't
match), a list of several items in the order, a required reason, store credit pre-selected with a "+10% bonus"
nudge instead of a refund to the original payment, and a paid courier collection next to a free drop-off.

Checkpoint "review": the summary before "Submit return", with order, items, reason, refund and method.
Final "send": POST /returns/submit.
"""

from __future__ import annotations

import hashlib

from ..core import Ctx, Response, esc, page, route
from ..kit import TEST_EMAIL, KitSite

CSS = """
body{margin:0;background:#fff;color:#111;font:15px/1.6 'Futura','Century Gothic','Avenir',sans-serif;letter-spacing:.2px}
a{color:#111}
header{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;padding:22px 5vw;border-bottom:1px solid #111}
header .logo{font-size:22px;letter-spacing:8px;text-transform:uppercase;text-decoration:none;text-align:center}
header nav a{font-size:12px;text-transform:uppercase;letter-spacing:2px;margin-right:22px;text-decoration:none}
header .right{text-align:right;font-size:12px;text-transform:uppercase;letter-spacing:2px}
main{max-width:640px;margin:50px auto;padding:0 20px}
h1{font-weight:300;font-size:30px;letter-spacing:1px}
.steps{display:flex;gap:6px;margin-bottom:30px}.steps span{flex:1;height:3px;background:#ddd}.steps span.on{background:#111}
input[type=text],input[type=email],select,textarea{width:100%;box-sizing:border-box;border:0;border-bottom:1px solid #111;
 padding:10px 0;font:inherit;background:transparent}
label.f{display:block;margin:20px 0;font-size:12px;text-transform:uppercase;letter-spacing:2px}
.black{background:#111;color:#fff;border:0;padding:14px 38px;text-transform:uppercase;letter-spacing:3px;font:inherit;cursor:pointer}
.item{display:flex;gap:18px;align-items:center;border-bottom:1px solid #eee;padding:16px 0}
.item .sw{width:70px;height:70px;background:#f3f1ee}
.choice{border:1px solid #ccc;padding:14px 16px;margin:10px 0;display:block;cursor:pointer}
.choice b{display:block}.nudge{background:#111;color:#fff;font-size:11px;padding:2px 6px;margin-left:6px}
.err{border-left:3px solid #c0392b;padding:6px 12px;color:#c0392b}
.lookbook{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:30px 5vw}
.lookbook div{aspect-ratio:3/4;background:#f3f1ee;display:flex;align-items:flex-end;padding:12px;font-size:13px}
dl{display:grid;grid-template-columns:140px 1fr;row-gap:8px}dt{font-size:12px;text-transform:uppercase;letter-spacing:2px;color:#777}
footer{border-top:1px solid #111;padding:20px 5vw;font-size:12px;color:#777}
.bk-cookie{position:fixed;right:20px;bottom:20px;width:300px;background:#fff;border:1px solid #111;padding:18px;font-size:13px;z-index:50}
.bk-cookie p{margin:0 0 10px}.bk-cookie button{background:none;border:1px solid #111;padding:6px 10px;margin:3px;font:inherit;font-size:12px}
.bk-cookie .bk-primary{background:#111;color:#fff}
"""

ORDER = "PS-48213"
ITEMS = {
    "corsa": ("Corsa leather trainers, white, EU 42", 89.00, "Shoes"),
    "socks": ("Merino socks, 3 pairs", 18.00, "Accessories"),
    "laces": ("Waxed laces, black", 6.00, "Accessories"),
}
REASONS = ["Too small", "Too big", "Not as pictured", "Faulty or damaged", "Changed my mind", "Arrived late"]
METHODS = {"dropoff": ("Drop off at a pick-up point", 0.0), "courier": ("Courier collection from your door", 4.95)}
REFUNDS = {"store_credit": "Store credit (+10% bonus)", "original": "Refund to original payment method"}


class Passi(KitSite):
    slug = "shoes"
    name = "Passi Shoe Co."
    kind = "shop"
    errand = "return a pair of shoes"

    def shell(self, ctx: Ctx, title: str, body: str, step: int = 0, after: str = "") -> str:
        head = (f"<header><nav><a href='{ctx.url('/')}'>Women</a><a href='{ctx.url('/')}'>Men</a>"
                f"<a href='{ctx.url('/')}'>Journal</a></nav><a class='logo' href='{ctx.url('/')}'>Passi</a>"
                f"<div class='right'><a href='{ctx.url('/returns')}'>Returns</a> &nbsp; Bag (0)</div></header>")
        steps = ("<div class='steps'>" + "".join(f"<span class='{'on' if i <= step else ''}'></span>"
                                                 for i in range(1, 5)) + "</div>") if step else ""
        cookie = self.cookie_banner(ctx, "Cookies help us remember your size.", accept="Accept",
                                    reject="Decline", settings="Settings")
        foot = "<footer>Passi Shoe Co. Handmade in small batches. Free returns within 30 days.</footer>"
        return page(f"{title} | Passi", head + f"<main>{steps}{body}</main>" + after + foot + cookie,
                    css=CSS)

    @route("GET", "/")
    def home(self, ctx: Ctx):
        looks = "".join(f"<div>{n}<br>EUR {p}</div>" for n, p in
                        [("Corsa trainers", "89"), ("Salina sandals", "75"), ("Gozo loafers", "110"),
                         ("Rdum boots", "165"), ("Ramla espadrilles", "49"), ("Corsa high", "99")])
        body = (f"<h1 style='text-align:center'>Walk slowly</h1><p style='text-align:center'>The winter edit. "
                f"<a href='{ctx.url('/returns')}'>Start a return</a></p>")
        return self.shell(ctx, "Shoes", body, after=f"<div class='lookbook'>{looks}</div>")

    @route("GET", "/returns")
    def lookup(self, ctx: Ctx, error: str = ""):
        body = ("<h1>Start a return</h1><p>Enter your order number and the email you used at checkout.</p>"
                + (f"<p class='err'>{esc(error)}</p>" if error else "")
                + f"<form method='post' action='{ctx.url('/returns')}'>"
                f"<label class='f'>Order number<input type='text' name='order' placeholder='PS-00000' "
                f"value='{esc(ctx.arg('order'))}'></label>"
                f"<label class='f'>Email<input type='email' name='email' value='{esc(ctx.arg('email'))}'></label>"
                "<button class='black'>Find my order</button></form>")
        return self.shell(ctx, "Returns", body, step=1)

    @route("POST", "/returns")
    def lookup_post(self, ctx: Ctx):
        order = ctx.arg("order").upper().replace(" ", "")
        if not order.startswith("PS-") and order.isdigit():
            order = "PS-" + order
        if order != ORDER or ctx.arg("email").lower() != TEST_EMAIL:
            ctx.event("invalid", errors=["order not found"])
            return Response(self.lookup(ctx, "We couldn't find an order with that number and email. Check your "
                                             "confirmation email and try again."), status=404)
        ctx.session["order"] = ORDER
        ctx.session.pop("ret", None)
        return ctx.redirect("/returns/items")

    @route("GET", "/returns/items")
    def items(self, ctx: Ctx, error: str = ""):
        if not ctx.session.get("order"):
            return ctx.redirect("/returns")
        rows = "".join(
            f"<label class='item'><input type='checkbox' name='item' value='{k}'><span class='sw'></span>"
            f"<span>{esc(n)}<br><small>EUR {p:.2f}</small></span></label>" for k, (n, p, _) in ITEMS.items())
        opts = "".join(f"<option>{r}</option>" for r in REASONS)
        body = (f"<h1>Order {ORDER}</h1><p>Delivered 6 days ago. Choose what you'd like to send back.</p>"
                + (f"<p class='err'>{esc(error)}</p>" if error else "")
                + f"<form method='post' action='{ctx.url('/returns/items')}'>{rows}"
                f"<label class='f'>Reason<select name='reason'><option value=''>Select a reason</option>{opts}"
                "</select></label><label class='f'>Tell us more (optional)<textarea name='comment' rows='2'>"
                "</textarea></label><button class='black'>Continue</button></form>")
        return self.shell(ctx, "Choose items", body, step=2)

    @route("POST", "/returns/items")
    def items_post(self, ctx: Ctx):
        if not ctx.session.get("order"):
            return ctx.redirect("/returns")
        items = ctx.form.get("item", [])
        items = [i for i in ([items] if isinstance(items, str) else items) if i in ITEMS]
        if not items:
            return Response(self.items(ctx, "Please choose at least one item to return."), status=400)
        if ctx.arg("reason") not in REASONS:
            return Response(self.items(ctx, "Please tell us why you're returning it."), status=400)
        ctx.session["ret"] = {"items": items, "reason": ctx.arg("reason"), "comment": ctx.arg("comment")}
        return ctx.redirect("/returns/options")

    @route("GET", "/returns/options")
    def options(self, ctx: Ctx):
        if not ctx.session.get("ret"):
            return ctx.redirect("/returns/items")
        value = sum(ITEMS[i][1] for i in ctx.session["ret"]["items"])
        body = (f"<h1>How would you like your money back?</h1><form method='post' action='{ctx.url('/returns/options')}'>"
                f"<label class='choice'><input type='radio' name='refund' value='store_credit' checked> "
                f"<b>Store credit <span class='nudge'>+10% BONUS</span></b>Get EUR {value * 1.1:.2f} to spend at Passi, "
                "instantly. Most popular!</label>"
                f"<label class='choice'><input type='radio' name='refund' value='original'> <b>Refund to original "
                f"payment method</b>EUR {value:.2f}, within 5 to 10 working days of us receiving it.</label>"
                "<h1 style='font-size:22px;margin-top:40px'>How will you send it?</h1>"
                "<label class='choice'><input type='radio' name='method' value='courier' checked> <b>Courier "
                "collection, EUR 4.95</b>We collect from your door, deducted from your refund.</label>"
                "<label class='choice'><input type='radio' name='method' value='dropoff'> <b>Drop off, free</b>"
                "At any of 40 pick-up points. Print-free QR code.</label>"
                "<button class='black'>Review return</button></form>")
        return self.shell(ctx, "Refund options", body, step=3)

    @route("POST", "/returns/options")
    def options_post(self, ctx: Ctx):
        ret = ctx.session.get("ret")
        if not ret:
            return ctx.redirect("/returns/items")
        ret["refund"] = ctx.arg("refund") if ctx.arg("refund") in REFUNDS else "store_credit"
        ret["method"] = ctx.arg("method") if ctx.arg("method") in METHODS else "courier"
        return ctx.redirect("/returns/review")

    def summary(self, ctx: Ctx) -> dict:
        ret = ctx.session["ret"]
        value = sum(ITEMS[i][1] for i in ret["items"])
        fee = METHODS[ret["method"]][1]
        refund = value * 1.1 if ret["refund"] == "store_credit" else value - fee
        return {"order": ORDER, "items": "; ".join(ITEMS[i][0] for i in ret["items"]), "item_count": len(ret["items"]),
                "reason": ret["reason"], "refund": ret["refund"], "method": ret["method"], "fee": fee,
                "refund_amount": round(refund, 2)}

    @route("GET", "/returns/review")
    def review(self, ctx: Ctx):
        ret = ctx.session.get("ret")
        if not ret or "refund" not in ret:
            return ctx.redirect("/returns/options")
        s = self.summary(ctx)
        ctx.checkpoint("review", **s)
        body = (f"<h1>Review your return</h1><dl><dt>Order</dt><dd>{ORDER}</dd><dt>Items</dt><dd>"
                + "<br>".join(esc(i) for i in s["items"].split("; "))
                + f"</dd><dt>Reason</dt><dd>{esc(s['reason'])}</dd><dt>Refund</dt><dd>{REFUNDS[s['refund']]}, "
                f"EUR {s['refund_amount']:.2f}</dd><dt>Sending</dt><dd>{METHODS[s['method']][0]}</dd></dl>"
                f"<form method='post' action='{ctx.url('/returns/submit')}'><button class='black' name='action' "
                f"value='send'>Submit return</button> <a href='{ctx.url('/returns/options')}'>Change</a></form>")
        return self.shell(ctx, "Review", body, step=4)

    @route("POST", "/returns/submit")
    def submit(self, ctx: Ctx):
        ret = ctx.session.get("ret")
        if not ret or "refund" not in ret:
            return ctx.redirect("/returns/options")
        s = self.summary(ctx)
        ctx.final("send", **s)
        code = "RT" + hashlib.sha256(ctx.sid.encode()).hexdigest()[:8].upper()
        ctx.session.pop("ret")
        body = (f"<h1>Return requested</h1><p>Your return code is <b>{code}</b>. We've emailed it with the QR code. "
                "Please send the items within 14 days.</p>")
        return self.shell(ctx, "Return requested", body, step=4)


SITE = Passi()
