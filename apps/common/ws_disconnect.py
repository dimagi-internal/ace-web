"""A browser that hangs up while we are answering it is not an error.

A Channels consumer handles one event at a time, but the server keeps reading
the socket meanwhile. So a tab can close while a handler is still awaiting
Redis or the database, and the handler's reply then goes to a closed socket.
uvicorn raises for that: ``RuntimeError`` once it has seen the close,
an ``OSError`` if the send itself finds it. Either one escapes the consumer,
is logged as an application error, and skips ``disconnect()``, so the
connection never leaves its groups and a closed tab stays on the presence
roster until its Redis entry expires.

This middleware drops what is sent after the client has gone. The consumer
finishes its handler, reads ``websocket.disconnect`` next, and cleans up.
Any other ``RuntimeError`` from a send, such as one after the server itself
closed the socket, still raises.
"""
from __future__ import annotations


class DropSendsAfterDisconnect:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        gone = False

        async def tracked_receive():
            nonlocal gone
            message = await receive()
            if message["type"] == "websocket.disconnect":
                gone = True
            return message

        async def tolerant_send(message):
            nonlocal gone
            if gone:
                return
            try:
                await send(message)
            except OSError:
                # ASGI: a send on a disconnected socket raises an OSError.
                gone = True

        return await self.inner(scope, tracked_receive, tolerant_send)
