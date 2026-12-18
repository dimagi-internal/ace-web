"""Tests for the public-endpoint rate limiter."""
from __future__ import annotations

from unittest.mock import patch

from django.core.cache import cache
from django.test import RequestFactory

from apps.common.rate_limit import allow, client_ip


def setup_function():
    cache.clear()


def test_allows_up_to_the_limit_then_refuses():
    assert [allow("b", limit=3, window_seconds=60) for _ in range(5)] == [
        True, True, True, False, False,
    ]


def test_buckets_are_independent():
    assert allow("a", limit=1, window_seconds=60) is True
    assert allow("a", limit=1, window_seconds=60) is False
    assert allow("b", limit=1, window_seconds=60) is True


def test_fails_open_when_the_cache_is_down():
    # A Redis blip must not lock a real reviewer out of commenting.
    with patch("apps.common.rate_limit.cache.add", side_effect=RuntimeError("boom")):
        assert allow("c", limit=1, window_seconds=60) is True


def test_client_ip_takes_the_address_the_alb_appended():
    """client -> ALB (appends the client) -> nginx (appends the ALB) -> Django."""
    rf = RequestFactory()
    req = rf.post("/", HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.1", REMOTE_ADDR="127.0.0.1")
    assert client_ip(req) == "203.0.113.9"


def test_client_ip_ignores_what_the_client_put_in_front():
    """A client-sent X-Forwarded-For lands to the LEFT of the ALB's entry;
    rotating it must not move the caller to a fresh rate-limit bucket."""
    rf = RequestFactory()
    for spoof in ("1.1.1.1", "2.2.2.2, 3.3.3.3"):
        req = rf.post("/", HTTP_X_FORWARDED_FOR=f"{spoof}, 203.0.113.9, 10.0.0.1")
        assert client_ip(req) == "203.0.113.9"


def test_client_ip_honours_the_hop_setting(settings):
    settings.TRUSTED_PROXY_HOPS = 1
    req = RequestFactory().post("/", HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.9")
    assert client_ip(req) == "203.0.113.9"


def test_client_ip_short_header_falls_back_to_its_first_entry():
    req = RequestFactory().post("/", HTTP_X_FORWARDED_FOR="203.0.113.9")
    assert client_ip(req) == "203.0.113.9"


def test_client_ip_falls_back_to_remote_addr():
    rf = RequestFactory()
    assert client_ip(rf.post("/", REMOTE_ADDR="10.0.0.7")) == "10.0.0.7"
    assert client_ip(rf.post("/")) in {"127.0.0.1", "unknown"}
