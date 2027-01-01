"""ace-web's own clock for continuing runs whose turn ended with phases left.

ace-web has no worker, so the check (``run_continue.continue_ended_runs``) needs
something to start it. The ASGI lifespan (``config/asgi.py``) runs ``running()``,
one loop that sweeps each workspace in ``ACE_RUN_CONTINUE_WORKSPACES`` every
``ACE_RUN_CONTINUE_SECONDS``. Either one empty turns the loop off, which is the
default outside production.

- **Once per interval, however many tasks there are** (two during a deploy): a
  sweep first takes a shared cache key. With the cache down, each task sweeps on
  its own clock; the row lock in ``run_continue`` still allows one continue.
- **Off the request path.** A sweep runs in a worker thread of its own, with its
  database connection closed before and after, like any request.
- **Never fatal.** A sweep that fails is logged at ERROR, which production
  reports to canopy, and the next one still runs.

Each sweep also reads the workspace's Drive root (``drive_health.probe``), so a
Drive outage is recorded when nobody has a page open.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import cache

log = logging.getLogger(__name__)

CACHE_KEY = "ace:run-clock:{slug}"
#: The first sweep waits this long, so a new task is serving before it works.
FIRST_DELAY_SECONDS = 60


def _claim(slug: str, every: int) -> bool:
    """Whether this task takes this interval's sweep of the workspace."""
    try:
        # Shorter than the interval, or a tick arriving a moment early skips a turn.
        return bool(cache.add(CACHE_KEY.format(slug=slug), "1", timeout=max(1, every - 30)))
    except Exception as exc:  # noqa: BLE001 — Redis down must not stop runs moving
        log.warning("run clock: the cache is unavailable (%s); sweeping anyway", exc)
        return True


def sweep_workspace(workspace) -> dict:
    """Continue the workspace's ended runs, then check that Drive answers."""
    from apps.canopy import run_continue
    from apps.opps import drive_health

    out = run_continue.continue_ended_runs(workspace)
    drive_health.probe(workspace)
    return out


def tick() -> None:
    """Sweep every configured workspace that is due. Never raises."""
    from apps.workspaces.models import Workspace

    for slug in settings.ACE_RUN_CONTINUE_WORKSPACES:
        try:
            if not _claim(slug, settings.ACE_RUN_CONTINUE_SECONDS):
                continue
            out = sweep_workspace(Workspace.objects.get(slug=slug))
            log.info("run clock: %s: %d continued, %d failed, %d left alone", slug,
                     len(out["continued"]), len(out["failed"]), len(out["skipped"]))
        except Exception:  # noqa: BLE001 — one bad sweep must not stop the clock
            log.exception("run clock: the sweep of %s failed", slug)


def _tick_off_request() -> None:
    from django.db import close_old_connections

    close_old_connections()
    try:
        tick()
    finally:
        close_old_connections()


async def _loop(every: int) -> None:
    await asyncio.sleep(min(FIRST_DELAY_SECONDS, every))
    while True:
        try:
            await sync_to_async(_tick_off_request, thread_sensitive=False)()
        except Exception:  # noqa: BLE001 — a database refusing connections, say
            log.exception("run clock: a tick failed")
        await asyncio.sleep(every)


@contextlib.asynccontextmanager
async def running():
    """Run the clock for as long as the context is open (the ASGI lifespan)."""
    every = settings.ACE_RUN_CONTINUE_SECONDS
    if every <= 0 or not settings.ACE_RUN_CONTINUE_WORKSPACES:
        yield
        return
    task = asyncio.create_task(_loop(every), name="run-clock")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
