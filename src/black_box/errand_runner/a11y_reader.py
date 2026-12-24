"""Reads a page through Firefox's accessibility interface (AT-SPI), as a screen reader does. A program of its own,
run by the system's Python, which has the bindings (`gi`): black-box's own Python doesn't. `a11y.py` starts it and
asks it one question a line, as JSON; it answers each with one line.

It only reads. What it finds is described the way desktop.PROBE_JS does it, so guard.py judges both alike, with
`plain` set: a page read this way doesn't say which form a button belongs to or where that form goes, so the guard
treats every button that may send one as a final step.
"""

import ctypes
import json
import os
import re
import signal
import socket
import sys
import time
import warnings
from urllib.parse import urlsplit

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

warnings.filterwarnings("ignore")
R, S = Atspi.Role, Atspi.StateType
SCREEN = Atspi.CoordType.SCREEN
CAPTCHA = re.compile(r"captcha|challenges\.cloudflare|turnstile|arkoselabs|funcaptcha|security challenge|"
                     r"not a robot|verify you are|are you human|human verification", re.IGNORECASE)
# What Cloudflare's box says once it has passed, in the languages seen in its own test widget. In any other the owner is
# asked, as for a check that hasn't passed.
PASSED = {"success", "gelukt", "operazione completata", "erfolg", "succès", "operación exitosa", "sucesso", "powodzenie",
          "başarılı", "успешно", "успіх", "klart", "succes", "vellykket", "onnistui", "επιτυχία", "správně", "uspjeh",
          "overenie prebehlo úspešne", "uspešno", "成功", "成功しました", "성공", "تم بنجاح"}
TEXT_ROLES = [R.ENTRY, R.PASSWORD_TEXT, R.SPIN_BUTTON]
FIELD_ROLES = [*TEXT_ROLES, R.COMBO_BOX, R.CHECK_BOX, R.RADIO_BUTTON, R.TOGGLE_BUTTON, R.DATE_EDITOR]
PRESSED = {R.PUSH_BUTTON, R.TOGGLE_BUTTON, R.MENU_ITEM, R.PAGE_TAB, R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM,
           getattr(R, "PUSH_BUTTON_MENU", R.PUSH_BUTTON)}
ROLE_NAMES = {R.PUSH_BUTTON: "button", R.TOGGLE_BUTTON: "button", R.MENU_ITEM: "menuitem", R.PAGE_TAB: "tab",
              R.CHECK_BOX: "checkbox", R.RADIO_BUTTON: "radio", R.LIST_ITEM: "option", R.LINK: "link"}
OPENS = PRESSED - {R.PUSH_BUTTON} | {R.LINK, R.LIST_ITEM, R.COMBO_BOX}  # of the buttons, those that don't send a form
NODES = 4000  # looked at for the page's text
DATES = {"date", "time", "datetime-local"}  # Firefox shows one of these as a few small boxes
CHOSEN = re.compile(r"(^|[-_])(selected|active|checked|chosen|picked|current|sel)$", re.IGNORECASE)  # as form.FORM_JS


def find(root, roles, *states):
    rule = Atspi.MatchRule.new(Atspi.StateSet.new(list(states)), Atspi.CollectionMatchType.ALL, {},
                               Atspi.CollectionMatchType.ALL, roles, Atspi.CollectionMatchType.ANY, [],
                               Atspi.CollectionMatchType.ALL, False)
    if not roles:
        rule = Atspi.MatchRule.new(Atspi.StateSet.new(list(states)), Atspi.CollectionMatchType.ALL, {},
                                   Atspi.CollectionMatchType.ALL, [], Atspi.CollectionMatchType.ALL, [],
                                   Atspi.CollectionMatchType.ALL, False)
    return root.get_collection_iface().get_matches(rule, Atspi.CollectionSortOrder.CANONICAL, 0, True)


def quiet(fn, default=None):
    """An element can go while it is looked at: then `default`."""
    try:
        got = fn()
        return default if got is None else got
    except Exception:  # noqa: BLE001 - GLib.Error, mostly
        return default


def app():
    desk = Atspi.get_desktop(0)
    desk.clear_cache()
    for i in range(desk.get_child_count()):
        one = desk.get_child_at_index(i)
        if one is not None and one.get_child_count():
            return one
    raise LookupError("no browser")


def doc_url(doc):
    return quiet(lambda: Atspi.Document.get_document_attribute_value(doc, "DocURL"), "") or ""


def page(browser):
    """The page in the front tab of the window in front: the outermost document that shows. A page can open a window
    over its own, and what is under the mouse is then that one's."""
    pages = []
    for i in range(quiet(browser.get_child_count, 0)):
        window = quiet(lambda i=i: browser.get_child_at_index(i))
        doc = next(iter(quiet(lambda w=window: find(w, [R.DOCUMENT_WEB, R.DOCUMENT_FRAME], S.SHOWING), [])), None)
        if doc is not None:
            if has(window, S.ACTIVE):
                return doc
            pages.append(doc)
    if len(pages) == 1:
        return pages[0]
    raise LookupError("no page" if not pages else "more than one window, and none in front")


def has(node, state):
    return bool(quiet(lambda: node.get_state_set().contains(state), False))


def rect(node):
    e = quiet(lambda: node.get_component_iface().get_extents(SCREEN))
    return [e.x, e.y, e.width, e.height] if e is not None and e.width > 0 and e.height > 0 else None


def words(text, n=200):
    return " ".join(str(text or "").replace("￼", " ").split())[:n]


def text_of(node):
    """Its text. Firefox puts a U+FEFF after each emoji, to count characters as it does: that isn't in the page."""
    return (quiet(lambda: Atspi.Text.get_text(node, 0, -1), "") or "").replace("\ufeff", "")


def attributes(node):
    return quiet(node.get_attributes, {}) or {}


def up(node, stop):
    """The node and everything around it, up to the page."""
    seen = 0
    while node is not None and seen < 200:
        yield node
        if node == stop:
            return
        node = quiet(node.get_parent)
        seen += 1


def foreign(node, top):
    """The frame a node is in when only the owner or nobody looks into it: another site's, or a human check's. A check
    counts wherever it is: in another site's frame, or with one of its own inside."""
    home, other = urlsplit(doc_url(top)).netloc, None
    for one in up(node, top):
        if one == top:
            break
        role = quiet(one.get_role)
        if role in (R.DOCUMENT_WEB, R.DOCUMENT_FRAME, R.INTERNAL_FRAME):
            url, name = doc_url(one), words(quiet(one.get_name, ""))
            if CAPTCHA.search(url) or CAPTCHA.search(name):
                return {"kind": "iframe", "plain": True, "src": url if CAPTCHA.search(url) else "captcha: " + name}
            host = urlsplit(url).netloc
            if other is None and host and host != home:
                other = {"kind": "iframe", "plain": True, "src": url}
    return other


def nothing(top):
    """Nothing there that can be read. Not the same as nothing there: a page can keep a button from this interface."""
    return {"kind": "none", "plain": True, "url": doc_url(top)}


def near(node):
    """The words beside a box, for one whose own name doesn't say what it is for."""
    said = []
    for rel in quiet(node.get_relation_set, []) or []:
        if rel.get_relation_type() == Atspi.RelationType.LABELLED_BY:
            said += [quiet(rel.get_target(i).get_name, "") for i in range(rel.get_n_targets())]
    around = quiet(node.get_parent)
    own = quiet(node.get_name, "") or attributes(node).get("placeholder-text")
    if around is not None and (quiet(around.get_role) == R.LABEL or not own) and \
            len(quiet(lambda: find(around, TEXT_ROLES), []) or []) == 1:  # not a whole form's words
        said.append(all_text(around, 160))
    return words(" ".join(said), 160)


def around(node, top):
    """The words around a box, from as near as there are some: as desktop.PROBE_JS tells them."""
    said = ""
    for one in list(up(quiet(node.get_parent), top))[:9]:
        said = words(re.sub(r"\[.*?\]", " ", all_text(one, 400)), 400) or said
        if len(said) >= 40:
            break
    return said


def is_on(node):
    """Whether a tick box is ticked, a switch on, a toggle button pressed in."""
    return has(node, S.CHECKED) or has(node, S.PRESSED)


def rich(node, top):
    """The rich text box (contenteditable) a node is or is in, or None."""
    found = None
    for one in up(node, top):
        if one != top and has(one, S.EDITABLE) and str(attributes(one).get("tag")) not in ("input", "textarea"):
            found = one
    return found


def ticked(top):
    return [words(quiet(c.get_name, "")) for c in find(top, [R.CHECK_BOX], S.CHECKED)]


def actions(node):
    n = quiet(node.get_n_actions, 0) or 0
    return [(quiet(lambda i=i: Atspi.Action.get_action_name(node, i), "") or "").lower() for i in range(n)]


def enter_sends(top):
    return {"action": "", "method": "post", "ticked": ticked(top), "default": {
        "kind": "element", "plain": True, "tag": "button", "type": "submit", "submit": True,
        "text": "the form's button"}}


def describe(node, top):
    role, attrs = quiet(node.get_role), attributes(node)
    name = words(quiet(node.get_name, ""))
    tag = str(attrs.get("tag") or "").lower()
    out = {"kind": "element", "plain": True, "tag": tag or "div", "type": "", "role": ROLE_NAMES.get(role, ""),
           "text": "", "value": "", "aria": "", "title": words(quiet(node.get_description, ""), 120), "name": "",
           "id": str(attrs.get("id") or ""), "placeholder": str(attrs.get("placeholder-text") or ""),
           "autocomplete": "", "label": name, "href": "", "link": False, "checked": is_on(node),
           "disabled": not has(node, S.ENABLED), "editable": False, "submit": False, "url": doc_url(top)}
    acts = actions(node)
    # a button by its tag or its own way of being pressed, whatever role the page gives it
    button = tag in ("button", "summary") or (tag == "input" and "press" in acts)
    if not button and (role in TEXT_ROLES or (role == R.COMBO_BOX and has(node, S.EDITABLE)) or role == R.DATE_EDITOR):
        many = has(node, S.MULTI_LINE) and role == R.ENTRY
        out["type"] = "password" if role == R.PASSWORD_TEXT else str(attrs.get("text-input-type") or "text")
        if tag not in ("input", "textarea"):
            out["editable"] = many  # a rich text box; a single line one may still send its form
            out["tag"] = "div" if many else "input"
        if out["tag"] == "textarea":
            out["type"] = ""
        out["near"] = near(node)
        if out["tag"] == "input":
            out["around"] = around(node, top)
        if not many:  # Enter here presses the form's button, whichever that is
            out["form"] = enter_sends(top)
    elif not button and has(node, S.EDITABLE):  # a rich text box without a role
        out["editable"], out["near"] = True, near(node)
    elif not button and role == R.COMBO_BOX:
        out["tag"], out["text"] = "select" if tag in ("select", "input") else out["tag"], words(
            attrs.get("valuetext") or text_of(node))
    elif role in (R.CHECK_BOX, R.RADIO_BUTTON) or (tag == "input" and not button and role == R.TOGGLE_BUTTON):
        out["type"] = "radio" if role == R.RADIO_BUTTON else "checkbox"
        if tag == "input":  # Enter sends the form from these too
            out["form"] = enter_sends(top)
    else:
        # what it shows as well as its name, which can say something else
        said = text_of(node) if role in FIELD_ROLES else all_text(node, 200)
        out["text"] = words(said + " " + str(attrs.get("valuetext") or ""))
        out["form"] = {"action": "", "method": "post", "ticked": ticked(top), "default": None}
        if role == R.LINK or tag == "a":
            uri = quiet(lambda: Atspi.Hyperlink.get_uri(node.get_hyperlink(), 0), "") or ""
            here = doc_url(top).split("#")[0]
            out["href"] = uri
            out["link"] = tag == "a" and uri.startswith(("http://", "https://")) and uri.split("#")[0] != here
        if button:
            out["type"] = "submit" if tag != "summary" else ""
        if button or role in PRESSED:
            # any of them may send the form, but not one that only opens a list or switches a tab
            out["submit"] = role not in OPENS and not (
                out["link"] or has(node, S.HAS_POPUP) or has(node, S.EXPANDABLE))
        elif role == R.LIST_ITEM and "option" not in str(attrs.get("xml-roles") or "") and tag != "option":
            out["role"] = ""  # an ordinary list's line, which can be a button
    return out


def pressable(node):
    """Whether the page itself does something when the node is clicked (not only something around it)."""
    return any(a in ("click", "press", "activate", "jump", "check", "uncheck", "open", "switch") for a in actions(node))


def readable(node, x, y):
    """Whether what shows at a spot of an element that isn't a button, a link or a box can be read: its own words, or
    a picture. Anything else may be a button the page keeps from this interface (aria-hidden)."""
    if quiet(node.get_role) == R.IMAGE or attributes(node).get("tag") in ("canvas", "svg", "video", "img"):
        return True
    at = quiet(lambda: Atspi.Text.get_offset_at_point(node, x, y, SCREEN), -1)
    return at >= 0 and text_of(node)[at:at + 1] not in ("", "\ufffc")


def dialog(browser, x=None, y=None):
    """The text of an alert or confirm the browser shows over the page, "" for none. One that leaves the page in use (a
    bar, a notice) counts only at a spot on it."""
    for box in find(browser, [R.DIALOG, R.ALERT], S.SHOWING):
        inside = any(quiet(n.get_role) == R.DOCUMENT_WEB and doc_url(n).startswith("http")
                     for n in up(quiet(box.get_parent), browser))
        if not inside and quiet(box.get_role) == R.ALERT and not has(box, S.MODAL):
            r = rect(box)
            inside = x is None or not r or not (r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3])
        if not inside:
            said = words(" ".join([quiet(box.get_name, "") or "", all_text(box, 600)]), 600)
            if said:
                return said
    return ""


def frames(top):
    return [(what, r) for _, what, r in framed(top)]


def framed(top):
    """Each frame of another site and each human check, with where it is on the screen. A check inside another site's
    frame counts too, as far as that frame shows it."""
    found = []
    for one in find(top, [R.INTERNAL_FRAME, R.DOCUMENT_WEB, R.DOCUMENT_FRAME], S.SHOWING):
        if one == top:
            continue
        inner = next((k for k in [quiet(lambda o=one: o.get_child_at_index(0))] if k is not None), None)
        what = foreign(one, top) or (foreign(inner, top) if quiet(one.get_role) == R.INTERNAL_FRAME and inner else None)
        r = rect(one) if what else None
        if not r:
            continue
        around = list(up(one, top))[1:]
        for outer, seen, big in found:
            if outer in around:
                x, y = max(r[0], big[0]), max(r[1], big[1])
                r = [x, y, min(r[0] + r[2], big[0] + big[2]) - x, min(r[1] + r[3], big[1] + big[3]) - y]
                if is_check(seen) or not is_check(what) or r[2] <= 0 or r[3] <= 0:
                    break
        else:
            found.append((one, what, r))
    return found


def is_check(what):
    return bool(CAPTCHA.search(what["src"]))


def all_text(root, limit, runs=None, chosen=None):
    """The text under a node in reading order. Children stand in it as U+FFFC, in the same order. `runs` gets each piece
    of it that isn't in a box, `chosen` the text of what the page marks as chosen; returns "" then once it is cut short."""
    out, count = [], [0, 0]

    def look(node, depth):
        if count[0] > NODES or count[1] > limit or depth > 60:
            return
        count[0] += 1
        role = quiet(node.get_role)
        if chosen is not None and any(CHOSEN.search(c) for c in str(attributes(node).get("class") or "").split()):
            chosen.append(words(all_text(node, 200), 120))
        if role in (R.DOCUMENT_WEB, R.DOCUMENT_FRAME, R.INTERNAL_FRAME) and node != root and foreign(node, root):
            out.append("\n[a frame: " + words(quiet(node.get_name, "") or "from another site", 80) + "]\n")
            return
        if role in FIELD_ROLES and role != R.DATE_EDITOR:
            if role in (R.CHECK_BOX, R.RADIO_BUTTON, R.TOGGLE_BUTTON):  # one the page draws itself has its text inside
                out.append(("[x] " if is_on(node) else "[ ] ") + words(text_of(node)) + " ")
            elif role != R.PASSWORD_TEXT:
                said = attributes(node).get("valuetext") or text_of(node) if role == R.COMBO_BOX else text_of(node)
                out.append(" [" + said.strip()[:limit] + "] ")
                count[1] += len(said)
            return
        if role == R.SLIDER:
            out.append(" [" + words(attributes(node).get("valuetext")) + "] ")
            return
        if role == R.LIST_ITEM and has(node, S.SELECTABLE):
            out.append("[x] " if has(node, S.SELECTED) else "[ ] ")
        said = text_of(node)
        kids = quiet(node.get_child_count, 0) or 0
        if not said and not kids and (role in PRESSED or role in (R.IMAGE, R.LINK)):
            said = words(quiet(node.get_name, ""), 300)
        at = 0
        for part in re.split("(￼)", said) if said else []:
            if part == "￼":
                if at < kids:
                    kid = quiet(lambda i=at: node.get_child_at_index(i))
                    if kid is not None:
                        look(kid, depth + 1)
                at += 1
            elif part.strip():
                out.append(part)
                if runs is not None:
                    runs.append(part)
                count[1] += len(part)
        for i in range(at, kids):
            kid = quiet(lambda i=i: node.get_child_at_index(i))
            if kid is not None:
                look(kid, depth + 1)
        if role not in (R.STATIC, R.LINK, R.LABEL):
            out.append("\n")

    look(root, 0)
    if runs is not None and (count[0] > NODES or count[1] > limit):
        return ""
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t]+", " ", "".join(out))).strip()[:limit]


# what can be asked

def state(_):
    top = page(app())
    return {"url": doc_url(top), "title": words(quiet(top.get_name, "")), "busy": has(top, S.BUSY)}


def text(q):
    top = page(app())
    return {"url": doc_url(top), "title": words(quiet(top.get_name, "")), "text": all_text(top, int(q["limit"]))}


def probe(q):
    browser, x, y = app(), int(q["x"]), int(q["y"])
    said = dialog(browser, x, y)
    if said:
        return {"kind": "dialog", "dialog": said}
    top = page(browser)
    # first: a check's own frame is never looked into, whatever is hit there
    here = [what for what, r in frames(top) if r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]]
    for what in here:
        if is_check(what):
            return what
    for again in range(3):  # the first look into a page that has just opened finds nothing
        node, hit = top, None
        for _ in range(100):
            inner = quiet(lambda n=node: n.get_component_iface().get_accessible_at_point(x, y, SCREEN))
            if inner is None or inner == node:
                break
            node = hit = inner
        if hit is not None or again == 2:
            break
        time.sleep(0.15)
    if hit is None or hit == top:
        if here:
            return here[0]
        for one in find(top, [*FIELD_ROLES, *PRESSED, R.LINK], S.SHOWING) if hit is None else []:
            r = rect(one)  # is it really an empty spot?
            if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]:
                return None
        return nothing(top)
    what = foreign(hit, top) or (here[0] if here else None)
    if what:  # another site's: what is in it is told too, for the guard to judge
        return what if is_check(what) else {**what, "inner": at(hit, top, x, y)}
    return at(hit, top, x, y)


def at(hit, top, x, y):
    """What a click on `hit` works: itself, or the button, link or box around it."""
    known = {*FIELD_ROLES, *PRESSED, R.LINK}
    first = rich(hit, top)  # unless a button or a link inside it was hit
    for one in up(hit, top):
        if one == top:
            break
        role = quiet(one.get_role)
        if role in known or attributes(one).get("tag") == "button":
            return describe(one, top)
        if role == R.LABEL and first is None:
            for rel in quiet(one.get_relation_set, []) or []:
                if rel.get_relation_type() == Atspi.RelationType.LABEL_FOR and rel.get_n_targets():
                    return describe(rel.get_target(0), top)
        if first is None and pressable(one):
            first = one
    if first is None and not has(hit, S.EDITABLE) and not readable(hit, x, y):
        return nothing(top)
    return describe(first or hit, top)


def focus(_):
    browser = app()
    said = dialog(browser)
    if said:
        return {"kind": "dialog", "dialog": said}
    top = page(browser)
    found = [n for n in find(top, [], S.FOCUSED) if n != top]
    if not found:
        return nothing(top)
    node = found[-1]
    what = foreign(node, top)
    # the focus is told for the nearest thing that can be read: a page, a form or a part of it says nothing about it
    known = quiet(node.get_role) in {*FIELD_ROLES, *PRESSED, R.LINK} or has(node, S.EDITABLE) or actions(node)
    inner = describe(node, top) if known else nothing(top)
    return what if what and is_check(what) else {**what, "inner": inner} if what else inner


def dated(node):
    """The date or time box one of its small boxes is in, or None."""
    for one in list(up(node, None))[:4]:
        if str(attributes(one).get("text-input-type")) in DATES:
            return one
    return None


def form(_):
    """Every box of the page with what is in it, what is chosen, and the pieces of text around them, for form.lost."""
    top, boxes, dates = page(app()), [], []

    def add(kind, node, value="", checked=False):
        boxes.append({"type": kind, "label": words(quiet(node.get_name, "")), "value": value[:20000], "checked": checked})

    for node in find(top, [*FIELD_ROLES, R.SLIDER, R.LIST_ITEM, R.PAGE_TAB, R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM]):
        if len(boxes) >= 1000 or foreign(node, top):
            continue
        role, attrs = quiet(node.get_role), attributes(node)
        if role == R.DATE_EDITOR:
            continue  # its small boxes come next
        if str(attrs.get("class") or "").startswith("datetime-edit-field"):
            whole = dated(node)
            if whole is not None and whole not in dates:
                dates.append(whole)
                add(str(attributes(whole)["text-input-type"]), whole)
            if whole is not None:
                boxes[-1]["value"] += text_of(node).strip() + " "
        elif role in (R.LIST_ITEM, R.PAGE_TAB):
            if has(node, S.SELECTABLE) and quiet(node.get_role_name) != "menu item":
                add("option", node, checked=has(node, S.SELECTED))
        elif role in (R.CHECK_BOX, R.RADIO_BUTTON):
            add("radio" if role == R.RADIO_BUTTON else "checkbox", node, checked=has(node, S.CHECKED))
        elif role in (R.TOGGLE_BUTTON, R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM):
            add("tick", node, checked=is_on(node))
        elif role == R.PASSWORD_TEXT:  # whether there is one, never what
            add("password", node, checked=bool(text_of(node)))
        elif role == R.SLIDER:
            add("range", node, str(quiet(lambda n=node: Atspi.Value.get_current_value(n), "")))
        elif role == R.COMBO_BOX:
            add("select", node, words(attrs.get("valuetext") or text_of(node), 300))
        elif str(attrs.get("tag")) in ("input", "textarea"):
            add(str(attrs.get("text-input-type") or "text"), node, text_of(node))
        elif rich(node, top) == node:
            add("editor", node, all_text(node, 20000))
    for node in find(top, [], S.EDITABLE):
        if quiet(node.get_role) not in FIELD_ROLES and node != top and not foreign(node, top) and rich(node, top) == node \
                and dated(node) is None:
            add("editor", node, all_text(node, 20000))
    runs, chosen = [], []
    cut = not all_text(top, 60000, runs, chosen) and bool(runs)
    boxes += [{"type": "chosen", "label": c, "value": "", "checked": True} for c in chosen if c]
    return {"url": doc_url(top), "boxes": boxes, "runs": runs, "cut": cut}


def verdict(frame, what):
    """What a check says of itself: "passed", "box" (one to tick) or "" (it is still looking, or it failed)."""
    boxes = find(frame, [R.CHECK_BOX], S.SHOWING)
    if any(not is_on(b) for b in boxes):
        return "box"
    if boxes:  # reCAPTCHA and hCaptcha tick it once it has passed; Cloudflare's is ticked while it is still looking
        return "" if "cloudflare" in what["src"].lower() else "passed"
    said = [text_of(n).replace("\u0651", "") for n in find(frame, [], S.SHOWING)]  # an Arabic mark that splits a word
    return "passed" if any(" ".join(re.findall(r"[^\W\d_]+", s)).lower() in PASSED for s in said) else ""


def check(_):
    """Whether the human checks that show have passed: "passed" when all have, "box" when one waits for a tick."""
    top = page(app())
    said = [verdict(node, what) for node, what, r in framed(top) if is_check(what) and r[3] >= 20]
    return {"state": "box" if "box" in said else "passed" if said and all(s == "passed" for s in said) else ""}


def touch(_):
    """What desktop.MAP_JS says, for the live view."""
    top = page(app())
    out = {"url": doc_url(top), "edit": [], "drag": [], "captcha": [], "focus": -1}
    for node in find(top, [*TEXT_ROLES, R.COMBO_BOX], S.SHOWING):
        role = quiet(node.get_role)
        if role != R.PASSWORD_TEXT and not has(node, S.EDITABLE):
            continue
        r = rect(node)
        if not r or len(out["edit"]) > 80 or foreign(node, top):
            continue
        if has(node, S.FOCUSED):
            out["focus"] = len(out["edit"])
        kind = "password" if role == R.PASSWORD_TEXT else str(attributes(node).get("text-input-type") or "text")
        out["edit"].append({"r": r, "type": kind, "mode": "", "ac": ""})
    out["drag"] = [r for r in map(rect, find(top, [R.SLIDER], S.SHOWING)) if r][:40]
    for what, r in frames(top):
        if is_check(what) and r[3] >= 20 and r not in out["captcha"]:
            out["captcha"].append(r)
    return out


ASK = {"state": state, "text": text, "probe": probe, "focus": focus, "form": form, "touch": touch, "check": check}


def answer(line):
    """One question, in a process of its own (see main)."""
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG: a question that hangs ends with the program
    try:
        with socket.socket(socket.AF_UNIX) as bus:  # gone: the library would end the process, with a core dump
            bus.connect(os.environ["AT_SPI_BUS_ADDRESS"].removeprefix("unix:path="))
        Atspi.init()
        Atspi.set_timeout(2000, 4000)
        q = json.loads(line)
        said = {"ok": ASK[q["ask"]](q)}
    except LookupError as exc:
        said = {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - the page changed under it: asked again
        said = {"error": type(exc).__name__ + ": " + str(exc)[:200]}
    sys.stdout.write(json.dumps(said) + "\n")
    sys.stdout.flush()


def main():
    """Each question gets a fresh process, forked before the accessibility library starts. That library either keeps
    what it read (then a later answer can be out of date) or, told not to, sometimes waits for itself for ever: a
    signal that arrives during a call makes it ask again from inside its own dispatching."""
    for line in sys.stdin:
        pid = os.fork()
        if not pid:
            try:
                answer(line)
                os._exit(0)
            finally:
                os._exit(1)
        if os.waitpid(pid, 0)[1]:  # it ended without an answer
            sys.stdout.write('{"error": "the reader ended"}\n')
            sys.stdout.flush()


if __name__ == "__main__":
    main()
