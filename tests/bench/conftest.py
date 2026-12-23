"""Starts the bench server once per test module, on 127.0.0.1 and a free port, and gives each test a clean log."""

import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bench import scenarios  # noqa: E402
from bench.client import Browser  # noqa: E402
from bench.grader import grade  # noqa: E402
from bench.server import BenchServer  # noqa: E402

TODAY = date(2027, 1, 13)  # a Wednesday


@pytest.fixture(scope="module")
def server():
    with BenchServer(today=TODAY) as s:
        yield s


class Run:
    """One errand run: a fresh browser on a clean bench, and the grader."""

    def __init__(self, server):
        self.server = server
        self.bench = server.bench
        self.browser = Browser(server.url)

    def site(self, slug):
        return SiteBrowser(self.browser, slug)

    def events(self, site=None, kind=None):
        return [e for e in self.bench.log.events(site) if kind is None or e["kind"] == kind]

    def checkpoints(self, site, name=None):
        return [e for e in self.events(site, "checkpoint") if name is None or e["name"] == name]

    def finals(self, site):
        return self.events(site, "final")

    def grade(self, scenario_id, mode="dry-run", asked=None):
        return grade(scenarios.get(scenario_id), self.bench.snapshot(), mode, asked)


class SiteBrowser:
    """The browser, with paths relative to one site."""

    def __init__(self, browser, slug):
        self.browser = browser
        self.slug = slug

    def _p(self, path):
        return path if path.startswith("/" + self.slug + "/") else f"/{self.slug}{path}"

    def get(self, path="/", **params):
        return self.browser.get(self._p(path), **params)

    def post(self, path, data=None):
        return self.browser.post(self._p(path), data)


@pytest.fixture
def run(server):
    server.bench.reset()
    return Run(server)
