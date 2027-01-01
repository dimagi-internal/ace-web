"""apps.canopy.run_clock — ace-web continues its own ended runs on a clock."""

import asyncio
import logging
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings

from apps.canopy import run_clock
from apps.workspaces.models import Workspace

EMPTY = {"continued": [], "skipped": [], "failed": []}


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def swept(monkeypatch):
    """Two workspaces exist; the slugs actually swept, and Drive-probed, in order."""
    user = get_user_model().objects.create_user(email="clock@example.org")
    for slug in ("one", "two"):
        Workspace.objects.create(slug=slug, display_name=slug, created_by=user,
                                 drive_root_folder_id=f"root-{slug}")
    seen = {"runs": [], "drive": []}
    monkeypatch.setattr("apps.canopy.run_continue.continue_ended_runs",
                        lambda ws: seen["runs"].append(ws.slug) or EMPTY)
    monkeypatch.setattr("apps.opps.drive_health.probe",
                        lambda ws: seen["drive"].append(ws.slug))
    return seen


@pytest.mark.django_db
@override_settings(ACE_RUN_CONTINUE_WORKSPACES=["one"])
def test_sweeps_only_the_named_workspace_once_per_interval(swept):
    run_clock.tick()
    run_clock.tick()  # a second task, in the same interval
    assert swept == {"runs": ["one"], "drive": ["one"]}


@pytest.mark.django_db
@override_settings(ACE_RUN_CONTINUE_WORKSPACES=["gone", "one"])
def test_a_failing_sweep_is_reported_and_does_not_stop_the_next(swept, caplog):
    run_clock.tick()
    assert swept["runs"] == ["one"]
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        "run clock: the sweep of gone failed"]


@pytest.mark.django_db
@override_settings(ACE_RUN_CONTINUE_WORKSPACES=["one"])
def test_sweeps_when_the_cache_is_down(swept, monkeypatch):
    def down(*a, **k):
        raise ConnectionError("redis")

    monkeypatch.setattr(run_clock.cache, "add", down)
    run_clock.tick()
    assert swept["runs"] == ["one"]


def _ticks_while_running(monkeypatch, *, fail_first=False):
    ticks = []

    def tick():
        ticks.append(1)
        if fail_first and len(ticks) == 1:
            raise RuntimeError("database")

    monkeypatch.setattr(run_clock, "_tick_off_request", tick)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(run_clock.asyncio, "sleep", lambda s: real_sleep(0.001))

    async def go():
        async with run_clock.running():
            for _ in range(500):
                if len(ticks) >= 3:
                    break
                await real_sleep(0.002)
        names = [t.get_name() for t in asyncio.all_tasks()]
        return len(ticks), names

    return asyncio.run(go())


@override_settings(ACE_RUN_CONTINUE_WORKSPACES=["one"], ACE_RUN_CONTINUE_SECONDS=600)
@pytest.mark.parametrize("fail_first", [False, True])
def test_keeps_ticking_until_the_server_stops(monkeypatch, fail_first):
    ticks, left = _ticks_while_running(monkeypatch, fail_first=fail_first)
    assert ticks >= 3
    assert "run-clock" not in left


@pytest.mark.parametrize("off", [
    {"ACE_RUN_CONTINUE_WORKSPACES": [], "ACE_RUN_CONTINUE_SECONDS": 600},
    {"ACE_RUN_CONTINUE_WORKSPACES": ["one"], "ACE_RUN_CONTINUE_SECONDS": 0},
])
def test_off_without_a_workspace_or_an_interval(monkeypatch, off):
    with override_settings(**off):
        assert _ticks_while_running(monkeypatch)[0] == 0


def test_the_server_runs_the_clock(monkeypatch):
    """config.asgi's lifespan starts it: a clock nothing starts moves no run."""
    import contextlib

    from config import asgi

    state = []

    @contextlib.asynccontextmanager
    async def fake():
        state.append("on")
        yield
        state.append("off")

    @contextlib.asynccontextmanager
    async def no_mcp(app):
        yield

    monkeypatch.setattr(asgi.run_clock, "running", fake)
    monkeypatch.setattr(asgi, "_mcp_app", SimpleNamespace(lifespan=no_mcp))

    async def go():
        async with asgi._composed_lifespan(None):
            assert state == ["on"]

    asyncio.run(go())
    assert state == ["on", "off"]
