"""Django Ninja v2 router for the auth JSON surface.

Only JSON-returning endpoints are ported here. Browser-redirect endpoints
(Connect OAuth initiate/callback and the HTML login page) stay as plain Django views.
"""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from ninja import Router

from apps.api.auth import session_auth

from .schemas import MeOut

router = Router(tags=["auth"])


# ---------------------------------------------------------------------------
# GET /auth/me — current user info (authenticated)
# ---------------------------------------------------------------------------


def get_me_data(user) -> dict:
    """Return MeOut-compatible dict for the requesting user.

    The monkeypatch target in contract tests is this module-level function.
    """
    from apps.workspaces.permissions import user_workspaces

    workspaces = user_workspaces(user)
    return {
        "id": user.pk,
        "email": user.email,
        "display_name": getattr(user, "display_name", "") or user.email,
        "is_staff": bool(user.is_staff),
        "workspaces": [
            {"slug": ws.slug, "name": ws.display_name} for ws in workspaces
        ],
    }


@router.get("/me", auth=session_auth, response={200: MeOut}, summary="Current user info")
def me(request: HttpRequest) -> HttpResponse:
    from django.http import JsonResponse

    data = get_me_data(request.user)
    payload = MeOut.model_validate(data).model_dump(mode="json")
    return JsonResponse(payload)


# ---------------------------------------------------------------------------
# POST /auth/logout — logout (clears session)
# ---------------------------------------------------------------------------


@router.post("/logout", auth=session_auth, summary="Logout")
def logout(request: HttpRequest) -> HttpResponse:
    from django.contrib.auth import logout as auth_logout

    auth_logout(request)
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# POST /auth/pat-to-session — trade a PAT for a session cookie
# ---------------------------------------------------------------------------


@router.post(
    "/pat-to-session",
    auth=session_auth,
    summary="Trade a Bearer PAT for a Django session cookie",
)
def pat_to_session(request: HttpRequest) -> HttpResponse:
    """Set a session cookie for the Bearer-authenticated caller.

    Browsers can't set custom headers on WebSocket handshakes, so
    PAT-only clients can't connect to Channels routes (the ASGI auth
    middleware only sees the cookie jar from a browser-driven WS). This
    endpoint bridges that gap: a scripted client mints a PAT, calls
    /pat-to-session once with the Bearer header, and the response sets
    the same session cookie a regular OAuth login would have set. From
    that point the client can hand the cookie to a browser context
    (Playwright, etc.) and full session-based auth — including
    WebSockets — Just Works.

    The Bearer-token side of ``DjangoSessionAuth`` resolves the user
    before this view runs, so any valid PAT-bearer caller succeeds.
    """
    from django.contrib.auth import login

    # PersonalToken records have a single backend in ``AUTHENTICATION_BACKENDS``
    # for ace-web, so we don't need to specify which backend authenticated.
    login(request, request.user)
    return HttpResponse(status=204)
