"""The product-area manifest (`.canopy/product-areas.yaml`), loaded once.

One source of truth: the request recorder (`middleware.py`) and the weekly
report (`usage.py`) both map through this module, so an area exists in the
analytics exactly when it exists in the manifest.

A route is a path prefix as Django sees it (`request.path_info`, after the
`/ace` script prefix), compared segment by segment; `*` stands for exactly one
segment. The most specific route wins: most segments, then fewest `*`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from django.conf import settings

MANIFEST_PATH = Path(settings.BASE_DIR) / ".canopy" / "product-areas.yaml"

_KEY_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@dataclass(frozen=True)
class Route:
    area: str
    pattern: str
    segments: tuple[str, ...]

    @property
    def rank(self) -> tuple[int, int]:
        return (len(self.segments), -sum(1 for s in self.segments if s == "*"))

    def matches(self, parts: list[str]) -> bool:
        if len(parts) < len(self.segments):
            return False
        return all(p == "*" or p == part for p, part in zip(self.segments, parts, strict=False))


@dataclass(frozen=True)
class Manifest:
    product: str
    name: str
    areas: tuple[dict, ...]
    routes: tuple[Route, ...]  # most specific first
    events: dict[str, str]  # event key -> area key

    @property
    def area_keys(self) -> tuple[str, ...]:
        return tuple(a["key"] for a in self.areas)


def _split(path: str) -> list[str]:
    return [p for p in path.split("/") if p]


def parse(raw: dict) -> Manifest:
    """Validate and index a manifest document. Raises ValueError when malformed."""
    if not isinstance(raw, dict) or not raw.get("product") or not raw.get("areas"):
        raise ValueError("manifest needs `product` and `areas`")
    areas: list[dict] = []
    routes: list[Route] = []
    events: dict[str, str] = {}
    seen_routes: dict[str, str] = {}
    for area in raw["areas"]:
        key = area.get("key", "")
        if not _KEY_RE.match(key):
            raise ValueError(f"area key {key!r} is not kebab-case")
        if key in {a["key"] for a in areas}:
            raise ValueError(f"area key {key!r} is duplicated")
        if not area.get("name") or not area.get("code"):
            raise ValueError(f"area {key!r} needs `name` and `code`")
        for pattern in area.get("routes") or []:
            if not pattern.startswith("/"):
                raise ValueError(f"route {pattern!r} of {key!r} must start with /")
            norm = "/" + "/".join(_split(pattern))
            if norm in seen_routes:
                raise ValueError(
                    f"route {pattern!r} is claimed by {seen_routes[norm]!r} and {key!r}")
            seen_routes[norm] = key
            routes.append(Route(area=key, pattern=pattern, segments=tuple(_split(pattern))))
        for event in area.get("events") or []:
            if event in events:
                raise ValueError(f"event {event!r} is claimed by {events[event]!r} and {key!r}")
            events[event] = key
        areas.append(area)
    routes.sort(key=lambda r: r.rank, reverse=True)
    return Manifest(product=raw["product"], name=raw.get("name", raw["product"]),
                    areas=tuple(areas), routes=tuple(routes), events=events)


@lru_cache(maxsize=1)
def load() -> Manifest:
    with MANIFEST_PATH.open() as fh:
        return parse(yaml.safe_load(fh))


def strip_script_prefix(path: str) -> str:
    prefix = (getattr(settings, "FORCE_SCRIPT_NAME", None) or "").rstrip("/")
    if prefix and (path == prefix or path.startswith(prefix + "/")):
        return path[len(prefix):] or "/"
    return path


def area_for_path(path: str, manifest: Manifest | None = None) -> str | None:
    """The area whose most specific route prefixes `path`, or None."""
    manifest = manifest or load()
    parts = _split(strip_script_prefix(path))
    for route in manifest.routes:
        if route.matches(parts):
            return route.area
    return None


#: Path words that are no identifier, besides those the manifest's routes and the
#: API's own paths already name.
_FIXED_WORDS = frozenset({"api", "admin", "static", "assets", "favicon.ico", "robots.txt",
                          ".well-known"})


@lru_cache(maxsize=1)
def known_words() -> frozenset[str]:
    """Every fixed path word ace-web serves: route literals, API path literals."""
    words = set(_FIXED_WORDS)
    for route in load().routes:
        words.update(s for s in route.segments if s != "*")
    try:
        from apps.api.api import api

        for path in api.get_openapi_schema()["paths"]:
            words.update(s for s in _split(path) if not s.startswith("{"))
    except Exception:  # pragma: no cover - the schema is optional here
        pass
    return frozenset(words)


def unmapped_prefix(path: str) -> str:
    """A coarse, identifier-free prefix for a path no area claims.

    Keeps at most the first two segments (`/api/<name>/`), and only words
    ace-web itself serves (`known_words`); anything else (a slug, an id, a
    token, a scanner's guess) becomes `*`, so `unmapped.top_prefixes` cannot
    carry an identifier.
    """
    parts = _split(strip_script_prefix(path))
    if not parts:
        return "/"
    keep = 2 if parts[0] == "api" else 1
    words = known_words()
    return "/" + "/".join(p if p in words else "*" for p in parts[:keep]) + "/"
