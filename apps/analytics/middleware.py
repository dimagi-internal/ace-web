"""Records one `AreaRequest` row per HTTP request ace-web serves.

ace-web's only usage analytics before this were browser page views in Umami
(`docs/architecture/analytics.md`), which see no API calls, no MCP tool calls,
no errors and no latency, and which ace-web cannot read back. This is the
server-side record the weekly area report (`usage.py`) counts.

What is recorded is the minimum for counts: area, status, duration, an
exception class name, the user's id, an opaque visit hash and whether a person
or an agent made it. Never the path,
query string, IP, user agent or any content. Health checks, static files and
bots are not recorded at all. A failure to record never fails the request.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import random
import re
import time

from django.conf import settings
from django.utils import timezone

from .error_reports import current_path

log = logging.getLogger(__name__)

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Paths never recorded: probes, static files, and the report itself.
_SKIP_PREFIXES = ("/api/health", "/static/", "/assets/", "/favicon", "/robots.txt",
                  "/api/analytics/")
_BOT_UA = re.compile(r"bot\b|bot/|crawl|spider|slurp|healthcheck|uptime",
                     re.IGNORECASE)

#: Prune old rows on roughly one request in this many.
_PRUNE_ONE_IN = 2000


def is_recorded(path: str, method: str, user_agent: str) -> bool:
    from .manifest import strip_script_prefix

    if method in ("OPTIONS", "HEAD"):
        return False
    path = strip_script_prefix(path)
    if path.startswith(_SKIP_PREFIXES):
        return False
    if user_agent and _BOT_UA.search(user_agent):
        return False
    return True


def note_exception(request, exc: BaseException) -> None:
    """Remember the class of an exception a handler turned into a response.

    Ninja's exception handlers (apps/api/api.py) answer before Django's
    `process_exception` would see the error, so they call this.
    """
    try:
        request._area_error_class = type(exc).__name__[:64]
    except Exception:  # pragma: no cover - a request object that refuses attributes
        pass


def _visit_key(request) -> str:
    """An opaque key per browser session or per bearer token, for `sessions`.

    Keyed with SECRET_KEY, so it matches no stored hash and cannot be reversed.
    """
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        raw = "bearer:" + auth[len("Bearer "):]
    else:
        session = getattr(request, "session", None)
        key = getattr(session, "session_key", None) if session is not None else None
        if not key:
            return ""
        raw = "session:" + key
    digest = hmac.new(settings.SECRET_KEY.encode(), raw.encode(), hashlib.sha256)
    return digest.hexdigest()[:16]


def _actor(request) -> str:
    """Whether a person or an agent made this request, from its credential alone.

    A bearer header (a token, or an MCP call, which carries its caller's), a cookie
    traded for a token, or a canopy-delegated MCP call is software, even when it acts
    for a person. A browser session someone signed in to is a person. With none of
    them nothing tells the two apart, so it is `unclear`, never a guess.
    """
    from apps.auth.mfa_enforcement import acts_by_token
    from apps.canopy.grant import current_delegation

    from .models import Actor

    if (current_delegation() is not None or acts_by_token(request)
            or request.headers.get("Authorization", "").startswith("Bearer ")):
        return Actor.AGENT
    if getattr(getattr(request, "user", None), "is_authenticated", False):
        return Actor.PERSON
    return Actor.UNCLEAR


class AreaUsageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        current_path.set(request.path_info or request.path)
        if not getattr(settings, "ANALYTICS_RECORD_REQUESTS", True):
            return self.get_response(request)
        start = time.monotonic()
        response = self.get_response(request)
        try:
            self._record(request, response, time.monotonic() - start)
        except Exception:  # never let analytics break a request
            log.warning("area usage: could not record a request", exc_info=True)
        return response

    def process_exception(self, request, exception):
        note_exception(request, exception)
        return None

    def _record(self, request, response, elapsed: float) -> None:
        from .manifest import area_for_path, unmapped_prefix
        from .models import AreaRequest

        path = request.path_info or request.path
        if not is_recorded(path, request.method or "", request.headers.get("User-Agent", "")):
            return
        status = int(getattr(response, "status_code", 0) or 0)
        area = area_for_path(path) or ""
        error_class = ""
        if status >= 400:
            error_class = getattr(request, "_area_error_class", "") or f"HTTP{status}"
        user = getattr(request, "user", None)
        user_id = user.pk if user is not None and getattr(user, "is_authenticated", False) else None
        AreaRequest.objects.create(
            created_at=timezone.now(),
            area=area,
            prefix="" if area else unmapped_prefix(path),
            is_write=(request.method or "") in WRITE_METHODS,
            status=status,
            duration_ms=max(0, int(elapsed * 1000)),
            error_class=error_class,
            user_id=user_id,
            visit=_visit_key(request),
            actor=_actor(request),
        )
        if random.randrange(_PRUNE_ONE_IN) == 0:
            prune()


def prune() -> int:
    """Delete rows older than the retention window. Returns how many."""
    from datetime import timedelta

    from .models import AreaRequest

    days = int(getattr(settings, "ANALYTICS_RETENTION_DAYS", 120))
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = AreaRequest.objects.filter(created_at__lt=cutoff).delete()
    return deleted
