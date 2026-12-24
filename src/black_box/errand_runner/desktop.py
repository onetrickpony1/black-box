"""The errand runner's own desktop: a headless KWin with its own Xwayland, and Firefox on it.

Nothing here ever touches the owner's session. KWin runs with `--virtual` (it draws into memory, no screen) on a
Wayland socket of its own, under a D-Bus of its own (`dbus-run-session`), and starts a rootless Xwayland on a new
X display. Firefox runs there under X11 with the dedicated profile, in kiosk mode (one full-screen window, no address
bar), with Marionette on 127.0.0.1 so the page under the cursor can be read before a click. The mouse and keyboard
are `xdotool` with DISPLAY set to that display alone, and before any input `check_private` makes sure the X server
on that display is the one our KWin started.

Screenshots are one ffmpeg frame (or ImageMagick's `import`, much slower) of the Firefox window, with any dropdown lists Firefox draws as separate windows laid on
top, saved as small JPEGs.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from .form import FORM_JS, lost
from .guard import CAPTCHA_FRAMES

WIDTH, HEIGHT = 1024, 768
JPEG_QUALITY = 70
START_TIMEOUT = 40.0
FRAMES = 6  # frames within frames looked into: what is deeper counts as something that can't be read
PATIENCE = 12.0  # for a page that shows but never finishes loading (a picture or a script that hangs)

PREFS = {
    "marionette.port": 0,  # a free port, written to MarionetteActivePort in the profile; 127.0.0.1 only
    "browser.shell.checkDefaultBrowser": False,
    "places.history.enabled": False,  # the errand's own folder says where it went; the browser keeps no list
    "browser.startup.homepage_override.mstone": "ignore",
    "browser.aboutwelcome.enabled": False,
    "browser.sessionstore.resume_from_crash": False,
    "browser.startup.page": 0,  # and PLAIN_PREFS for a browser that opens where it was
    "dom.disable_beforeunload": True,  # no "leave this page?" when it is closed to be opened again
    "browser.tabs.warnOnClose": False,
    "browser.warnOnQuit": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.enabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "app.update.auto": False,
    "signon.rememberSignons": False,  # sign-ins live in cookies; passwords are never saved here
    "signon.autofillForms": False,
    "browser.formfill.enable": False,  # nor what was typed in a form that was sent
    "dom.payments.defaults.saveCreditCard": False,
    "extensions.formautofill.creditCards.enabled": False,
    "extensions.formautofill.addresses.enabled": False,
    "browser.download.useDownloadDir": True,
    "browser.download.always_ask_before_handling_new_types": False,
    "browser.translations.automaticallyPopup": False,
    "widget.use-xdg-desktop-portal.file-picker": 0,
    "media.autoplay.default": 5,
    "dom.webnotifications.enabled": False,
    "geo.enabled": False,
    "font.size.inflation.minTwips": 0,
    "mousewheel.default.delta_multiplier_y": 33,  # a third of a normal wheel notch, so a finger can scroll finely
}
# a browser opened again without remote control, with the page and what was filled in as they were
PLAIN_PREFS = {"browser.startup.page": 3, "browser.sessionstore.resume_from_crash": True}
NOTCHES = 3  # of those to a normal one
# a test run against the bench: everything but 127.0.0.1 goes to a port where nothing listens
OFFLINE_PREFS = {
    "network.proxy.type": 1,
    "network.proxy.http": "127.0.0.1",
    "network.proxy.http_port": 9,
    "network.proxy.ssl": "127.0.0.1",
    "network.proxy.ssl_port": 9,
    "network.proxy.socks": "127.0.0.1",
    "network.proxy.socks_port": 9,
    "network.proxy.share_proxy_settings": False,
    "network.proxy.no_proxies_on": "127.0.0.1",
    "network.proxy.allow_hijacking_localhost": False,
    "network.dns.disablePrefetch": True,
    "network.prefetch-next": False,
    "network.captive-portal-service.enabled": False,
    "network.connectivity-service.enabled": False,
    "browser.safebrowsing.malware.enabled": False,
    "browser.safebrowsing.phishing.enabled": False,
    "browser.safebrowsing.downloads.enabled": False,
    "app.update.enabled": False,
    "extensions.update.enabled": False,
    "services.settings.server": "http://127.0.0.1:9/",
    "browser.newtabpage.enabled": False,
    "browser.region.network.url": "",
    "messaging-system.rsexperimentloader.enabled": False,
    "app.normandy.enabled": False,
    "browser.search.update": False,
}


class DesktopError(RuntimeError):
    pass


class NotPrivate(DesktopError):
    """The display isn't the runner's own: no input may go there."""


# ---------------------------------------------------------------------------------------------- Marionette

class MarionetteError(RuntimeError):
    def __init__(self, error: str, message: str = ""):
        super().__init__(f"{error}: {message}")
        self.error = error
        self.message = message


def _dialog(exc: MarionetteError) -> bool:
    """Whether a script couldn't run because an alert or confirm dialog is open."""
    return "alert" in exc.error or "prompt" in exc.error


class Marionette:
    """A minimal client for Firefox's Marionette protocol (length-prefixed JSON over TCP on 127.0.0.1)."""

    def __init__(self, port: int, timeout: float = 30.0):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.file = self.sock.makefile("rb")
        self.id = 0
        hello = self._read()
        if hello.get("applicationType") != "gecko":
            raise DesktopError("that port isn't Firefox's Marionette")

    def _read(self):
        size = b""
        while (c := self.file.read(1)) != b":":
            if not c:
                raise DesktopError("Firefox closed the Marionette connection")
            size += c
        return json.loads(self.file.read(int(size)))

    def call(self, name: str, params: dict | None = None):
        self.id += 1
        data = json.dumps([0, self.id, name, params or {}]).encode()
        self.sock.sendall(str(len(data)).encode() + b":" + data)
        while True:
            msg = self._read()
            if isinstance(msg, list) and len(msg) == 4 and msg[0] == 1 and msg[1] == self.id:
                break
        _, _, error, result = msg
        if error:
            raise MarionetteError(error.get("error", "error"), error.get("message", ""))
        return result.get("value") if isinstance(result, dict) and "value" in result else result

    def start(self, page_load_ms: int = 20000) -> None:
        self.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {
            "unhandledPromptBehavior": "ignore", "pageLoadStrategy": "normal",
            "timeouts": {"pageLoad": page_load_ms, "script": 8000}}}})

    def script(self, js: str, *args, sandbox: str = "black-box"):
        """Runs a script on the page, but not in the page's own world: there it could change the built-in functions the
        script calls, and with them the answer. The sandbox "system" also sees into closed shadow roots."""
        return self.call("WebDriver:ExecuteScript", {"script": js, "args": list(args), "sandbox": sandbox})

    def close(self) -> None:
        try:
            self.call("WebDriver:DeleteSession")
        except Exception:  # noqa: BLE001 - closing anyway
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# What is at a point on the screen, or has the focus, described for guard.py. Runs in the "system" sandbox: the page can't
# change what it calls, nor keep a button from it in a closed shadow root.
PROBE_JS = r"""
const [sx, sy, mode] = arguments;
function txt(s, n) { return (s || '').replace(/\s+/g, ' ').trim().slice(0, n || 200); }
// a component's own part of the page; not the ones Firefox itself has inside a date box or a video
function shadow(e) { return /^(INPUT|SELECT|TEXTAREA|VIDEO|AUDIO|DETAILS|MARQUEE)$/.test(e.tagName) ? null : e.openOrClosedShadowRoot; }
function up(e) { return e.openOrClosedAssignedSlot || e.parentElement || (e.getRootNode().nodeType === 11 ? e.getRootNode().host : null); }
// what shows on it: also the words innerText leaves out, in a component's slots and shadow roots, and a picture's
function shown(e) {
  const out = [txt(e.innerText)];
  let left = 400;
  function add(s) { s = txt(s); if (s && !out.some(o => o.includes(s))) out.push(s); }
  function look(k, apart) {
    if (k.nodeType === 3) return add(k.data);
    if (k.nodeType !== 1 || --left < 0 || /^(STYLE|SCRIPT|TEMPLATE|LINK)$/.test(k.tagName)) return;
    if (apart) add(k.innerText);
    if (k.tagName === 'IMG') add(k.alt);
    if (k.tagName === 'SLOT') for (const n of k.assignedNodes({flatten: true})) look(n, true);
    if (shadow(k)) for (const n of shadow(k).childNodes) look(n, true);
    for (const c of k.children) if (left > 0) look(c, false);
  }
  look(e, false);
  return txt(out.join(' '), 300);
}
function clickable(el) {
  for (let e = el; e && e.nodeType === 1; e = up(e)) {
    const t = e.tagName.toLowerCase();
    if (['a','button','input','select','textarea','label','summary','option'].includes(t)) return e;
    const r = e.getAttribute('role');
    if (r && /^(button|link|checkbox|radio|menuitem|option|tab|switch)$/.test(r)) return e;
    if (e.hasAttribute('onclick') || e.isContentEditable) return e;
  }
  for (let e = el; e && e.nodeType === 1; e = up(e)) {
    try { if (e.ownerDocument.defaultView.getComputedStyle(e).cursor === 'pointer') return e; } catch (x) {}
  }
  return el;
}
function labelText(e) {
  if (e.labels && e.labels.length) return txt(e.labels[0].innerText);
  const by = e.getAttribute && e.getAttribute('aria-labelledby');
  if (by) { const l = e.ownerDocument.getElementById(by); if (l) return txt(l.innerText); }
  return '';
}
// a human check's box: its frame can be where the page can't see it (a closed shadow root)
function check(e) {
  const box = e && e.closest && e.closest('.cf-turnstile,.g-recaptcha,.h-captcha,[data-sitekey]');
  return !!box && !['BUTTON','INPUT','FORM','BODY'].includes(box.tagName);
}
// the boxes one writes a word or a number in
function line(e) { return e.tagName === 'INPUT' && ['text','search','tel','number','password'].includes(e.type); }
// where a box stands in a row of small ones that each take one character of a code: [2, 6]
function place(e) {
  let row = [e];
  for (let p = up(e), i = 0; p && i < 6 && row.length < 3; p = up(p), i++) {
    row = [...p.querySelectorAll('input')].filter(c => line(c) && c.getBoundingClientRect().width > 0);
  }
  if (row.length < 4 || row.length > 10 || !row.includes(e)) return null;
  // without a limit of one character they have to be alike: on one line, as wide, and named the same but for a number.
  // The boxes of a date or an address aren't
  const at = c => c.getBoundingClientRect(), called = c => (c.name || c.id).replace(/\d+/g, '');
  const alike = c => (c.maxLength < 0 || c.maxLength > 9) && at(c).width <= 120 && Math.abs(at(c).width - at(e).width) < 3 &&
    Math.abs(at(c).top - at(e).top) < 3 && called(c) === called(e);
  return row.every(c => c.maxLength === 1) || row.every(alike) ? [row.indexOf(e) + 1, row.length] : null;
}
// the words around a box, from as near as there are some
function around(e) {
  let said = '';
  for (let p = up(e), i = 0; p && i < 9 && said.length < 40; p = up(p), i++) said = txt(p.innerText, 400) || said;
  return said;
}
function submits(e) { return e.type === 'submit' || (e.tagName === 'INPUT' && e.type === 'image'); }
// where a form goes when `by` sends it. From the attributes: f.action is a box named "action" where a form has one
function sent(f, by) {
  const own = n => by && submits(by) && by.getAttribute('form' + n), action = own('action') || f.getAttribute('action');
  return {action: action ? new URL(action, f.baseURI).href : f.ownerDocument.URL,
          method: (own('method') || f.getAttribute('method') || 'get').toLowerCase()};
}
// what Return in the box e presses: the form's first button, wherever on the page that stands. Without one the browser sends
// a form with a single text box by itself
function pressed(e, all) {
  const first = all.find(submits);
  if (first) return {...info(first, false), form: sent(e.form, first)};
  const lines = all.filter(c => ['text','search','url','tel','email','password'].includes(c.type));
  if (lines.length !== 1 || lines[0] !== e) return null;
  return {kind: 'element', tag: 'button', type: 'submit', submit: true, implied: true, form: sent(e.form, null)};
}
function info(e, withForm) {
  if (!e || e.nodeType !== 1) return {kind: 'none'};
  if (check(e)) return {kind: 'iframe', src: 'captcha', url: location.href};
  let t = e.tagName.toLowerCase();
  if (t === 'label' && e.control) { e = e.control; t = e.tagName.toLowerCase(); }
  const type = (t === 'input' || t === 'button') ? (e.type || '').toLowerCase() : '';
  const href = t === 'a' ? (e.getAttribute('href') || '') : '';
  const out = {
    kind: 'element', tag: t, type: type, role: e.getAttribute('role') || '',
    text: t === 'select' ? txt(e.options[e.selectedIndex] ? e.options[e.selectedIndex].text : '') : shown(e),
    value: (t === 'button' || (t === 'input' && ['submit','button','image','reset'].includes(type))) ? txt((type === 'image' && e.alt) || e.value, 80) : '',
    aria: txt(e.getAttribute('aria-label') || '', 120), title: txt(e.getAttribute('title') || '', 120),
    name: e.getAttribute('name') || '', id: e.id || '', placeholder: e.getAttribute('placeholder') || '',
    autocomplete: e.getAttribute('autocomplete') || '', label: labelText(e),
    href: t === 'a' ? e.href : '', link: t === 'a' && !!href && !href.trim().startsWith('#') && !/^javascript:/i.test(e.href),
    checked: ('checked' in e && (type === 'checkbox' || type === 'radio')) ? e.checked : (e.getAttribute('aria-checked') === 'true'),
    disabled: !!e.disabled || e.getAttribute('aria-disabled') === 'true',
    editable: !!e.isContentEditable,
    submit: (t === 'button' || t === 'input') && submits(e),
    url: e.ownerDocument.location.href,
  };
  if (line(e)) Object.assign(out, {around: around(e), place: place(e), filled: !!e.value});
  if (e.form && withForm) {
    // also those outside the form, tied to it by their `form` attribute
    const all = [...e.getRootNode().querySelectorAll('button, input')].filter(c => c.form === e.form);
    const ticked = all.filter(c => c.type === 'checkbox' && c.checked)
      .map(c => labelText(c) || txt(c.getAttribute('aria-label')) || c.name);
    out.form = {...sent(e.form, e), ticked: ticked, default: pressed(e, all)};
  }
  return out;
}
// a frame, or an <object> or <embed> with a page in it
function holds(e) { return /^I?FRAME$/.test(e.tagName) || (/^(OBJECT|EMBED)$/.test(e.tagName) && !!e.browsingContext); }
// for Desktop._look, which runs this again inside it. `own` when it is a page of this site itself
function framed(e, at) {
  const page = e.contentDocument;
  return {kind: 'iframe', src: String(e.src || e.data || ''), url: location.href, frame: e, at: at,
          own: !!page && page.nodePrincipal.equals(document.nodePrincipal)};
}
// where a point is in a frame, in parts of its width and height, also when the page has it turned or drawn bigger. null when
// that can't be told
function inside(e, x, y) {
  const q = e.getBoxQuads({box: 'content'})[0];
  if (!q || Math.abs(q.p1.x + q.p3.x - q.p2.x - q.p4.x) + Math.abs(q.p1.y + q.p3.y - q.p2.y - q.p4.y) > 1) return null;
  const a = [q.p2.x - q.p1.x, q.p2.y - q.p1.y], b = [q.p4.x - q.p1.x, q.p4.y - q.p1.y], d = a[0] * b[1] - a[1] * b[0];
  x -= q.p1.x; y -= q.p1.y;
  return Math.abs(d) < 1 ? null : [(x * b[1] - y * b[0]) / d, (a[0] * y - a[1] * x) / d];
}
let el;
if (mode === 'focus') {
  el = document.activeElement;
  while (el && shadow(el) && shadow(el).activeElement) el = shadow(el).activeElement;
  if (!el || ((el === document.body || el === document.documentElement) && !el.isContentEditable)) return {kind: 'none', url: location.href};
  return holds(el) ? framed(el, null) : info(el, true);
}
const dpr = window.devicePixelRatio || 1;
let x = mode === 'inside' ? sx * innerWidth : sx / dpr - window.mozInnerScreenX;
let y = mode === 'inside' ? sy * innerHeight : sy / dpr - window.mozInnerScreenY;
if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) return {kind: 'none', url: location.href};
el = document.elementFromPoint(x, y);
while (el && shadow(el)) { const inner = shadow(el).elementFromPoint(x, y); if (!inner || inner === el) break; el = inner; }
if (el && holds(el)) {
  const at = inside(el, x, y);
  return at && (Math.min(...at) < 0 || Math.max(...at) > 1) ? {kind: 'none', url: location.href} : framed(el, at);  // or its border
}
return info(clickable(el), true);
"""

TEXT_JS = r"""
const t = (document.body ? document.body.innerText : '').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n');
return {url: location.href, title: document.title, text: t.slice(0, arguments[0])};
"""

# Where a finger does something other than click or scroll, in screen pixels. Runs in the page. Frames of other sites
# can't be looked into, so a captcha is known by its frame or by the box it was put in.
MAP_JS = r"""
const dpr = window.devicePixelRatio || 1, out = {url: location.href, edit: [], drag: [], captcha: [], focus: -1};
const NOT_TEXT = ['checkbox','radio','button','submit','reset','image','file','hidden','range','color'];
const CAPTCHA = /captcha|challenges\.cloudflare|turnstile|arkoselabs|funcaptcha/i;
let active = document.activeElement;
function look(doc, dx, dy) {
  const win = doc.defaultView;
  function rect(e) {
    const r = e.getBoundingClientRect();
    if (r.width < 6 || r.height < 6 || r.bottom < 0 || r.right < 0 || r.top > win.innerHeight || r.left > win.innerWidth) return null;
    if (e.checkVisibility && !e.checkVisibility({visibilityProperty: true})) return null;
    return [r.left + dx, r.top + dy, r.width, r.height].map(v => Math.round(v * dpr));
  }
  for (const e of doc.querySelectorAll('input,textarea,[contenteditable=""],[contenteditable=true],[role=textbox]')) {
    const type = (e.type || '').toLowerCase();
    if (NOT_TEXT.includes(type) || e.disabled || e.readOnly || out.edit.length > 80) continue;
    const r = rect(e);
    if (!r) continue;
    if (e === active) out.focus = out.edit.length;
    out.edit.push({r: r, type: type, mode: e.inputMode || '', ac: e.autocomplete || ''});
  }
  for (const e of doc.querySelectorAll('input[type=range],[role=slider],[draggable=true],canvas,[class*=slider i],[class*=puzzle i]')) {
    const r = rect(e);
    if (r && r[2] * r[3] < innerWidth * innerHeight * dpr * dpr / 3 && out.drag.length < 40) out.drag.push(r);
  }
  for (const e of doc.querySelectorAll('.cf-turnstile,.g-recaptcha,.h-captcha,[data-sitekey]')) {
    const r = rect(e);
    if (r && r[3] >= 20 && !['BUTTON','FORM','BODY'].includes(e.tagName)) out.captcha.push(r);
  }
  for (const f of doc.querySelectorAll('iframe,frame')) {
    const r = rect(f);
    if (!r) continue;
    if (CAPTCHA.test(f.src) && r[3] >= 20) { out.captcha.push(r); continue; }
    let inner = null; try { inner = f.contentDocument; } catch (x) {}
    if (!inner) continue;
    if (f === active) active = inner.activeElement;
    const b = f.getBoundingClientRect();
    look(inner, dx + b.left + f.clientLeft, dy + b.top + f.clientTop);
  }
}
look(document, window.mozInnerScreenX, window.mozInnerScreenY);
return out;
"""


# The well-known human checks: Cloudflare's (on a form, or as a page before the page), reCAPTCHA, hCaptcha, Arkose. Some
# keep their frame where the page can't see it, so their scripts and answer boxes count too.
CHECK_JS = r"""
const OF = ['challenges.cloudflare.com', '/cdn-cgi/challenge-platform/', 'recaptcha', 'hcaptcha.com', 'arkoselabs', 'funcaptcha',
            'captcha-delivery.com'];
return !!document.querySelector('.cf-turnstile, .g-recaptcha, .h-captcha, [name=cf-turnstile-response], [id^=cf-chl-], ' +
  OF.map(s => `script[src*="${s}"], iframe[src*="${s}"]`).join(', '));
"""

# The answer a check that has passed leaves in the page's form.
PASSED_JS = r"""
const all = [...document.querySelectorAll('[name=cf-turnstile-response], [name=g-recaptcha-response], [name=h-captcha-response]')];
return all.length > 0 && all.every(e => e.value);
"""

# ---------------------------------------------------------------------------------------------- processes

def _proc_table() -> dict[int, tuple[int, list[str]]]:
    """pid -> (parent pid, command line) for this user's processes."""
    out = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            args = (entry / "cmdline").read_bytes().split(b"\0")
            stat = (entry / "stat").read_text()
        except OSError:
            continue
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
        out[int(entry.name)] = (ppid, [a.decode("utf-8", "replace") for a in args if a])
    return out


def _x_servers(table: dict[int, tuple[int, list[str]]]) -> dict[str, list[int]]:
    """X display (":3") -> the pids of the Xwayland or Xorg processes that serve it."""
    found: dict[str, list[int]] = {}
    for pid, (_, args) in table.items():
        if args and os.path.basename(args[0]) in ("Xwayland", "Xorg", "X", "Xvfb", "Xvnc"):
            for a in args[1:]:
                if re.fullmatch(r":\d+", a):
                    found.setdefault(a, []).append(pid)
    return found


def _runs(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.waitpid(pid, os.WNOHANG)  # a child of ours that has ended stays as a zombie until this
    except OSError:
        pass
    try:
        return (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def _drop_session(profile: Path) -> None:
    """The open pages and what was typed in them, which Firefox keeps for opening them again, and what earlier
    versions let it remember of sent forms."""
    for path in (*profile.glob("sessionstore.jsonlz4*"), *profile.glob("sessionCheckpoints.json*"),
                 *profile.glob("formhistory.sqlite*")):
        path.unlink(missing_ok=True)
    shutil.rmtree(profile / "sessionstore-backups", ignore_errors=True)


def _kill_group(pid: int | None, wait: float = 5.0) -> None:
    if not pid:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        end = time.monotonic() + wait
        while time.monotonic() < end:
            _runs(pid)  # so a child of ours doesn't linger as a zombie
            try:
                os.killpg(pid, 0)
            except (ProcessLookupError, PermissionError):
                return
            time.sleep(0.1)


def _base_env() -> dict[str, str]:
    """A clean environment: nothing that points at the owner's desktop (no DISPLAY, WAYLAND_DISPLAY, XAUTHORITY or
    their D-Bus)."""
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "XDG_RUNTIME_DIR")
           if k in os.environ}
    env["PATH"] = os.environ.get("PATH", "/usr/bin:/bin")
    env.setdefault("LANG", "C.UTF-8")
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return env


def write_prefs(profile: Path, offline: bool, downloads: Path | None = None, owner: bool = False,
                plain: bool = False) -> None:
    """The profile's user.js (black-box's own file there, rewritten at each start)."""
    prefs = dict(PREFS)
    if plain:
        prefs.update(PLAIN_PREFS)
    if owner:  # on their own screen, with their own mouse
        prefs["mousewheel.default.delta_multiplier_y"] = 100
    if offline:
        prefs.update(OFFLINE_PREFS)
    if downloads:
        prefs["browser.download.dir"] = str(downloads)
        prefs["browser.download.folderList"] = 2
    lines = [f"user_pref({json.dumps(k)}, {json.dumps(v)});" for k, v in prefs.items()]
    (profile / "user.js").write_text("// written by black-box's errand runner at each start\n" + "\n".join(lines)
                                     + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------------------------- the desktop

class Desktop:
    """The runner's display and browser. `start` makes them; `attach` uses ones another process made (the tools
    server attaches to what the errand's supervisor started), from the dict `info` returns."""

    def __init__(self, width: int = WIDTH, height: int = HEIGHT):
        self.width, self.height = width, height
        self.display = ""
        self.socket = ""
        self.kwin_pid: int | None = None  # dbus-run-session, leader of the KWin process group
        self.firefox_pid: int | None = None
        self.profile: Path | None = None
        self.port = 0
        self.forbidden: list[str] = []
        self.runtime: Path | None = None
        self._mn: Marionette | None = None
        self._deep = False  # whether it was last pointed at a frame, not at the page itself
        self._private_at = 0.0
        self.offline, self.downloads = False, None
        self.page = ""  # where it was when it let go of the browser
        self.a11y = ""  # the address of its accessibility bus, once it has let go of the browser (let_go)
        self.bus_pid: int | None = None
        self._reader = None
        self._before: dict | None = None  # the form as it was when it let go of the browser

    # starting and stopping

    def start(self, profile: Path, url: str = "about:blank", offline: bool = False,
              downloads: Path | None = None) -> dict:
        for tool in ("kwin_wayland", "Xwayland", "dbus-run-session", "xdotool", "import", "firefox"):
            if not shutil.which(tool):
                raise DesktopError(f"{tool} isn't installed, so errands can't run on this computer")
        # the owner's own displays, recorded before anything starts: input never goes to these
        before = _x_servers(_proc_table())
        self.forbidden = sorted({d for d in (os.environ.get("DISPLAY", ""),) if d} | set(before))
        self.runtime = Path(tempfile.mkdtemp(prefix="black-box-errand-"))
        os.chmod(self.runtime, 0o700)
        self.socket = f"black-box-errand-{os.getpid()}-{self.runtime.name[-8:]}"
        env_file = self.runtime / "env"
        script = self.runtime / "session.sh"
        script.write_text(f"#!/bin/sh\nenv > {env_file}.tmp && mv {env_file}.tmp {env_file}\nexec sleep 86400\n",
                          encoding="utf-8")
        script.chmod(0o700)
        # settings of its own: the owner's stay as they are (KWin saves its screen layout), and xdotool may work this
        # display without the question KWin otherwise asks first
        settings = self.runtime / "config"
        settings.mkdir()
        (settings / "kwinrc").write_text("[Xwayland]\nXwaylandEisNoPromptApps=xdotool\n", encoding="utf-8")
        log = open(self.runtime / "kwin.log", "wb")  # noqa: SIM115 - lives as long as KWin
        # what its D-Bus starts (an accessibility bus among them) keeps its sockets in the errand's own folder, never
        # beside the owner's
        # without a lock screen: it would come on after five idle minutes (an errand waiting for the owner), or from the
        # start while the computer is locked, and then take what the errand types as tries at the owner's password
        proc = subprocess.Popen(
            ["env", f"XDG_RUNTIME_DIR={self.runtime}", "dbus-run-session", "--", "env",
             f"XDG_RUNTIME_DIR={_base_env()['XDG_RUNTIME_DIR']}", "kwin_wayland", "--virtual", "--no-lockscreen", "--xwayland",
             "--socket", self.socket, "--width", str(self.width), "--height", str(self.height), str(script)],
            env={**_base_env(), "XDG_CONFIG_HOME": str(settings)}, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True, cwd=self.runtime)
        self.kwin_pid = proc.pid
        try:
            env = self._wait_env(env_file, proc)
            self.display = env.get("DISPLAY", "")
            if not re.fullmatch(r":\d+", self.display):
                raise DesktopError(f"KWin gave no X display (got {self.display!r})")
            self._wait_x()
            if self._reused(before):
                self.forbidden.remove(self.display)
            self.check_private()
            self._start_firefox(profile, env, url, offline, downloads)
        except BaseException:
            self.stop()
            raise
        return self.info()

    def _wait_env(self, env_file: Path, proc: subprocess.Popen) -> dict[str, str]:
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            if env_file.exists():
                return dict(line.split("=", 1) for line in env_file.read_text().splitlines() if "=" in line)
            if proc.poll() is not None:
                tail = (self.runtime / "kwin.log").read_text(errors="replace")[-400:] if self.runtime else ""
                raise DesktopError(f"the headless KWin didn't start: {tail.strip()}")
            time.sleep(0.2)
        raise DesktopError("the headless KWin took too long to start")

    def _reused(self, before: dict[str, list[int]]) -> bool:
        """Whether our display has the number of one that has ended since (another errand's): KWin takes the first free
        one. Never for the owner's, and `check_private` still makes sure that our own KWin serves it."""
        now = _x_servers(_proc_table()).get(self.display, [])
        return (self.display in self.forbidden and self.display != os.environ.get("DISPLAY") and bool(now)
                and not set(now) & set(before.get(self.display, [])))

    def _wait_x(self) -> None:
        """KWin starts Xwayland when the first X client connects: a read-only query does that."""
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            self._x("xdotool", "getdisplaygeometry", input_=False, timeout=10)
            if _x_servers(_proc_table()).get(self.display):
                return
            time.sleep(0.3)
        raise DesktopError("Xwayland didn't start on the errand display")

    def _start_firefox(self, profile: Path, session_env: dict, url: str, offline: bool,
                       downloads: Path | None) -> None:
        profile.mkdir(parents=True, exist_ok=True)
        os.chmod(profile, 0o700)
        self.profile = profile
        self.offline, self.downloads = offline, downloads
        _drop_session(profile)
        write_prefs(profile, offline, downloads)
        port_file = profile / "MarionetteActivePort"
        port_file.unlink(missing_ok=True)
        env = self._firefox_env(session_env)
        log = open(self.runtime / "firefox.log", "wb")  # noqa: SIM115
        proc = subprocess.Popen(
            ["firefox", "--no-remote", "--new-instance", "--profile", str(profile), "--marionette", "--kiosk",
             "about:blank"],
            env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, cwd=self.runtime)
        self.firefox_pid = proc.pid
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            if port_file.exists() and port_file.read_text().strip().isdigit():
                self.port = int(port_file.read_text().strip())
                break
            if proc.poll() is not None:
                raise DesktopError("Firefox closed as it started (is the errand profile open elsewhere?)")
            time.sleep(0.3)
        else:
            raise DesktopError("Firefox took too long to start")
        mn = self.marionette()
        if url and url != "about:blank":
            try:
                mn.call("WebDriver:Navigate", {"url": url})
            except MarionetteError:
                pass  # a slow first page: the screenshot shows how far it got
        self.release()

    def _firefox_env(self, session_env: dict) -> dict[str, str]:
        env = _base_env()
        env.update({"DISPLAY": self.display, "XDG_RUNTIME_DIR": str(self.runtime), "MOZ_ENABLE_WAYLAND": "0", "GDK_BACKEND": "x11",
                    "MOZ_CRASHREPORTER_DISABLE": "1", "MOZ_DISABLE_AUTO_SAFE_MODE": "1"})
        if session_env.get("DBUS_SESSION_BUS_ADDRESS"):
            env["DBUS_SESSION_BUS_ADDRESS"] = session_env["DBUS_SESSION_BUS_ADDRESS"]  # KWin's own bus
        return env

    # letting go of the browser, for a human check

    @property
    def plain(self) -> bool:
        """Whether the browser is an ordinary one now, which no program controls remotely (a11y.py)."""
        return bool(self.a11y)

    def let_go(self) -> list[str]:
        """Closes Firefox and opens it again as an ordinary one, without remote control, on the page where it was and
        with the form as it was filled in (Firefox restores both itself). From here on the page is read through the
        accessibility interface, and there is no going back. Returns what didn't come back as it was (form.lost).
        Raises DesktopError; when `plain` is still False after that, the browser is as it was."""
        from . import a11y

        if self.plain:
            return []
        if a11y.missing():
            raise DesktopError(f"{a11y.missing()} isn't installed")
        self.check_private()
        here = self.url()
        if not here.startswith(("http://", "https://")):
            raise DesktopError("no page is open")
        first, began = self._form_before(), time.monotonic()
        session_env = dict(line.split("=", 1) for line in (self.runtime / "env").read_text().splitlines()
                           if "=" in line)
        address = f"unix:path={self.runtime}/a11y"
        env = {**self._firefox_env(session_env), "AT_SPI_BUS_ADDRESS": address, "GNOME_ACCESSIBILITY": "1"}
        self.bus_pid = a11y.start_bus(address, env, self.runtime)
        self._note_let_go(address)
        end = time.monotonic() + 5
        while not (self.runtime / "a11y").exists():
            if time.monotonic() > end:
                _kill_group(self.bus_pid)
                self.bus_pid = None
                raise DesktopError("the accessibility bus didn't start")
            time.sleep(0.05)
        time.sleep(max(0.0, began + 1.1 - time.monotonic()))
        before = self._form_before() or first
        if first and before:  # not text that changes by itself, such as a clock
            before["lines"] = [x for x in before["lines"] if x in first["lines"]]
        self._before = before
        self._quit()
        self.a11y, self.port, self.page = address, 0, here
        (self.profile / "MarionetteActivePort").unlink(missing_ok=True)
        self._note_let_go(address)
        write_prefs(self.profile, self.offline, self.downloads, plain=True)
        saved = (self.profile / "sessionstore.jsonlz4").exists()
        log = open(self.runtime / "firefox.log", "ab")  # noqa: SIM115
        self.firefox_pid = subprocess.Popen(
            ["firefox", "--no-remote", "--new-instance", "--profile", str(self.profile), "--kiosk"]
            + ([] if saved else [here]),
            env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, cwd=self.runtime).pid
        self._note_let_go(address)
        began, seen, tries = time.monotonic(), 0.0, 0
        while time.monotonic() < began + START_TIMEOUT:
            time.sleep(0.4)
            tries += 1
            # hangs when asked before Firefox is there, so not for long at first; a big page needs longer
            state = self._read("state", timeout=min(1.0 + tries / 4, 6.0), tries=1) or {}
            if not str(state.get("url", "")).startswith(("http://", "https://")):
                continue
            seen = seen or time.monotonic()
            if not state.get("busy") or (time.monotonic() - seen > PATIENCE and (self.form() or {}).get("runs")):
                return self._came_back(before)
        raise DesktopError("the page didn't open again")

    def _form_before(self) -> dict | None:
        """What the page shows and what is filled in, read through Marionette (form.py)."""
        try:
            return self._page(lambda mn: mn.script(FORM_JS)) or None
        except (MarionetteError, OSError, DesktopError):
            return None

    def _came_back(self, before: dict | None) -> list[str]:
        """What isn't as it was, once the page stands still: some pages build their form, and empty it, a moment
        after they load."""
        began, last = time.monotonic(), None
        while True:
            time.sleep(0.8)
            now = self.form()
            waited = time.monotonic() - began
            if before and before.get("lines") and now and not now.get("runs") and waited < 25:
                continue  # still blank: a slow site can look loaded before its page has come
            gone = lost(before, now)
            if waited > 10 or (now is not None and gone == last and waited > 2.4):
                return gone
            last = gone if now is not None else None

    def differs(self) -> list[str]:
        """What on the page isn't as it was before let_go, looked at again: some pages empty their form many seconds
        after they load. [] when it is another page by now."""
        now = self.form() if self.plain and self._before else None
        if not now or now.get("url") != self._before["url"]:
            return []
        gone = lost(self._before, now)
        return [] if any(g.startswith("most of the page") for g in gone) else gone

    def _note_let_go(self, address: str) -> None:
        """What letting go has started so far, for `stop`: the process doing it may be ended half-way, and then the
        supervisor never hears of the new browser, its bus and the form it saved in the profile."""
        note = self.runtime / "let-go.json"
        note.with_suffix(".tmp").write_text(json.dumps({"firefox_pid": self.firefox_pid, "bus_pid": self.bus_pid,
                                                        "a11y": address}), encoding="utf-8")
        note.with_suffix(".tmp").replace(note)

    def _quit(self) -> None:
        """Closes Firefox the ordinary way, so it saves where it was. One that won't close is ended."""
        try:
            self.marionette().call("Marionette:Quit", {"flags": ["eAttemptQuit"]})
        except (MarionetteError, DesktopError, OSError):
            pass
        self._mn = None  # its connection went with it
        end = time.monotonic() + 15
        while time.monotonic() < end:
            if not _runs(self.firefox_pid):
                return
            time.sleep(0.1)
        _kill_group(self.firefox_pid)

    def _read(self, what: str, **more):
        """Asks the accessibility reader (a11y.py). None when the page can't be read."""
        from .a11y import Reader

        if self._reader is None:
            env = _base_env()
            env.update({"DISPLAY": self.display, "AT_SPI_BUS_ADDRESS": self.a11y,
                        "XDG_RUNTIME_DIR": str(self.runtime)})
            self._reader = Reader(env)
        return self._reader.ask(what, **more)

    def form(self) -> dict | None:
        """What an ordinary browser's page shows and the boxes on it (a11y_reader.form)."""
        return self._read("form")

    def human_check(self) -> bool:
        """Whether the page has one of the well-known human checks, which look for a program behind the browser."""
        if self.plain:
            return bool((self.touch_map() or {}).get("captcha"))
        try:
            return bool(self._page(lambda mn: mn.script(CHECK_JS)))
        except (MarionetteError, OSError, DesktopError):
            return False

    def check_passed(self, patience: float = 0.0) -> bool:
        """Whether the page's human check says it has passed. One that has just loaded is still looking at the browser:
        it gets `patience` seconds to say so or to show its box."""
        end = time.monotonic() + patience
        while True:
            if self.plain:
                said = (self._read("check") or {}).get("state")
            else:
                try:
                    said = "passed" if self._page(lambda mn: mn.script(PASSED_JS)) else ""
                except (MarionetteError, OSError, DesktopError):
                    said = ""
            if said or time.monotonic() >= end:
                return said == "passed"
            time.sleep(0.5)

    def adopt(self, info: dict) -> None:
        """Takes over what another process changed: the tools server let go of the browser, and the supervisor closes
        it."""
        self.release()
        self.firefox_pid, self.port = info.get("firefox_pid"), int(info.get("port") or 0)
        self.a11y, self.bus_pid = str(info.get("a11y") or ""), info.get("bus_pid")
        self.page = str(info.get("page") or "")

    def info(self) -> dict:
        return {"display": self.display, "socket": self.socket, "kwin_pid": self.kwin_pid,
                "firefox_pid": self.firefox_pid, "port": self.port, "profile": str(self.profile or ""),
                "forbidden": self.forbidden, "width": self.width, "height": self.height,
                "runtime": str(self.runtime or ""), "offline": self.offline,
                "downloads": str(self.downloads or ""), "a11y": self.a11y, "bus_pid": self.bus_pid,
                "page": self.page}

    @classmethod
    def attach(cls, info: dict) -> Desktop:
        d = cls(int(info.get("width") or WIDTH), int(info.get("height") or HEIGHT))
        d.display, d.socket = info["display"], info["socket"]
        d.kwin_pid, d.firefox_pid, d.port = info["kwin_pid"], info["firefox_pid"], int(info["port"])
        d.profile = Path(info["profile"]) if info.get("profile") else None
        d.forbidden = list(info.get("forbidden") or [])
        d.runtime = Path(info["runtime"]) if info.get("runtime") else None
        d.offline = bool(info.get("offline"))
        d.downloads = Path(info["downloads"]) if info.get("downloads") else None
        d.a11y, d.bus_pid = str(info.get("a11y") or ""), info.get("bus_pid")
        d.page = str(info.get("page") or "")
        return d

    def stop(self) -> None:
        self.release()
        let_go = {}
        if self.runtime:
            try:
                let_go = json.loads((self.runtime / "let-go.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        _kill_group(let_go.get("firefox_pid") or self.firefox_pid)
        _kill_group(let_go.get("bus_pid") or self.bus_pid)
        _kill_group(self.kwin_pid)
        if self.runtime and self.runtime.exists():
            shutil.rmtree(self.runtime, ignore_errors=True)
        if self.profile:
            (self.profile / "MarionetteActivePort").unlink(missing_ok=True)
            if self.plain or let_go:
                _drop_session(self.profile)

    # the check before any input

    def check_private(self) -> None:
        """Raises NotPrivate unless the display is served by an Xwayland that our own headless KWin started, on
        our own socket, and isn't one of the displays that existed before. Runs before every input."""
        if not re.fullmatch(r":\d+", self.display or ""):
            raise NotPrivate("no display of our own")
        if self.display in self.forbidden or self.display == os.environ.get("DISPLAY"):
            raise NotPrivate(f"{self.display} is the owner's display")
        table = _proc_table()
        servers = _x_servers(table).get(self.display, [])
        if len(servers) != 1:
            raise NotPrivate(f"{self.display} isn't served by exactly one X server")
        kwin = table.get(servers[0], (0, []))[0]  # Xwayland's parent: KWin
        ppid, kargs = table.get(kwin, (0, []))
        ok = (bool(kargs) and os.path.basename(kargs[0]) == "kwin_wayland" and "--virtual" in kargs
              and self.socket in kargs and self.kwin_pid in (kwin, ppid))  # ours, under our dbus-run-session
        if not ok:
            raise NotPrivate(f"{self.display} wasn't started by the errand runner's own headless KWin")
        self._private_at = time.monotonic()

    def _x(self, *args: str, input_: bool = True, timeout: float = 20) -> subprocess.CompletedProcess:
        if input_:
            self.check_private()
        env = _base_env()
        env["DISPLAY"] = self.display
        return subprocess.run(list(args), env=env, capture_output=True, timeout=timeout, check=False)

    # input

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        b = {"left": "1", "middle": "2", "right": "3"}[button]
        args = ["xdotool", "mousemove", "--sync", str(int(x)), str(int(y)), "click"]
        if double:
            args += ["--repeat", "2", "--delay", "80"]
        self._x(*args, b)

    def move(self, x: int, y: int) -> None:
        self._x("xdotool", "mousemove", "--sync", str(int(x)), str(int(y)))

    def hand(self) -> Hand:
        """A pointer that stays open, for the owner's live view: a press, moves and a release as they happen."""
        return Hand(self)

    def type(self, text: str) -> None:
        self._x("xdotool", "type", "--delay", "25", "--", text, timeout=60)

    def key(self, key: str) -> None:
        self._x("xdotool", "key", "--", key)

    def scroll(self, x: int, y: int, down: bool, clicks: int) -> None:
        self._x("xdotool", "mousemove", "--sync", str(int(x)), str(int(y)), "click", "--repeat",
                str(NOTCHES * max(1, min(int(clicks), 15))), "--delay", "13", "5" if down else "4")

    # looking

    def _windows(self) -> list[tuple[int, int, int, int, int]]:
        """Visible windows on the display: (id, x, y, w, h), bottom first."""
        out = self._x("xdotool", "search", "--onlyvisible", "--name", "", "getwindowgeometry", "%@",
                      input_=False).stdout.decode()
        wins, cur = [], None
        for line in out.splitlines():
            line = line.strip()
            if m := re.match(r"Window (\d+)", line):
                cur = [int(m.group(1))]
            elif cur and (m := re.match(r"Position: (-?\d+),(-?\d+)", line)):
                cur += [int(m.group(1)), int(m.group(2))]
            elif cur and len(cur) == 3 and (m := re.match(r"Geometry: (\d+)x(\d+)", line)):
                cur += [int(m.group(1)), int(m.group(2))]
                wins.append(tuple(cur))
                cur = None
        return wins

    def _main_window(self) -> int | None:
        return self.main()[0]

    def main(self) -> tuple[int | None, int, int]:
        """Firefox's biggest window: (id, width, height), or (None, 0, 0)."""
        out = self._x("xdotool", "search", "--onlyvisible", "--class", "firefox", input_=False).stdout.decode()
        ids = [int(i) for i in out.split()]
        best = (None, 0, 0)
        for wid, _, _, w, h in self._windows():
            if wid in ids and w * h > best[1] * best[2]:
                best = (wid, w, h)
        return best

    def popups(self) -> list[tuple[int, int, int, int, int]]:
        """Small windows Firefox draws over the page: dropdown lists and menus."""
        full = self.width * self.height
        return [w for w in self._windows() if w[3] >= 8 and w[4] >= 8 and w[3] * w[4] < 0.9 * full]

    def stream(self, wid: int, w: int, h: int, rate: int = 0) -> subprocess.Popen | None:
        """ffmpeg writing a window's picture to stdout as raw BGR0 frames, `rate` a second, or once when it is 0.
        None without ffmpeg."""
        if not shutil.which("ffmpeg"):
            return None
        env = _base_env()
        env["DISPLAY"] = self.display
        return subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-nostdin", "-probesize", "32", "-analyzeduration", "0", "-fflags",
             "nobuffer", "-f", "x11grab", "-draw_mouse", "0", "-framerate", str(rate or 120), "-video_size", f"{w}x{h}", "-window_id", str(wid), "-i", self.display]
            + ([] if rate else ["-frames:v", "1"]) + ["-pix_fmt", "bgr0", "-f", "rawvideo", "-"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _grab(self, wid: int, w: int = 0, h: int = 0, clear: bool = False):
        """A window's picture; with clear, its see-through parts (a list's shadow and corners) stay see-through."""
        from PIL import Image

        proc = self.stream(wid, w, h) if w and h else None
        if proc:
            try:
                raw = proc.communicate(timeout=10)[0]
            except subprocess.TimeoutExpired:
                proc.kill()
                raw = proc.communicate()[0]
            if len(raw) == w * h * 4:
                return Image.frombuffer("RGBA" if clear else "RGB", (w, h), raw, "raw", "BGRA" if clear else "BGRX",
                                        0, 1).copy()
        out = self._x("import", "-silent", "-window", str(wid), "ppm:-", input_=False)
        if out.returncode or not out.stdout:
            return None
        return Image.open(io.BytesIO(out.stdout)).convert("RGB")

    def screenshot(self, path: Path) -> Path:
        """The screen as the owner would see it, as a JPEG at `path`."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.picture().save(path, "JPEG", quality=JPEG_QUALITY, optimize=True)
        return path

    def picture(self):
        """The screen as the owner would see it, as an image."""
        from PIL import Image

        canvas = Image.new("RGB", (self.width, self.height), (40, 40, 40))
        main, w, h = self.main()
        for _ in range(6):  # Firefox paints a moment after it opens: a blank frame is tried again
            img = self._grab(main, w, h) if main else None
            if img:
                canvas.paste(img, (0, 0))
                if len(img.getcolors(1) or [None, None]) != 1:  # more than one colour: painted
                    break
            time.sleep(0.5)
            if not main:
                main, w, h = self.main()
        for img, x, y in self.popup_pictures():
            canvas.paste(img, (x, y), img if img.mode == "RGBA" else None)
        return canvas

    def popup_pictures(self) -> list[tuple]:
        """(image, x, y) for each dropdown list or menu that is open."""
        at = {(x, y, w, h): wid for wid, x, y, w, h in self.popups()}  # one list is two windows, the same size
        found = [(self._grab(wid, w, h, clear=True), x, y) for (x, y, w, h), wid in at.items()]
        return [p for p in found if p[0]]

    # the page, through Marionette

    def marionette(self) -> Marionette:
        if self._mn is None:
            if not self.port:
                raise DesktopError("Firefox's Marionette port isn't known")
            mn = Marionette(self.port)
            mn.start()
            self._mn, self._deep = mn, False
        return self._mn

    def release(self) -> None:
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        if self._mn is not None:
            self._mn.close()
            self._mn = None

    def _top(self) -> Marionette:
        """Marionette, pointed at the page itself and not at a frame that was looked into."""
        mn = self.marionette()
        if self._deep:
            try:
                mn.call("WebDriver:SwitchToFrame", {})
            except MarionetteError as exc:
                if _dialog(exc):
                    raise
                raise DesktopError("the page couldn't be gone back to from a frame") from exc
            self._deep = False
        return mn

    def _page(self, fn):
        try:
            return fn(self._top())
        except (OSError, DesktopError):
            self.release()  # a broken connection: one fresh try
            return fn(self.marionette())

    def probe(self, x: int, y: int) -> dict | None:
        """What is at (x, y): see guard.py. None when the page can't be read."""
        for wid, wx, wy, w, h in self.popups():
            if wx <= x < wx + w and wy <= y < wy + h:
                return {"kind": "popup"}
        if self.plain:
            for _ in range(3):  # the first look at a page that has just opened can find nothing yet
                got = self._read("probe", x=int(x), y=int(y))
                if got:
                    return got
                time.sleep(0.3)
            return None
        return self._probe(x, y, "point")

    def focus(self) -> dict | None:
        """What has the keyboard focus, described as for a click."""
        return self._read("focus") if self.plain else self._probe(0, 0, "focus")

    @staticmethod
    def _front(mn: Marionette) -> None:
        """Points Marionette at the window or tab in front: it stays with the first one when a page opens another."""
        try:
            if mn.script("return document.hasFocus()"):
                return
        except MarionetteError as exc:
            if exc.error != "no such window":
                raise
        try:
            here = mn.call("WebDriver:GetWindowHandle")
        except MarionetteError:
            here = None  # it was closed
        others = [h for h in mn.call("WebDriver:GetWindowHandles") if h != here]
        for handle in reversed(others):
            mn.call("WebDriver:SwitchToWindow", {"handle": handle, "focus": False})
            if mn.script("return document.hasFocus()"):
                return
        if others and here:
            mn.call("WebDriver:SwitchToWindow", {"handle": here, "focus": False})

    def _look(self, mn: Marionette, x: float, y: float, mode: str, depth: int = 0) -> dict:
        """Runs the probe on the page, and where a frame is there, in that frame too. What is in one of the site's own pages
        is told as if it stood on the page. For another site's it is `inner`: without that the frame couldn't be read, and
        guard.py takes it for anything. A human check isn't looked into."""
        got = mn.script(PROBE_JS, x, y, mode, sandbox="system")
        if not isinstance(got, dict) or got.get("kind") != "iframe":
            return got
        frame, at, own = got.pop("frame", None), got.pop("at", None), got.pop("own", False)
        if not frame or not (at or mode == "focus") or depth >= FRAMES or \
                (not own and CAPTCHA_FRAMES.search(str(got.get("src") or ""))):
            return got
        try:
            self._deep = True
            mn.call("WebDriver:SwitchToFrame", {"element": frame})
            inner = self._look(mn, *(at or (0, 0)), "focus" if mode == "focus" else "inside", depth + 1)
        except MarionetteError as exc:
            if _dialog(exc):
                raise
            return got
        if own and inner:
            return inner
        if isinstance(inner, dict):
            got.update(inner=inner, now=str(inner.get("url") or ""))
        return got

    def _probe(self, x: int, y: int, mode: str) -> dict | None:
        for attempt in range(3):
            try:
                self._page(self._front)
                return self._page(lambda mn: self._look(mn, x, y, mode))
            except MarionetteError as exc:
                if _dialog(exc):
                    text = self.marionette().call("WebDriver:GetAlertText")
                    return {"kind": "dialog", "dialog": str(text or "")}
                time.sleep(0.5 * (attempt + 1))  # navigating: try again shortly
            except (OSError, DesktopError):
                return None
        return None

    def touch_map(self) -> dict | None:
        """Where the page's text boxes, sliders and captchas are on the screen, for the owner's live view."""
        if self.plain:
            return self._read("touch")
        try:
            return self._page(lambda mn: mn.script(MAP_JS))
        except (MarionetteError, OSError, DesktopError):
            return None

    def settle(self, limit: float = 8.0) -> None:
        """Waits for a page the last action opened to load, and for Firefox to paint it."""
        time.sleep(0.35)
        end = time.monotonic() + limit
        while time.monotonic() < end:
            try:
                if self.plain:
                    if (self._read("state") or {"busy": True}).get("busy") is False:
                        break
                elif self._page(lambda mn: self._front(mn) or mn.script("return document.readyState")) == "complete":
                    break
            except (MarionetteError, OSError, DesktopError):
                pass
            time.sleep(0.25)
        time.sleep(0.4)

    def navigate(self, url: str) -> str:
        if self.plain:
            return "this browser isn't controlled by a program any more, so it can't be sent to an address"
        try:
            self._page(lambda mn: mn.call("WebDriver:Navigate", {"url": url}))
        except MarionetteError as exc:
            if exc.error != "timeout":
                return f"the page didn't open ({exc.error})"
            return "the page is still loading"
        return ""

    def url(self) -> str:
        if self.plain:
            return str((self._read("state") or {}).get("url") or "")
        try:
            return str(self._page(lambda mn: mn.call("WebDriver:GetCurrentURL")) or "")
        except (MarionetteError, OSError, DesktopError):
            return ""

    def read_top(self, js: str) -> tuple[str, dict]:
        """The address of the page in front as the browser itself gives it, and what a script reads from that page (never from a
        frame in it). ("", {}) when it can't be read, or went on to another page meanwhile."""
        if self.plain:
            return "", {}

        def read(mn):
            self._front(mn)
            before, got = mn.call("WebDriver:GetCurrentURL"), mn.script(js)
            return (str(before), got) if isinstance(got, dict) and mn.call("WebDriver:GetCurrentURL") == before else ("", {})
        try:
            return self._page(read)
        except (MarionetteError, OSError, DesktopError):
            return "", {}

    def page_text(self, limit: int = 6000) -> dict:
        if self.plain:
            return self._read("text", limit=limit) or {"error": "not readable now"}
        try:
            return self._page(lambda mn: mn.script(TEXT_JS, limit)) or {}
        except MarionetteError as exc:
            return {"error": exc.error}


class Hand:
    """The owner's finger and keyboard on the errand's own display, for the live view: one xdotool that stays open,
    so moves arrive as they happen. It is bound to that display when it opens; `check_private` runs then and again
    before every press, key and scroll."""

    KEYS = frozenset({"Return", "Tab", "BackSpace", "Escape", "Up", "Down", "Left", "Right"})

    def __init__(self, desktop: Desktop):
        desktop.check_private()
        self.desktop = desktop
        env = _base_env()
        env["DISPLAY"] = desktop.display
        self.env = env
        self.held = False
        self.proc = self._open()

    def _open(self) -> subprocess.Popen:
        return subprocess.Popen(["xdotool", "-"], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)

    def _say(self, *lines: str) -> None:
        if self.proc.poll() is not None:  # it ended: without a new one, no touch arrives for the rest of the question
            self.proc.stdin.close()
            self.proc = self._open()
        self.proc.stdin.write(("\n".join(lines) + "\n").encode())
        self.proc.stdin.flush()

    def down(self, x: int, y: int) -> None:
        self.desktop.check_private()
        self._say(f"mousemove {int(x)} {int(y)}")
        time.sleep(0.03)  # the page sees the pointer arrive before the press
        self._say("mousedown 1")
        self.held = True

    def move(self, x: int, y: int) -> None:
        if self.held:
            self._say(f"mousemove {int(x)} {int(y)}")

    def up(self) -> None:
        if self.held:
            self.held = False
            self._say("mouseup 1")

    def tap(self, x: int, y: int) -> None:
        self.down(x, y)
        time.sleep(0.05)
        self.up()

    def wheel(self, x: int, y: int, notches: int) -> None:
        """Down for a positive number of (fine) notches, up for a negative one."""
        n = max(-40, min(int(notches), 40))
        if n and not self.held:
            self.desktop.check_private()
            self._say(f"mousemove {int(x)} {int(y)}", f"click --repeat {abs(n)} --delay 4 {5 if n > 0 else 4}")

    def key(self, key: str, times: int = 1) -> None:
        if key in self.KEYS:
            self.desktop.check_private()
            # waited for: a word the phone corrects comes as BackSpaces and then text, which is typed by another xdotool
            subprocess.run(["xdotool", "key", "--delay", "6", *[key] * max(1, min(int(times), 100))], env=self.env,
                           capture_output=True, timeout=20, check=False)

    def text(self, text: str) -> None:
        """Typed from stdin: on a command line, other programs could read a password."""
        self.desktop.check_private()
        subprocess.run(["xdotool", "type", "--delay", "6", "--file", "-"], env=self.env, input=text.encode(),
                       capture_output=True, timeout=60, check=False)

    def close(self) -> None:
        try:
            self.up()
            self.proc.stdin.close()
            self.proc.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()


def open_for_owner(profile: Path, url: str = "") -> subprocess.Popen:
    """The dedicated browser on the owner's own desktop, for them to sign in to sites by hand. No Marionette and
    no input from black-box: the owner types."""
    profile.mkdir(parents=True, exist_ok=True)
    os.chmod(profile, 0o700)
    write_prefs(profile, offline=False, owner=True)
    (profile / "MarionetteActivePort").unlink(missing_ok=True)
    args = ["firefox", "--no-remote", "--new-instance", "--profile", str(profile)] + ([url] if url else [])
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
