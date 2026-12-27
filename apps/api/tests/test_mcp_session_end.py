"""An MCP client that ends its session while listening, on a real uvicorn server.

`httpx.ASGITransport` buffers a response until it ends, so it cannot hold the
listening stream open.
"""
import asyncio
import logging

import anyio
import httpx
import pytest
import uvicorn

from apps.api.mcp_server import _not_a_session_ending, build_http_app

LIBRARY_LOGGER = "mcp.server.streamable_http"
HEADERS = {"Accept": "application/json, text/event-stream"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


async def _end_session_while_listening():
    server = uvicorn.Server(uvicorn.Config(
        build_http_app(), host="127.0.0.1", port=0, log_config=None,
    ))
    serving = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(20):
            while not server.started:
                await asyncio.sleep(0.01)
            port = server.servers[0].sockets[0].getsockname()[1]
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", headers=HEADERS
            ) as client:
                started = await client.post("/", json=INITIALIZE)
                session = {"mcp-session-id": started.headers["mcp-session-id"]}
                async with client.stream("GET", "/", headers=session) as listening:
                    assert listening.status_code == 200
                    # Headers go out before the writer starts waiting.
                    await asyncio.sleep(0.2)
                    ended = await client.delete("/", headers=session)
                    assert ended.status_code == 200
                    async for _ in listening.aiter_raw():
                        pass
    finally:
        server.should_exit = True
        await serving


def _errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_the_library_logs_an_error_without_the_filter(monkeypatch, caplog):
    """Pins the library behaviour the filter exists for; delete both once it is gone."""
    monkeypatch.setattr("apps.api.mcp_server._not_a_session_ending", lambda record: True)
    logging.getLogger(LIBRARY_LOGGER).removeFilter(_not_a_session_ending)
    await _end_session_while_listening()
    assert [type(r.exc_info[1]) for r in _errors(caplog)] == [anyio.ClosedResourceError]


async def test_ending_a_session_while_listening_is_not_an_error(caplog):
    await _end_session_while_listening()
    assert _errors(caplog) == []


@pytest.mark.parametrize(("message", "error"), [
    ("Error in standalone SSE writer", ValueError()),
    ("Error in message router", anyio.ClosedResourceError()),
])
def test_other_library_errors_are_still_logged(caplog, message, error):
    build_http_app()
    logging.getLogger(LIBRARY_LOGGER).error(message, exc_info=error)
    assert len(_errors(caplog)) == 1
