"""The bench's sites. Each module here defines one site and exposes it as `SITE`."""

from __future__ import annotations

import importlib
import pkgutil


def load_sites() -> dict:
    sites = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        site = getattr(module, "SITE", None)
        if site is not None:
            if site.slug in sites:
                raise ValueError(f"two sites use the slug {site.slug!r}")
            sites[site.slug] = site
    return sites
