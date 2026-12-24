"""A tab that closes while its roster is being read, on a real uvicorn server.

`WebsocketCommunicator` accepts sends after a disconnect, so only the real
server shows this failure.
"""
import asyncio
import logging
from types import SimpleNamespace

import pytest
import uvicorn
import websockets

from apps.common.ws_disconnect import DropSendsAfterDisconnect
from apps.presence import consumers

pytestmark = pytest.mark.django_db(transaction=True)


async def _close_tab_during_roster_read(monkeypatch, wrap):
    """Returns the page keys the consumer removed itself from."""
    reading, resume, left = asyncio.Event(), asyncio.Event(), asyncio.Event()
    forgotten = []

    async def roster(page_key):
        reading.set()
        await resume.wait()
        return []

    async def touch(*args, **kwargs):
        pass

    async def forget(page_key, **kwargs):
        forgotten.append(page_key)
        left.set()

    async def allowed(self, workspace):
        return True

    monkeypatch.setattr(consumers.presence_store, "roster", roster)
    monkeypatch.setattr(consumers.presence_store, "touch", touch)
    monkeypatch.setattr(consumers.presence_store, "forget", forget)
    monkeypatch.setattr(consumers, "show_presence_for", lambda user: True)
    monkeypatch.setattr(consumers.PresenceConsumer, "_workspace_allowed", allowed)

    user = SimpleNamespace(is_authenticated=True, id=1, email="m@x.com", display_name="M")
    consumer = wrap(consumers.PresenceConsumer.as_asgi())
    finished, disconnected = asyncio.Event(), asyncio.Event()

    async def app(scope, receive, send):
        async def watched_receive():
            message = await receive()
            if message["type"] == "websocket.disconnect":
                disconnected.set()
            return message

        try:
            await consumer({**scope, "user": user}, watched_receive, send)
        finally:
            finished.set()

    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=0, ws="websockets", lifespan="off", log_config=None,
    ))
    serving = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(10):
            while not server.started:
                await asyncio.sleep(0.01)
            port = server.servers[0].sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}/") as ws:
                await ws.send('{"type": "presence.enter", "page_key": "ace:test-ws:activity"}')
                await reading.wait()
            await disconnected.wait()
            resume.set()
            await finished.wait()
    finally:
        resume.set()
        server.should_exit = True
        await serving
    return forgotten


async def test_uvicorn_raises_without_the_middleware(monkeypatch, caplog):
    """Pins the server behaviour the middleware exists for."""
    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        forgotten = await _close_tab_during_roster_read(monkeypatch, lambda app: app)
    assert [type(r.exc_info[1]) for r in caplog.records if r.exc_info] == [RuntimeError]
    assert forgotten == []


async def test_closed_tab_is_not_an_error_and_leaves_the_roster(monkeypatch, caplog):
    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        forgotten = await _close_tab_during_roster_read(monkeypatch, DropSendsAfterDisconnect)
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    assert forgotten == ["ace:test-ws:activity"]
