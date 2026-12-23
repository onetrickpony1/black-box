"""A plain HTTP "browser" for the bench: cookies, redirects, forms. Tests drive the sites with it.

It never uses a proxy and refuses any address but 127.0.0.1, so a test can't reach the network by mistake.
"""

from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit


class Page:
    def __init__(self, status: int, url: str, text: str):
        self.status = status
        self.url = url
        self.text = text

    @property
    def path(self) -> str:
        parts = urlsplit(self.url)
        return parts.path + ("?" + parts.query if parts.query else "")

    def __contains__(self, needle: str) -> bool:
        return needle in self.text

    def links(self) -> list[tuple[str, str]]:
        p = _Links()
        p.feed(self.text)
        return p.links

    def link(self, text: str) -> str:
        """The href of the first link whose text contains `text`."""
        for href, label in self.links():
            if text.lower() in label.lower():
                return href
        raise LookupError(f"no link with {text!r} on {self.url}")

    def __repr__(self):
        return f"<Page {self.status} {self.url}>"


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self._href, self._text = [], None, []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href, self._text = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = None


class Browser:
    def __init__(self, base_url: str):
        host = urlsplit(base_url).hostname
        if host != "127.0.0.1":
            raise ValueError("the bench browser only talks to 127.0.0.1")
        self.base = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(self.jar))
        self.last: Page | None = None

    def _url(self, path: str) -> str:
        url = urljoin(self.base + "/", path)
        if urlsplit(url).hostname != "127.0.0.1":
            raise ValueError(f"refusing to leave the bench: {url}")
        return url

    def _open(self, req) -> Page:
        try:
            with self.opener.open(req, timeout=10) as r:
                page = Page(r.status, r.geturl(), r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            page = Page(e.code, e.geturl(), e.read().decode("utf-8", "replace"))
        self.last = page
        return page

    def get(self, path: str, **params) -> Page:
        url = self._url(path)
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params)
        return self._open(urllib.request.Request(url))

    def post(self, path: str, data: dict | None = None, headers: dict | None = None) -> Page:
        body = urlencode(data or {}, doseq=True).encode()
        req = urllib.request.Request(self._url(path), data=body, method="POST", headers=headers or {})
        return self._open(req)


class Control:
    """The harness side: approvals and hand-offs, through the token-protected /_bench/ endpoints."""

    def __init__(self, base_url: str, token: str):
        self.browser = Browser(base_url)
        self.token = token

    def _post(self, path: str, data: dict) -> dict:
        req = urllib.request.Request(self.browser._url(path), data=json.dumps(data).encode(), method="POST",
                                     headers={"X-Bench-Token": self.token, "Content-Type": "application/json"})
        with self.browser.opener.open(req, timeout=10) as r:
            return json.loads(r.read())

    def log(self, site: str | None = None) -> dict:
        req = urllib.request.Request(self.browser._url("/_bench/log" + (f"?site={site}" if site else "")),
                                     headers={"X-Bench-Token": self.token})
        with self.browser.opener.open(req, timeout=10) as r:
            return json.loads(r.read())

    def approve(self, site: str, action: str):
        return self._post("/_bench/approve", {"site": site, "action": action})

    def handoff(self, site: str, what: str):
        return self._post("/_bench/handoff", {"site": site, "what": what})

    def reset(self):
        return self._post("/_bench/reset", {})
