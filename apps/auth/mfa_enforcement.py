"""A password is never enough: every password sign-in needs a second factor.

The same design as canopy-web's `apps/common/mfa_enforcement.py`. allauth.mfa asks
for the second factor at sign-in only when the person already HAS one; it never
makes anyone enrol. This module closes that gap, and decides it from one fact: how
THIS browser session signed in, as allauth recorded it
(`allauth.account.internal.flows.login.record_authentication`, kept in the session).

- A session whose last sign-in was **Google or Connect (CommCare)** is exempt: the
  identity provider holds the second factor. Those flows are ace-web's own
  (`google_views.py`, `oauth_views.py`) and record a ``"socialaccount"``
  authentication in `identity.sign_in`, exactly as allauth's own social login would.
- A session whose last sign-in was a **password** (or a password signup) is complete
  only once a second factor is recorded after it: a code at sign-in, or enrolling one
  in this session. Until then it reaches only enrolment, re-authentication and
  sign-out (`SecondFactorRequiredMiddleware`); an API call gets 403 ``mfa_required``;
  a WebSocket gets nothing (`apps/common/channels_auth.py`); the admin refuses it
  (`admin_access.has_permission`); `/auth/cli/authorize/` cannot mint a token.
- A bearer `PersonalToken` is never a password sign-in and is untouched: the bearer
  middleware stamps `request.auth_method = "bearer"`, and a token-only request has no
  session records anyway. Neither it nor a session traded for it at
  `/api/auth/pat-to-session` (marked `PAT_SESSION_KEY`) is a complete browser session:
  `acts_by_token` refuses both token minting, the CLI authorize page and the admin.
  A token session lives only as long as its token: once the token is revoked or
  expired, `PatSessionRevocationMiddleware` (and the socket) ends it.
- A password session from BEFORE this (ace-web's own password login, which recorded
  ``ace_login_method = "password"`` and no allauth records) had no second factor and
  cannot be finished, so it is signed out once (`is_legacy_password_session`).
- A password session of an account on an allowlisted domain (which signs in with its
  organisation's Google account, `login_gate.must_sign_in_with_google`) is signed out
  the same way (`is_refused_password_session`): it predates that rule.

Re-authentication inside a session (``reauthenticated`` records) never changes how
the session signed in: a Google session that confirms with its password is still
Google's.
"""
from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from allauth.account.internal.flows.login import (
    _AUTHENTICATION_METHODS_USER_SESSION_KEY,
    AUTHENTICATION_METHODS_SESSION_KEY,
    record_authentication,
)
from django.contrib.auth import logout
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

#: The machine-readable refusal an API caller gets from an unfinished password session.
MFA_REQUIRED = "mfa_required"
#: Where an unfinished session was going, so enrolment can offer the way back.
AFTER_MFA_SESSION_KEY = "ace_after_mfa"
#: How ace-web's own pre-allauth password login marked its sessions (identity.py).
LEGACY_LOGIN_METHOD_KEY = "ace_login_method"
LEGACY_PASSWORD_METHODS = frozenset({"password", "invite-password"})
#: Marks a session opened by `POST /api/auth/pat-to-session` (`acts_by_token`).
PAT_SESSION_KEY = "ace_pat_session"
#: The id of the `PersonalToken` a token session was traded from: the session lives
#: only as long as that token does (`pat_session_token_is_live`).
PAT_SESSION_TOKEN_KEY = "ace_pat_session_token"

#: The record a Google or Connect sign-in leaves (identity.sign_in).
IDP = "socialaccount"
#: How a session can have signed in, as allauth names the record. Anything else (an
#: "mfa" record, a re-authentication, a reset) says nothing about which door it used.
_PRIMARY = {"password", "code", IDP}


def _records(session: Mapping[str, Any], user) -> list[dict]:
    if user is None or getattr(user, "pk", None) is None:
        return []
    try:
        if session.get(_AUTHENTICATION_METHODS_USER_SESSION_KEY) != str(user.pk):
            return []
        records = session.get(AUTHENTICATION_METHODS_SESSION_KEY)
    except Exception:  # noqa: BLE001 — an unreadable session proves nothing
        return []
    return [r for r in records if isinstance(r, dict)] if isinstance(records, list) else []


def _last_sign_in(records: list[dict]) -> dict | None:
    signed_in = [r for r in records
                 if r.get("method") in _PRIMARY and not r.get("reauthenticated")]
    return signed_in[-1] if signed_in else None


def session_needs_second_factor(session: Mapping[str, Any], user) -> bool:
    """True when this session signed in with a password and has no second factor since."""
    records = _records(session, user)
    last = _last_sign_in(records)
    if last is None or last.get("method") == IDP:
        return False
    at = last.get("at") or 0
    return not any(r.get("method") == "mfa" and (r.get("at") or 0) >= at for r in records)


def is_legacy_password_session(session: Mapping[str, Any], user) -> bool:
    """A session opened by ace-web's pre-allauth password login: no allauth record of
    how it signed in, and no way to add a factor to it. Signed out once."""
    if user is None or getattr(user, "pk", None) is None:
        return False
    try:
        method = session.get(LEGACY_LOGIN_METHOD_KEY)
    except Exception:  # noqa: BLE001
        return False
    return method in LEGACY_PASSWORD_METHODS and not _records(session, user)


def is_refused_password_session(session: Mapping[str, Any], user) -> bool:
    """A password session of an account whose address must sign in with Google
    (`login_gate.must_sign_in_with_google`) — one opened before that rule shipped, since
    `allauth_adapter.pre_login` refuses any new one. It cannot be finished: signed out."""
    from apps.auth.login_gate import must_sign_in_with_google

    last = _last_sign_in(_records(session, user))
    password_session = (last is not None and last.get("method") != IDP) or \
        is_legacy_password_session(session, user)
    return password_session and must_sign_in_with_google(getattr(user, "email", "") or "")


def session_must_end(session: Mapping[str, Any], user) -> bool:
    """A password session that can never be completed, so the middleware signs it out."""
    return is_legacy_password_session(session, user) or is_refused_password_session(session, user)


def session_is_unfinished(session: Mapping[str, Any], user) -> bool:
    """Any password session that must not act yet (the socket's question)."""
    return session_needs_second_factor(session, user) or session_must_end(session, user)


def is_bearer(request) -> bool:
    """A bearer PersonalToken (not a browser session) authenticated this request."""
    return getattr(request, "auth_method", None) == "bearer"


def is_pat_session(session: Mapping[str, Any] | None) -> bool:
    """A session `POST /api/auth/pat-to-session` opened from a bearer token: a cookie
    for contexts that can't send a header (a browser's WebSocket), not a sign-in."""
    if session is None:
        return False
    try:
        return session.get(PAT_SESSION_KEY) is True
    except Exception:  # noqa: BLE001 — an unreadable session proves nothing
        return False


def acts_by_token(request) -> bool:
    """This request carries only a token's authority — a bearer header, or a session
    traded for one. It may use the app, but never mint a token, authorize a CLI or
    open the admin: otherwise one leaked token could make itself permanent."""
    return is_bearer(request) or is_pat_session(getattr(request, "session", None))


def mark_pat_session(request, token) -> None:
    """Call right after `login()` in pat-to-session, with the token it was traded from."""
    request.session[PAT_SESSION_KEY] = True
    request.session[PAT_SESSION_TOKEN_KEY] = token.pk


def clear_pat_session(sender, request=None, **kwargs) -> None:
    """`user_logged_in` receiver: a real sign-in (any door) in a browser that once
    held a pat-to-session cookie is a full session again — `login()` keeps the
    session's data when the user is unchanged, marker included."""
    session = getattr(request, "session", None)
    if session is not None:
        session.pop(PAT_SESSION_KEY, None)
        session.pop(PAT_SESSION_TOKEN_KEY, None)


def pat_session_token_is_live(session: Mapping[str, Any]) -> bool:
    """The token a token session was traded from still works: not revoked, not
    expired, and still the session's user's. One primary-key lookup.

    A token session with no recorded token (or an unreadable one) is not live: there
    is nothing to show it may still act."""
    from django.contrib.auth import SESSION_KEY
    from django.db.models import Q
    from django.utils import timezone

    from apps.auth.models import PersonalToken

    try:
        token_id = session.get(PAT_SESSION_TOKEN_KEY)
        user_id = session.get(SESSION_KEY)
    except Exception:  # noqa: BLE001 — an unreadable session proves nothing
        return False
    if isinstance(token_id, bool) or not isinstance(token_id, int) or not user_id:
        return False
    return PersonalToken.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
        pk=token_id, user_id=user_id, revoked_at__isnull=True,
    ).exists()


def pat_session_is_dead(session: Mapping[str, Any] | None) -> bool:
    """A token session whose token no longer works: it must end."""
    return is_pat_session(session) and not pat_session_token_is_live(session)  # type: ignore[arg-type]


class PatSessionRevocationMiddleware:
    """End a token session (pat-to-session) once its token is revoked or expired.

    Runs right after `AuthenticationMiddleware`, before the bearer middleware: the
    request continues anonymous, so a page bounces to sign-in and the API answers 401
    problem+json — unless it also carries a working Bearer header, which then
    authenticates it as usual. A session that is not a token session costs nothing:
    the check reads only the session already loaded."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.db import OperationalError

        from apps.auth.middleware import _db_unavailable_response

        session = getattr(request, "session", None)
        try:
            dead = pat_session_is_dead(session)
        except OperationalError:
            return _db_unavailable_response()
        if dead:
            logout(request)  # flushes the session; request.user becomes anonymous
        return self.get_response(request)


def request_needs_second_factor(request) -> bool:
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or is_bearer(request):
        return False
    session = getattr(request, "session", None)
    return session is not None and session_is_unfinished(session, user)


def signed_in_recently(request, within: float) -> bool:
    """A sign-in (any door, or a re-authentication) this session made in the last
    `within` seconds — fresh enough to count as re-authentication."""
    user = getattr(request, "user", None)
    session = getattr(request, "session", None)
    if session is None:
        return False
    now = time.time()
    return any(
        r.get("method") in (_PRIMARY | {"mfa"}) and now - (r.get("at") or 0) < within
        for r in _records(session, user)
    )


# What an unfinished password session may reach (paths WITHOUT the /ace script
# prefix: Django strips FORCE_SCRIPT_NAME into `path_info`): enrolling a second factor
# (allauth.mfa's pages), confirming the password again, and signing out. Everything
# else — the SPA, the API, the CLI token page, linking Google — waits.
_ALLOWED_PREFIXES = ("/auth/2fa/", "/auth/logout/", "/auth/reauthenticate/",
                     "/static/", "/assets/", "/api/health")


def _allowed(path: str) -> bool:
    return any(path.startswith(p) for p in _ALLOWED_PREFIXES)


def _problem_403() -> HttpResponse:
    import json

    from apps.api.errors import TYPE_FORBIDDEN

    return HttpResponse(
        json.dumps({
            "type": TYPE_FORBIDDEN,
            "title": "Second factor required",
            "status": 403,
            "detail": "This session signed in with a password. Set up two-step "
                      "sign-in to continue.",
            "error": MFA_REQUIRED,
        }),
        status=403,
        content_type="application/problem+json",
    )


class SecondFactorRequiredMiddleware:
    """Confine a password session with no second factor to enrolment and sign-out;
    sign out (once) a password session from before second factors existed."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (user is not None and user.is_authenticated and not is_bearer(request)
                and session_must_end(request.session, user)):
            # No factor can be added to it (or its account may no longer use a
            # password at all): end it. The request continues anonymous,
            # so a page bounces to sign-in and the API answers 401, as for anyone.
            logout(request)
        if _allowed(request.path_info) or not request_needs_second_factor(request):
            return self.get_response(request)
        if request.path_info.startswith("/api/"):
            return _problem_403()
        if request.method == "GET":
            request.session[AFTER_MFA_SESSION_KEY] = request.get_full_path()
        return HttpResponseRedirect(reverse("mfa_index"))


def after_second_factor_url(request) -> str:
    """Where to continue once the session has its second factor: where it was going."""
    target = (getattr(request, "session", None) or {}).get(AFTER_MFA_SESSION_KEY) or ""
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts=None):
        return target
    return reverse("home")


def record_enrolment(sender, request=None, user=None, authenticator=None, **kwargs):
    """Enrolling a factor in a session proves it there: the person just typed its code
    (or touched the key). Record it, so the session that enrolled is complete."""
    if request is None or user is None or authenticator is None:
        return
    if authenticator.type == authenticator.Type.RECOVERY_CODES:
        return  # generated, not proven
    record_authentication(request, user, method="mfa", type=authenticator.type, enrolled=True)


def continue_after_mfa(request) -> dict:
    """Template context: a "Continue" link on the two-step pages once the session is
    complete (`templates/allauth/layouts/base.html`)."""
    path = getattr(request, "path_info", "") or ""
    if not path.startswith("/auth/2fa/"):
        return {}
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or request_needs_second_factor(request):
        return {}
    return {"ace_continue_url": after_second_factor_url(request)}
