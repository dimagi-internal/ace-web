"""ASGI middleware that resolves `scope['user']` from a Django session
cookie on WebSocket handshake.

Channels ships its own `channels.auth.AuthMiddlewareStack` that does
something similar, but it hard-codes `settings.SESSION_COOKIE_NAME`
resolution through Django's session framework, which is fine — we
could use it directly. We define our own thin wrapper for two reasons:

1. Explicit control over the cookie-parsing step. The ace-web AWS
   deployment uses a tenant-specific cookie name (`sessionid_ace`) set
   in `connectlabs.py`. Wrapping the resolution in our own module makes
   that dependency visible and testable.
2. A single place to extend later (e.g., share-token fallbacks,
   per-session membership pre-checks before the consumer's connect()).

Usage (in config/asgi.py):

    application = ProtocolTypeRouter({
        "http": django_asgi_app,
        "websocket": AllowedHostsOriginValidator(
            AceSessionAuthMiddleware(URLRouter(websocket_urlpatterns))
        ),
    })
"""
from __future__ import annotations

import logging
from http.cookies import SimpleCookie

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore

logger = logging.getLogger(__name__)


def _parse_cookie_header(headers: list[tuple[bytes, bytes]]) -> dict[str, str]:
    """Parse all `cookie` headers from the ASGI scope into a single dict.

    HTTP/2 allows multiple Cookie headers and some proxies split them, so
    we accumulate across every matching header rather than returning on
    the first hit.
    """
    cookie = SimpleCookie()
    for name, value in headers:
        if name == b"cookie":
            cookie.load(value.decode("latin-1"))
    return {k: morsel.value for k, morsel in cookie.items()}


def _resolve_user_sync(session_key: str | None):
    """Resolve the session key to a User object (or AnonymousUser).

    Runs inside sync_to_async because it hits the DB. Any exception
    during session load or user resolution (corrupted session data,
    transient DB failure, auth-model mismatch) falls through to
    AnonymousUser so the WebSocket handshake can close cleanly from
    the consumer instead of crashing with a stack trace.
    """
    if not session_key:
        return AnonymousUser()
    try:
        session = SessionStore(session_key=session_key)
        # A fake sync HttpRequest-ish shim that get_user() can introspect.
        # django.contrib.auth.get_user reads `request.session` and checks
        # `_auth_user_id` + `_auth_user_backend` + `_auth_user_hash`.
        class _Req:
            pass

        req = _Req()
        req.session = session
        user = get_user(req)
        # A password session without its second factor (or one from before second
        # factors existed) gets no socket: it may reach only enrolment and sign-out
        # (apps/auth/mfa_enforcement.py).
        from apps.auth.mfa_enforcement import pat_session_is_dead, session_is_unfinished

        if getattr(user, "is_authenticated", False) and session_is_unfinished(session, user):
            return AnonymousUser()
        # A session traded for a token (pat-to-session) whose token is revoked or
        # expired is over: end it, as the HTTP middleware does.
        if pat_session_is_dead(session):
            session.flush()
            return AnonymousUser()
        return user
    except Exception:
        logger.warning(
            "channels_auth: failed to resolve session key; "
            "falling through to AnonymousUser",
            exc_info=True,
        )
        return AnonymousUser()


def _resolve_bearer_sync(raw: str):
    """Resolve a raw Bearer token to a User (or AnonymousUser)."""
    from django.utils import timezone

    from apps.auth.models import PersonalToken

    try:
        token = PersonalToken.lookup(raw)
    except Exception:
        logger.warning("channels_auth: bearer lookup raised", exc_info=True)
        return AnonymousUser()
    if token is None:
        return AnonymousUser()
    PersonalToken.objects.filter(pk=token.pk).update(last_used_at=timezone.now())
    return token.user


def _bearer_token_from_headers(headers: list[tuple[bytes, bytes]]) -> str | None:
    """Pull `Authorization: Bearer <token>` off the WebSocket handshake."""
    for name, value in headers:
        if name == b"authorization":
            decoded = value.decode("latin-1")
            if decoded.startswith("Bearer "):
                return decoded[len("Bearer "):].strip() or None
    return None


class AceSessionAuthMiddleware:
    """One-shot ASGI middleware. Attaches scope['user'].

    Resolution order: session cookie first (the normal browser flow),
    then `Authorization: Bearer <pat>` (scripted automation, the QA
    probe). Bearer auth was added so PAT-only callers can connect to
    Channels WebSockets without trading the PAT for a session cookie.
    """

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        headers = scope.get("headers", [])
        cookies = _parse_cookie_header(headers)
        session_key = cookies.get(settings.SESSION_COOKIE_NAME)
        user = await sync_to_async(_resolve_user_sync)(session_key)
        if isinstance(user, AnonymousUser):
            raw = _bearer_token_from_headers(headers)
            if raw:
                user = await sync_to_async(_resolve_bearer_sync)(raw)
        scope = {**scope, "user": user}
        return await self.inner(scope, receive, send)
