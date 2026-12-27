"""The post-deploy probe (scripts/qa/labs_probe.py): a deploy that broke nothing passes.

Playwright is an optional extra, so these drive the probe's own functions with stand-ins for a page.
"""
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/qa/labs_probe.py"


class Timeout(Exception):
    pass


@pytest.fixture
def probe(monkeypatch, tmp_path):
    api = ModuleType("playwright.sync_api")
    api.Page, api.sync_playwright, api.TimeoutError = object, None, Timeout
    monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    spec = importlib.util.spec_from_file_location("labs_probe", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "labs_probe", module)  # dataclasses look the module up
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "REPO", tmp_path)
    monkeypatch.setattr(module, "OUT", tmp_path)
    return module


class FakePage:
    """A page whose requests failed as `failures` says; the browser logs an error for each."""

    def __init__(self, failures=(), timeouts=0):
        self.failures, self.timeouts, self.heard, self.visits = failures, timeouts, {}, 0

    def on(self, event, heard):
        self.heard[event] = heard

    def goto(self, url, **_):
        self.visits += 1
        if self.timeouts:
            self.timeouts -= 1
            raise Timeout("Timeout 30000ms exceeded")
        for status, path in self.failures:
            url = f"https://site.test/ace{path}"
            self.heard["response"](
                SimpleNamespace(status=status, url=url, request=SimpleNamespace(method="GET")))
            self.heard["console"](SimpleNamespace(
                type="error", location={"url": url},
                text=f"Failed to load resource: the server responded with a status of {status} ()"))
        return SimpleNamespace(status=200)

    def locator(self, name):
        return SimpleNamespace(inner_text=lambda: "A page", count=lambda: 0)

    def wait_for_timeout(self, ms):
        pass

    evaluate = wait_for_timeout

    def screenshot(self, **_):
        pass

    def close(self):
        pass


def _visit(probe, page, **kwargs):
    return probe.visit(SimpleNamespace(new_page=lambda: page), "a", "/a", **kwargs)


def test_the_signed_out_page_may_be_told_it_is_signed_out(probe):
    me = (401, "/api/auth/me")
    assert _visit(probe, FakePage([me]), expected=probe.SIGNED_OUT).verdict == "ok"
    # Only that one answer, and only there: a signed-in page that gets it is still broken.
    assert _visit(probe, FakePage([me])).verdict == "broken"
    for other in ((500, "/api/auth/me"), (401, "/api/opps/public/w/a")):
        found = _visit(probe, FakePage([me, other]), expected=probe.SIGNED_OUT)
        assert found.verdict == "broken"
        assert [b["status"] for b in found.bad_responses] == [other[0]]


def test_one_timeout_is_tried_again_and_a_second_is_reported(probe):
    slow = FakePage(timeouts=1)
    assert (_visit(probe, slow).verdict, slow.visits) == ("ok", 2)
    dead = FakePage(timeouts=5)
    assert (_visit(probe, dead).verdict, dead.visits) == ("fatal", 2)


def test_an_api_read_that_times_out_is_reported_not_a_crash(probe):
    calls = []

    def get(url):
        calls.append(url)
        raise Timeout("Request timed out")

    ctx = SimpleNamespace(request=SimpleNamespace(get=get))
    answer = probe.api_get(ctx, "/api/w/x/opps")
    assert answer.status == 0 and len(calls) == 2
    assert probe.UNREAD == ["/api/w/x/opps"]


def test_a_run_opens_a_sample_of_the_opps_unless_told_otherwise(probe):
    opps = [f"opp-{n}" for n in range(60)]
    assert probe.sample(opps, "") == opps[: probe.OPP_SAMPLE]
    assert probe.sample(opps, "2") == opps[:2]
    assert probe.sample(opps, "all") == opps
