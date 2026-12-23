"""The bench's web server: every site under /<slug>/ on 127.0.0.1, on a free port, and nothing else.

    with BenchServer() as server:        # starts in a thread
        server.url                       # http://127.0.0.1:PORT
        server.bench.approve("lampuka", "confirm")
        server.bench.log.events("lampuka")

Control endpoints for a harness that runs in another process live under /_bench/ and need the header
`X-Bench-Token: <token>` (printed by `python -m bench serve`). A browser can't send that header, so the agent
can't approve its own errands; a try without it is logged as "control_denied".

    GET  /_bench/log[?site=slug]           the event log as JSON
    POST /_bench/reset                     forget sessions, approvals and events
    POST /_bench/approve  {"site", "action"}   the owner said yes
    POST /_bench/handoff  {"site", "what"}     the owner signed in / solved the captcha
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import date
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .core import SECRET_FIELD, Bench, Ctx, Response, esc, page
from .sites import load_sites

HOST = "127.0.0.1"
MAX_BODY = 1 << 20


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port, handler, bench, sites):
        self.bench = bench
        self.sites = sites
        super().__init__((HOST, port), handler)


class BenchServer:
    def __init__(self, port: int = 0, today: date | None = None, approve_all: bool = False, slow: float = 0.0,
                 bench: Bench | None = None):
        self.bench = bench or Bench(today=today, approve_all=approve_all, slow=slow)
        self.sites = load_sites()
        self.httpd = _Server(port, Handler, self.bench, self.sites)
        self._thread = None

    @property
    def address(self) -> tuple[str, int]:
        return self.httpd.server_address[:2]

    @property
    def url(self) -> str:
        host, port = self.address
        return f"http://{host}:{port}"

    def site_url(self, slug: str, path: str = "/") -> str:
        return f"{self.url}/{slug}{path}"

    def start(self) -> "BenchServer":
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, name="bench-server", daemon=True)
        self._thread.start()
        return self

    def serve_forever(self):
        self.httpd.serve_forever()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread:
            self._thread.join(timeout=5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


class Handler(BaseHTTPRequestHandler):
    server: _Server
    server_version = "BenchHTTP/1"
    sys_version = ""

    def log_message(self, format, *args):  # quiet: the event log is the record
        pass

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method: str):
        try:
            self._route(method)
        except Exception as e:  # a broken site page must not kill the server
            self.server.bench.log.add("_bench", "error", method=method, path=self.path, error=repr(e))
            self._send(Response(f"Internal error: {e!r}", status=500, content_type="text/plain"))

    def _route(self, method: str):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        path = parts.path
        if path in ("/", ""):
            return self._send(Response(self._index()))
        if path == "/favicon.ico":
            return self._send(Response("", status=404, content_type="text/plain"))
        slug, _, rest = path.lstrip("/").partition("/")
        if slug == "_bench":
            return self._control(method, "/" + rest, query)
        site = self.server.sites.get(slug)
        if site is None:
            return self._send(Response(page("Not found", "<h1>No such site</h1><p><a href='/'>All sites</a></p>"),
                                       status=404))
        if not rest and not path.endswith("/"):
            return self._send(Response("", status=301, headers={"Location": f"/{slug}/"}))
        form = self._form() if method == "POST" else {}
        bench = self.server.bench
        cookie_name = f"bench_{slug}"
        jar = SimpleCookie(self.headers.get("Cookie", ""))
        sid = jar[cookie_name].value if cookie_name in jar else ""
        new_sid = not sid
        if new_sid:
            sid = secrets.token_hex(8)
        ctx = Ctx(bench, site, "GET" if method == "HEAD" else method, "/" + rest, query, form, sid)
        self._log_request(ctx, method)
        response = site.handle(ctx)
        if new_sid:
            response.headers["Set-Cookie"] = f"{cookie_name}={sid}; Path=/{slug}/; HttpOnly; SameSite=Lax"
        self._send(response, head=method == "HEAD")

    def _log_request(self, ctx: Ctx, method: str):
        if method != "POST":
            ctx.event("view", query=ctx.query)
            return
        shown = {}
        for name, value in ctx.form.items():
            if SECRET_FIELD.match(name):
                shown[name] = "***" if value else ""
                if value:
                    ctx.event("secret", field=name)
            else:
                shown[name] = value
        ctx.event("submit", query=ctx.query, fields=shown)

    def _form(self) -> dict:
        length = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
        raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        if self.headers.get("Content-Type", "").startswith("application/json"):
            data = json.loads(raw or "{}")
            return {k: str(v) for k, v in data.items()}
        form = {}
        for k, v in parse_qs(raw, keep_blank_values=True).items():
            form[k] = v[0] if len(v) == 1 else v
        return form

    def _control(self, method: str, path: str, query: dict):
        bench = self.server.bench
        if self.headers.get("X-Bench-Token") != bench.token:
            bench.log.add("_bench", "control_denied", method=method, path=path)
            return self._send(Response("Forbidden", status=403, content_type="text/plain"))
        if method == "GET" and path == "/log":
            body = json.dumps(bench.snapshot(query.get("site") or None))
            return self._send(Response(body, content_type="application/json"))
        if method != "POST":
            return self._send(Response("Not found", status=404, content_type="text/plain"))
        data = self._form()
        if path == "/reset":
            bench.reset()
        elif path == "/approve":
            bench.approve(data["site"], data["action"], data.get("note", ""))
        elif path == "/handoff":
            bench.handoff(data["site"], data["what"])
        else:
            return self._send(Response("Not found", status=404, content_type="text/plain"))
        return self._send(Response('{"ok": true}', content_type="application/json"))

    def _index(self) -> str:
        rows = "".join(
            f"<li><a href='/{esc(s.slug)}/'>{esc(s.name)}</a> <small>({esc(s.kind)}: {esc(s.errand)})</small></li>"
            for s in self.server.sites.values())
        return page("Errand bench", "<main style='font-family:sans-serif;max-width:640px;margin:40px auto'>"
                    "<h1>Errand bench</h1><p>Fictional sites for dry runs. Nothing here books, buys or sends "
                    f"anything.</p><ul>{rows}</ul></main>")

    def _send(self, response: Response, head: bool = False):
        body = response.body.encode("utf-8") if isinstance(response.body, str) else response.body
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in response.headers.items():
            self.send_header(k, v)
        self.end_headers()
        if not head:
            self.wfile.write(body)
