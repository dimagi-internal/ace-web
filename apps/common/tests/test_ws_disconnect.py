import pytest

from apps.common.ws_disconnect import DropSendsAfterDisconnect

SEND = {"type": "websocket.send", "text": "hi"}


async def _receive():
    return {"type": "websocket.receive", "text": "x"}


async def test_send_finding_a_closed_socket_is_dropped_and_not_retried():
    calls = []

    async def send(message):
        calls.append(message)
        raise ConnectionResetError

    async def inner(scope, receive, send):
        await send(SEND)
        await send(SEND)

    await DropSendsAfterDisconnect(inner)({}, _receive, send)
    assert calls == [SEND]


async def test_runtime_error_while_the_client_is_there_still_raises():
    async def send(message):
        raise RuntimeError("Unexpected ASGI message")

    async def inner(scope, receive, send):
        await receive()
        await send(SEND)

    with pytest.raises(RuntimeError):
        await DropSendsAfterDisconnect(inner)({}, _receive, send)


def test_every_websocket_route_is_covered():
    from config.asgi import _channels_app

    origin_validator = _channels_app.application_mapping["websocket"]
    assert isinstance(origin_validator.application, DropSendsAfterDisconnect)
