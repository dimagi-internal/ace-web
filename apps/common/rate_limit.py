"""Fixed-window rate limiting on the Django cache.

Sized for one job: keeping a PUBLIC, unauthenticated write endpoint from
becoming a spam pipe. That is a different problem from API quota — there
is no account to attribute an over-limit to and no key to revoke — so the
control has to be cheap, per-client, and fail-open on cache trouble
rather than lock a real reviewer out because Redis blipped.

Fixed windows (not a sliding log) because the failure mode is benign: a
client can send up to 2× the limit across a window boundary. The
alternative costs a sorted set per client to defend a page that receives
a handful of comments a week.

The counter lives in the default cache (Redis in prod, locmem in tests).
It is NOT durable, and is not meant to be — a limiter whose state
survives a deploy is a limiter that can lock someone out for an hour
after a restart.
"""
from __future__ import annotations

import logging

from django.core.cache import cache
from django.http import HttpRequest

log = logging.getLogger(__name__)

_PREFIX = "ratelimit:v1:"


def client_ip(request: HttpRequest) -> str:
    """The client address as the edge proxy saw it.

    On labs a request reaches Django through two proxies that each APPEND to
    ``X-Forwarded-For``: the shared ALB appends the client it saw, then nginx
    (in the task) appends the ALB. Everything to the left of the ALB's entry
    is whatever the client sent, so the trusted address is the
    ``TRUSTED_PROXY_HOPS``-th entry from the RIGHT (settings, default 2). A
    shorter header (local dev, one proxy) falls back to its leftmost entry,
    then to ``REMOTE_ADDR``.

    Taking the first entry instead would let a client pick its own rate-limit
    bucket by sending the header itself.
    """
    from django.conf import settings

    hops = max(1, int(getattr(settings, "TRUSTED_PROXY_HOPS", 2)))
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    parts = [p.strip() for p in forwarded.split(",") if p.strip()]
    if parts:
        return (parts[-hops] if len(parts) >= hops else parts[0])[:64]
    return str(request.META.get("REMOTE_ADDR") or "unknown")[:64]


def allow(bucket: str, *, limit: int, window_seconds: int) -> bool:
    """Consume one token from ``bucket``. False when the window is spent.

    Fails OPEN: a cache outage must not take the endpoint down with it.
    """
    key = f"{_PREFIX}{bucket}"
    try:
        added = cache.add(key, 1, timeout=window_seconds)
        if added:
            return True
        try:
            count = cache.incr(key)
        except ValueError:
            # Key expired between add and incr — treat as a fresh window.
            cache.set(key, 1, timeout=window_seconds)
            return True
        return count <= limit
    except Exception as exc:  # noqa: BLE001
        log.warning("rate_limit: cache unavailable for %s (%s) — allowing", bucket, exc)
        return True
