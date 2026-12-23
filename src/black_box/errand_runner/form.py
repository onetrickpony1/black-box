"""Whether a page came back as it was after its browser was opened again (`Desktop.let_go`).

Before: FORM_JS, run in the page while Marionette is still there. After: what the accessibility reader finds
(`a11y_reader.form`). The two name and order things slightly differently, so `lost` pairs boxes by name first, then by
order. It errs towards naming something that is fine: that costs the errand one look, while a box that silently came
back empty would be sent, or shown to the owner as filled in.
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlsplit

# Everything the page shows and everything set on it, through shadow roots and the page's own frames. A password is
# never read, only whether there is one.
FORM_JS = r"""
const out = {url: location.href, boxes: [], lines: []}, CHECK = '.cf-turnstile, .g-recaptcha, .h-captcha';
const NOT_KEPT = ['hidden','submit','button','image','reset','color'], TICKS = /^(checkbox|radio|switch|menuitemcheckbox|menuitemradio)$/;
const CHOSEN = /(^|[-_])(selected|active|checked|chosen|picked|current|sel)$/i;
let line = '';
function txt(s, n) { return (s || '').replace(/\s+/g, ' ').trim().slice(0, n || 120); }
function flush() { const t = txt(line, 300); line = ''; if (t && out.lines.length < 1500) out.lines.push(t); }
function words(e) {  // the text of a label, without that of a box inside it
  if (e.nodeType === 3) return e.data;
  if (e.nodeType !== 1 || /^(INPUT|SELECT|TEXTAREA|SCRIPT|STYLE)$/.test(e.tagName) || e.getAttribute('aria-hidden') === 'true') return '';
  return [...e.childNodes].map(words).join('');
}
function by(e, a) { return (e.getAttribute(a) || '').split(/\s+/).map(i => i && e.getRootNode().getElementById ? e.getRootNode().getElementById(i) : null)
  .filter(Boolean).map(words).join(' '); }
function name(e) { return txt(by(e, 'aria-labelledby') || e.getAttribute('aria-label') || (e.labels && [...e.labels].map(words).join(' ')) ||
  e.title || e.placeholder); }
function group(e) {
  const g = e.closest('fieldset, [role=radiogroup], [role=group]'); if (!g) return '';
  const l = g.querySelector('legend'); return txt(by(g, 'aria-labelledby') || g.getAttribute('aria-label') || (l && words(l)), 40);
}
function box(e, type, value, checked) {
  if (out.boxes.length < 1000) out.boxes.push({type: type, label: name(e), id: txt(e.name || e.id, 60), group: group(e), value: String(value || '').slice(0, 20000), checked: !!checked});
}
function native(e) {
  if (e.tagName === 'SELECT') {
    if (e.multiple || e.size > 1) for (const o of e.options) out.boxes.push({type: 'option', label: txt(o.label || o.text), id: '', group: name(e), value: '', checked: o.selected});
    else box(e, 'select', e.selectedIndex < 0 ? '' : txt(e.selectedOptions[0].label || e.selectedOptions[0].text, 300));
    return;
  }
  const type = e.type;
  if (NOT_KEPT.includes(type)) return;
  if (type === 'checkbox' || type === 'radio') box(e, type, '', e.checked);
  else if (type === 'password') box(e, type, '', e.value !== '');  // whether, never what
  else if (type === 'file') { if (e.files.length) box(e, type, e.files[0].name); }
  else box(e, type, e.value);
}
// a box that doesn't show can't be looked at afterwards. Firefox brings it back unless the page asked it not to
function unseen(e, aria) {
  if (!('value' in e) || e.tagName === 'BUTTON' || [...NOT_KEPT, 'password', 'file', 'checkbox', 'radio', 'range'].includes(e.type)) return;
  const select = e.tagName === 'SELECT', now = select ? txt(e.selectedOptions[0] && e.selectedOptions[0].text, 300) : e.value;
  const set = select ? e.selectedIndex > 0 && !e.selectedOptions[0].defaultSelected : e.value !== e.defaultValue && e.value.trim();
  if (set && (aria || e.autocomplete === 'off' || (e.form && e.form.autocomplete === 'off'))) box(e, 'unseen', now);
}
function look(e, off, aria) {
  if (e.nodeType === 3) { if (!off && !aria) line += e.data; return; }
  if (e.nodeType !== 1) { if (e.nodeType === 11) for (const k of e.childNodes) look(k, off, aria); return; }
  const tag = e.tagName.toUpperCase();
  if (/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|SVG|CANVAS|HEAD|VIDEO|AUDIO|OBJECT)$/.test(tag) || e.matches(CHECK)) return;
  const css = getComputedStyle(e), role = (e.getAttribute('role') || '').trim().split(/\s+/)[0];
  off = off || css.display === 'none' || (css.display !== 'contents' && e.checkVisibility && !e.checkVisibility());
  const veiled = off || css.visibility !== 'visible';
  aria = aria || e.getAttribute('aria-hidden') === 'true';
  if (tag === 'BR') { line += ' '; return; }
  if (role === 'img') return;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') { flush(); if (veiled || aria) unseen(e, aria); else native(e); return; }
  if (tag === 'IFRAME' || tag === 'FRAME') {
    flush(); let d = null; try { d = e.contentDocument; } catch (x) {}
    if (d && d.body) { look(d.body, veiled, aria); flush(); }
    return;
  }
  const inline = css.display === 'inline' || css.display === 'contents';
  if (!veiled && !aria) {
    if (e.isContentEditable) { flush(); box(e, 'editor', e.innerText); return; }
    const own = e.getAttribute('aria-label') || by(e, 'aria-labelledby') || e.innerText;
    let ticked = null;
    if (TICKS.test(role)) ticked = e.getAttribute('aria-checked') === 'true';
    else if (e.hasAttribute('aria-pressed')) ticked = e.getAttribute('aria-pressed') === 'true';
    else if ((role === 'option' || role === 'tab') && e.hasAttribute('aria-selected')) ticked = e.getAttribute('aria-selected') === 'true';
    if (ticked !== null) {
      flush(); out.boxes.push({type: role === 'radio' ? 'radio' : 'tick', label: txt(own), id: e.id, group: group(e), value: '', checked: ticked}); return;
    }
    if (role === 'combobox') { flush(); box(e, 'select', txt(e.innerText, 300)); return; }
    if ([...e.classList].some(c => CHOSEN.test(c)) && !e.querySelector('input,select,textarea') && txt(e.innerText) && e.innerText.length <= 60 &&
        out.boxes.length < 1000) out.boxes.push({type: 'chosen', label: txt(e.innerText), id: '', group: '', value: '', checked: true});
  }
  const apart = !inline || tag === 'BUTTON' || !!role;
  if (apart) flush();
  for (const k of (e.shadowRoot || e).childNodes) {
    if (k.nodeType === 1 && k.tagName === 'SLOT' && k.assignedNodes) for (const n of (k.assignedNodes().length ? k.assignedNodes() : k.childNodes)) look(n, off, aria);
    else look(k, off, aria);
  }
  if (apart) flush();
}
if (document.body) look(document.body, false, false);
flush();
return out;
"""

TICKS = {"checkbox", "radio", "tick", "option"}
DATES = {"date", "time", "datetime-local"}
CUT = 9000  # characters of a box compared; a page can cut what the reader gives
SHOWN = 5  # pieces of text named when the page shows something else


def squash(text) -> str:
    """The text without anything the two ways of reading differ in: spaces, the marks a screen reader gets."""
    return re.sub(r"[\s\ufeff\ufffc\u00ad\u200b]+", "", str(text or "")).casefold()


def same_date(before: str, after: str) -> bool:
    """"2027-03-14" or "19:30" as the page holds it, against the parts it shows, in the order and the clock of the
    computer's language ("3 14 2027", "07 30 PM")."""
    day, _, clock = before.partition("T") if "T" in before else (("", "", before) if ":" in before else (before, "", ""))
    shown = sorted(int(n) for n in re.findall(r"\d+", after))
    want = [int(n) for n in re.findall(r"\d+", day)]
    if not clock:
        return sorted(want) == shown
    hour, minute, *_ = (int(n) for n in re.findall(r"\d+", clock))
    half = re.search(r"\b([ap])\.?m\b", after, re.IGNORECASE)
    if half:
        return sorted([*want, hour % 12 or 12, minute]) == shown and (half[1].lower() == "p") == (hour >= 12)
    return sorted([*want, hour, minute]) == shown


def same(before: dict, after: dict) -> bool:
    kind, was, now = before.get("type"), str(before.get("value") or ""), str(after.get("value") or "")
    if kind in TICKS or kind == "password":
        return bool(before.get("checked")) == bool(after.get("checked"))
    if kind in DATES:
        return same_date(was, now) if was else not re.search(r"\d", now)
    if kind == "editor":  # its lists come with their bullets
        return re.sub(r"\W+", "", was.casefold())[:CUT] == re.sub(r"\W+", "", now.casefold())[:CUT]
    if kind in ("number", "range"):
        try:
            return float(was or "nan") == float(now or "nan") or was.strip() == now.strip()
        except ValueError:
            return re.sub(r"\D", "", was) == re.sub(r"\D", "", now)
    return squash(was)[:CUT] == squash(now)[:CUT]


def _pairs(before: list[dict], after: list[dict]):
    """Each box of `before` with the one of `after` it is, or None: by name, then by value, then by order."""
    named: dict[str, list[int]] = {}
    for k, a in enumerate(after):
        named.setdefault(squash(a.get("label"))[:60], []).append(k)
    left, got = [], {}
    for i, box in enumerate(before):
        hits = named.get(squash(box.get("label"))[:60])
        if hits:
            got[i] = after[hits.pop(0)]
        else:
            left.append(i)
    rest = [after[k] for k in sorted(k for hits in named.values() for k in hits)]
    if len(left) == len(rest):
        got.update(zip(left, rest))
    else:
        for i in left:
            if before[i].get("value"):
                hit = next((a for a in rest if same(before[i], a)), None)
                if hit is not None:
                    rest.remove(hit)
                    got[i] = hit
    return [(box, got.get(i)) for i, box in enumerate(before)]


def _name(box: dict) -> str:
    name = " ".join(str(box.get("label") or box.get("id") or "").split()) or "a box without a name"
    group = " ".join(str(box.get("group") or "").split())
    return f"{name} ({group})" if group and group != name else name


def _sort(box: dict) -> str:
    kind = box.get("type")
    return "tick" if kind in TICKS else kind if kind in ("password", "editor", "chosen") else "text"


def lost(before: dict | None, after: dict | None) -> list[str]:
    """What isn't as it was, in words for the errand: boxes that were filled in, ticked or emptied, and text that
    doesn't show any more. `before` is what FORM_JS found, `after` what Desktop.form does."""
    if not before:
        return ["everything (the page couldn't be read before it was opened again)"]
    after = after or {}
    out, radios = [], []
    whole = "".join(squash(r) for r in after.get("runs") or [])
    seen = [b for b in after.get("boxes") or []]
    values = whole + "".join(squash(b.get("value")) for b in seen)
    for sort in ("text", "editor", "password", "tick"):
        mine = [b for b in before.get("boxes") or [] if _sort(b) == sort and b.get("type") not in ("unseen", "file")]
        for box, now in _pairs(mine, [b for b in seen if _sort(b) == sort]):
            was = bool(box.get("checked")) if sort in ("tick", "password") else bool(str(box.get("value") or "").strip())
            if now is None and not was or now is not None and same(box, now):
                continue
            if sort == "password":
                out.append(f"{_name(box)} (a password: only the owner types it)" if was else f"{_name(box)} (was empty)")
            elif sort == "tick" and not was:
                (radios if box.get("type") == "radio" else out).append(f"{_name(box)} (was not ticked)")
            else:
                out.append(_name(box) if was else f"{_name(box)} (was empty)")
    if radios and not any(b.get("type") == "radio" and b.get("checked") for b in before.get("boxes") or []):
        out += radios  # else the one that was chosen is named already
    chosen = Counter(_plain(b.get("label")) for b in seen if b.get("type") == "chosen")
    for box in before.get("boxes") or []:
        kind, value = box.get("type"), squash(box.get("value"))
        if kind == "chosen" and not chosen[_plain(box.get("label"))]:
            out.append(f"{box.get('label')} (was chosen)")
        elif kind == "file" and value not in values:
            out.append(f"{_name(box)} (a file)")
        elif kind == "unseen" and value not in values:
            out.append(f"{_name(box)} (it doesn't show now)")
    was, now = urlsplit(str(before.get("url") or "")), urlsplit(str(after.get("url") or ""))
    if (was.netloc, was.path) != (now.netloc, now.path):
        out.append(f"the page itself (it opened at {now.netloc}{now.path} instead)")
    return out + _gone(before.get("lines") or [], after)


def _plain(text) -> str:
    return squash(re.sub(r"^\s*(?:[•◦▪‣]|\d+\.)\s+", "", str(text)))  # without a list's bullet or number


def _gone(lines: list[str], after: dict) -> list[str]:
    """The text that shows less often than it did: what a list drawn by the page itself has chosen, the step of a
    form with several."""
    if after.get("cut"):  # too long a page to say
        return []
    runs = [_plain(r) for r in after.get("runs") or []]
    short, whole = Counter(runs), "".join(runs)
    was = Counter(squash(x) for x in lines)
    gone = set()
    for text in sorted(was, key=len, reverse=True):  # the longest first: what was inside a line that is gone is named once
        if not re.search(r"\w", text):
            continue
        if len(text) < 4:
            missing = short[text] < was[text]
        else:
            missing = whole.count(text) < sum(x.count(text) * n for x, n in was.items() if x not in gone)
        if missing:
            gone.add(text)
    if len(gone) > SHOWN and len(gone) * 2 > len(was):
        return ["most of the page's text (it looks like another page or an earlier step now)"]
    return [f'the text "{x[:60]}"' for x in dict.fromkeys(lines) if squash(x) in gone][:SHOWN]
