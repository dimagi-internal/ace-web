"""Keeps `.canopy/product-areas.yaml` from rotting.

Every `code` glob matches a file, every `routes` prefix is served (an API route
by a Ninja path, a page route by the SPA router or a Django URL), every `events`
key is an audit source the report can count, every `mcp_tools` entry names a
real tool, and every API path and MCP tool is claimed by some area, so a new
route cannot land without an area.
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest
import yaml
from django.conf import settings

from apps.analytics import manifest
from apps.analytics.usage import AUDIT_SOURCES

ROOT = Path(settings.BASE_DIR)
RAW = yaml.safe_load((ROOT / ".canopy" / "product-areas.yaml").read_text())
AREAS = RAW["areas"]

#: API paths that are no product area: probes and this report itself.
UNCLAIMED_API = {"/api/health", "/api/_auth_smoke/", "/api/analytics/area-usage"}
#: SPA pages that are no product area: the home page and the workspace index.
UNCLAIMED_PAGES = {"/", "/w/*"}


def _segments(path: str) -> list[str]:
    return [p for p in path.split("/") if p]


def _openapi():
    from apps.api.api import api

    return api.get_openapi_schema()


def _api_paths() -> list[list[str]]:
    return [["*" if s.startswith("{") else s for s in _segments(p)] for p in _openapi()["paths"]]


def _mcp_tools() -> set[str]:
    return {op["operationId"] for item in _openapi()["paths"].values() for op in item.values()
            if isinstance(op, dict) and op.get("x-mcp-expose")}


def _spa_pages() -> list[tuple[list[str], bool]]:
    """(segments, is_redirect) for every SPA route in frontend/src/router.tsx.

    Relative paths nested under `w/:workspaceSlug` sit deeper (12+ spaces) than
    the user-level ones under `/` (8), which is how the nesting is read.
    """
    src = (ROOT / "frontend" / "src" / "router.tsx").read_text()
    pages = []
    for line in src.splitlines():
        m = re.search(r'path:\s*"([^"]*)"', line)
        if not m:
            continue
        raw = m.group(1)
        segs = ["*" if s.startswith(":") else s for s in _segments(raw)]
        indent = len(line) - len(line.lstrip())
        if not raw.startswith("/") and segs[:2] != ["w", "*"] and indent >= 12:
            segs = ["w", "*", *segs]
        pages.append((segs, "REDIRECT" in line))
    return pages


def _prefixes(route: list[str], path: list[str]) -> bool:
    return len(path) >= len(route) and all(r == "*" and p == "*" or r == p
                                           for r, p in zip(route, path, strict=False))


def test_manifest_parses():
    m = manifest.load()
    assert m.product == "ace-web"
    assert 5 <= len(m.areas) <= 20


@pytest.mark.parametrize("area", AREAS, ids=lambda a: a["key"])
def test_area_has_the_required_fields(area):
    for field in ("key", "name", "description", "code", "routes"):
        assert area.get(field), f"{area.get('key')}: `{field}` is empty"


@pytest.mark.parametrize(("key", "pattern"),
                         [(a["key"], g) for a in AREAS for g in a["code"]])
def test_every_code_glob_matches_a_file(key, pattern):
    assert any(p.is_file() for p in ROOT.glob(pattern)), f"{key}: {pattern} matches no file"


@pytest.mark.parametrize(("key", "doc"),
                         [(a["key"], d) for a in AREAS for d in a.get("docs") or []])
def test_every_doc_exists(key, doc):
    assert (ROOT / doc).is_file(), f"{key}: {doc} does not exist"


@pytest.mark.parametrize(("key", "route"),
                         [(a["key"], r) for a in AREAS for r in a["routes"]])
def test_every_route_is_served(key, route):
    segs = _segments(route)
    if segs[0] == "api":
        assert any(_prefixes(segs, p) for p in _api_paths()), \
            f"{key}: no API path starts with {route}"
        return
    if any(_prefixes(segs, p) for p, _ in _spa_pages()):
        return
    from config.urls import urlpatterns

    served = [str(p.pattern) for p in urlpatterns if getattr(p, "name", "") not in ("spa", "home")]
    head = "/".join(segs)
    assert any(s.lstrip("^").startswith(head) for s in served), \
        f"{key}: neither the SPA router nor a Django URL serves {route}"


def test_every_event_is_a_known_audit_source():
    claimed = [e for a in AREAS for e in a.get("events") or []]
    assert set(claimed) <= set(AUDIT_SOURCES), set(claimed) - set(AUDIT_SOURCES)
    assert set(AUDIT_SOURCES) <= set(claimed), \
        f"audit sources no area claims: {set(AUDIT_SOURCES) - set(claimed)}"


def test_every_mcp_tool_pattern_names_a_tool_and_every_tool_is_claimed():
    tools = _mcp_tools()
    patterns = [(a["key"], t) for a in AREAS for t in a.get("mcp_tools") or []]
    for key, pattern in patterns:
        assert fnmatch.filter(tools, pattern), f"{key}: {pattern} names no MCP tool"
    unclaimed = {t for t in tools
                 if not any(fnmatch.fnmatch(t, p) for _, p in patterns)} - {
        "apps_analytics_api_get_area_usage"}
    assert not unclaimed, f"MCP tools no area claims: {sorted(unclaimed)}"


def test_every_api_path_is_claimed_by_an_area():
    unclaimed = []
    for path in _openapi()["paths"]:
        if path in UNCLAIMED_API:
            continue
        concrete = "/" + "/".join("x" if s.startswith("{") else s for s in _segments(path))
        if manifest.area_for_path(concrete) is None:
            unclaimed.append(path)
    assert not unclaimed, f"API paths no area claims (add them to a `routes`): {unclaimed}"


def test_every_page_is_claimed_by_an_area():
    unclaimed = []
    for segs, redirect in _spa_pages():
        page = "/" + "/".join(segs)
        if redirect or page in UNCLAIMED_PAGES or segs[:1] == ["w"] and len(segs) == 2:
            continue
        if manifest.area_for_path("/" + "/".join("x" if s == "*" else s for s in segs)) is None:
            unclaimed.append(page)
    assert not unclaimed, f"SPA pages no area claims: {unclaimed}"


def test_most_specific_route_wins():
    assert manifest.area_for_path("/api/w/ws/opps/o/runs/r") == "opp-workbench"
    assert manifest.area_for_path("/api/w/ws/opps/o/runs/r/clone") == "clone-release"
    assert manifest.area_for_path("/api/w/ws/opps/o/compare") == "run-review"
    assert manifest.area_for_path("/api/opps/public/ws/o/runs/r/summary") == "public-summary"
    assert manifest.area_for_path("/api/opps/public/simulations/t") == "simulations"
    assert manifest.area_for_path("/opps/ws/o/runs/r/summary") == "public-summary"
    assert manifest.area_for_path("/opps/o") == "opp-workbench"
    assert manifest.area_for_path("/api/w/ws/sessions/s/cost") == "transcript-ingest"
    assert manifest.area_for_path("/api/w/ws/sessions/s") == "run-launch"
    assert manifest.area_for_path("/auth/cli") == "tokens"
    assert manifest.area_for_path("/auth/login/") == "account"
    assert manifest.area_for_path("/nowhere") is None


def test_script_prefix_is_ignored(settings):
    settings.FORCE_SCRIPT_NAME = "/ace"
    assert manifest.area_for_path("/ace/api/w/ws/videos/programs") == "videos"
    assert manifest.area_for_path("/api/w/ws/videos/programs") == "videos"


@pytest.mark.parametrize("bad", [
    {"product": "p", "areas": [{"key": "Bad Key", "name": "n", "code": ["x"]}]},
    {"product": "p", "areas": [{"key": "a", "name": "n", "code": ["x"], "routes": ["/a/"]},
                               {"key": "b", "name": "n", "code": ["x"], "routes": ["/a"]}]},
    {"product": "p", "areas": [{"key": "a", "name": "n", "code": ["x"], "events": ["e"]},
                               {"key": "b", "name": "n", "code": ["x"], "events": ["e"]}]},
])
def test_parse_rejects_malformed_manifests(bad):
    with pytest.raises(ValueError):
        manifest.parse(bad)


def test_unmapped_prefix_carries_no_identifier():
    assert manifest.unmapped_prefix("/api/wp-admin/x") == "/api/*/"
    assert manifest.unmapped_prefix("/api/opps/x") == "/api/opps/"
    assert manifest.unmapped_prefix("/invite2/abc123token") == "/*/"
    assert manifest.unmapped_prefix("/someone@example.org/") == "/*/"
    assert manifest.unmapped_prefix("/") == "/"
