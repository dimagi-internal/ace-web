"""Reporting to canopy's product API: payload shape, signed requests, nothing secret logged."""
from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta

import pytest
import yaml
from canopy_sdk import products
from canopy_sdk.keys import generate_private_key, load_private_key, private_pem
from django.core.management import CommandError, call_command
from django.utils import timezone

from apps.analytics import canopy_report, usage
from apps.analytics import manifest as areas_manifest
from apps.analytics.models import AreaRequest
from apps.analytics.usage import last_complete_week

CANOPY = "https://canopy.example.org"
API = f"{CANOPY}/api/product/v1"
PEM = private_pem(generate_private_key())


@pytest.fixture(autouse=True)
def log_since_long_ago(monkeypatch):
    monkeypatch.setattr(usage, "REQUEST_LOG_STARTED", datetime(2026, 1, 1, tzinfo=UTC))


class Canopy:
    """Stands in for the SDK's transport: checks each request's signature as canopy
    does, records it, and answers `status` or raises `error`."""

    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.tokens: list[str] = []
        self.status: dict[str, int] = {}
        self.error: Exception | None = None

    def send(self, method, url, body, headers):
        assert method == "POST"
        token = headers["Authorization"].removeprefix("Bearer ")
        claims = products.verify_request(
            token, [load_private_key(PEM).public_key()], audiences=[url], body=body,
            method=method, require_bound=True)
        assert (claims["iss"], claims["product"], claims["canopy_workspace"]) == (
            "ace-web", "ace-web", "connect")
        self.tokens.append(token)
        self.sent.append((url, json.loads(body)))
        if self.error:
            raise self.error
        status = self.status.get(url.removeprefix(API), 200)
        return status, json.dumps({"detail": f"wrong_body: echo {token}"} if status >= 400
                                  else {}).encode()

    def weeks(self):
        return [b["week_start"] for u, b in self.sent if u.endswith("/area-usage")]


@pytest.fixture
def canopy(monkeypatch, settings):
    settings.CANOPY_BASE_URL = CANOPY
    settings.CANOPY_SIGNING_KEY = PEM
    settings.CANOPY_APP_NAME = "ace-web"
    settings.CANOPY_WORKSPACE = "connect"
    fake = Canopy()
    monkeypatch.setattr(products, "_send", fake.send)
    return fake


def _row(weeks_ago=0, **kw):
    monday = last_complete_week() - timedelta(weeks=weeks_ago)
    when = datetime.combine(monday, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    defaults = dict(created_at=when, area="opp-workbench", prefix="", is_write=False, status=200,
                    duration_ms=100, error_class="", user_id=7, visit="abc", actor="person")
    return AreaRequest.objects.create(**{**defaults, **kw})


def test_the_payload_is_exactly_the_contract(db):
    _row()
    _row(status=500, error_class="TimeoutError")
    _row(area="", prefix="/api/*/")
    payload = canopy_report.build_payload(last_complete_week())
    assert set(payload) == {"product", "week_start", "generated_at", "complete", "source",
                            "definitions", "areas", "unmapped"}
    assert payload["product"] == "ace-web"
    assert payload["week_start"] == last_complete_week().isoformat()
    assert all(set(a) == {"key", "metrics", "by_actor"} for a in payload["areas"])
    allowed = {"requests", "actions", "people", "sessions", "errors", "error_classes", "p95_ms"}
    assert all(set(a["metrics"]) <= allowed for a in payload["areas"])
    assert payload["unmapped"] == {
        "requests": 1, "top_prefixes": [{"prefix": "/api/*/", "requests": 1}]}
    assert "null" not in json.dumps(payload)


def test_error_classes_canopy_would_refuse_are_renamed_not_sent(db):
    for name in ("Http404", "HTTP404", "TimeoutError", "Throttled", "_Private"):
        _row(status=500, error_class=name)
    payload = canopy_report.build_payload(last_complete_week())
    metrics = next(a["metrics"] for a in payload["areas"] if a["key"] == "opp-workbench")
    assert metrics["error_classes"] == {"HTTP404": 2, "OtherError": 2, "TimeoutError": 1}
    assert metrics["errors"] == 5


def test_sends_the_manifest_first_then_the_last_two_weeks_with_data(db, canopy):
    _row()
    _row(weeks_ago=1)
    call_command("report_area_usage")
    assert [u for u, _ in canopy.sent] == [
        f"{API}/manifest", f"{API}/area-usage", f"{API}/area-usage"]
    manifest = canopy.sent[0][1]
    assert set(manifest) == {"manifest"}
    assert yaml.safe_load(manifest["manifest"])["product"] == "ace-web"
    report = canopy.sent[-1][1]
    assert set(report) == {"product", "week_start", "generated_at", "complete", "source",
                           "definitions", "areas_version", "areas", "unmapped"}
    assert report["areas_version"] == products.manifest_version(manifest["manifest"])
    assert report["complete"] is True
    assert [a["key"] for a in report["areas"]] == list(areas_manifest.load().area_keys)
    assert set(report["unmapped"]) == {"requests"}
    assert {"key": "opp-workbench", "metrics": {
        "requests": 1, "actions": 0, "people": 1, "sessions": 1, "errors": 0,
        "error_classes": {}, "p95_ms": 100}, "by_actor": {
        "person": {"requests": 1, "actions": 0, "people": 1, "sessions": 1, "errors": 0},
        "agent": {"requests": 0, "actions": 0, "people": 0, "sessions": 0, "errors": 0},
    }} in report["areas"]
    last = last_complete_week()
    assert canopy.weeks() == [(last - timedelta(weeks=1)).isoformat(), last.isoformat()]


def test_an_audit_week_with_no_records_is_not_sent_as_zeros(db, canopy, monkeypatch):
    monkeypatch.setattr(usage, "REQUEST_LOG_STARTED", timezone.now() - timedelta(days=8))
    _row()
    call_command("report_area_usage", "--weeks=6")
    assert canopy.weeks() == [last_complete_week().isoformat()]


def test_a_week_the_request_log_should_hold_and_does_not_is_skipped_and_fails(db, canopy, caplog):
    _row()
    with pytest.raises(CommandError):
        call_command("report_area_usage")
    assert canopy.weeks() == [last_complete_week().isoformat()]
    assert "holds nothing" in caplog.text


def test_a_pruned_week_is_never_sent_over_the_whole_one(db, canopy, settings, caplog):
    settings.ANALYTICS_RETENTION_DAYS = 14
    _row()
    _row(weeks_ago=2)
    call_command("report_area_usage", "--weeks=3")
    assert canopy.weeks() == [last_complete_week().isoformat()]
    assert "no longer all in the request log" in caplog.text


def test_a_count_that_fails_skips_its_week_only(db, canopy, monkeypatch, caplog):
    real, last = canopy_report.area_usage, last_complete_week()

    def count(week):
        if week != last:
            raise RuntimeError("the source is down, with an id in it")
        return real(week)

    monkeypatch.setattr(canopy_report, "area_usage", count)
    _row()
    with pytest.raises(CommandError):
        call_command("report_area_usage")
    assert canopy.weeks() == [last.isoformat()]
    assert "not counted, skipped (RuntimeError)" in caplog.text
    assert "with an id" not in caplog.text


def test_one_week_on_demand(db, canopy):
    _row(weeks_ago=3)
    monday = last_complete_week() - timedelta(weeks=3)
    call_command("report_area_usage", f"--week={monday + timedelta(days=2)}")
    assert canopy.weeks() == [monday.isoformat()]


def test_an_unfinished_week_is_refused(db, canopy):
    today: date = timezone.now().astimezone(UTC).date()
    with pytest.raises(CommandError):
        call_command("report_area_usage", f"--week={today}")
    assert canopy.sent == []


def test_without_a_signing_key_it_logs_and_skips(db, canopy, settings, caplog):
    settings.CANOPY_SIGNING_KEY = ""
    _row()
    call_command("report_area_usage")
    assert canopy.sent == []
    assert "nothing sent" in caplog.text


def test_a_refusal_logs_code_and_status_only_and_the_other_sends_still_go(db, canopy, caplog):
    caplog.set_level(logging.DEBUG)
    canopy.status = {"/manifest": 422}
    _row()
    _row(weeks_ago=1)
    with pytest.raises(CommandError) as err:
        call_command("report_area_usage")
    assert len(canopy.weeks()) == 2
    assert "wrong_body, HTTP 422" in caplog.text
    assert "echo" not in caplog.text
    assert not any(t in caplog.text + str(err.value) for t in canopy.tokens)


def test_a_token_is_never_logged_when_the_send_raises(db, canopy, caplog):
    caplog.set_level(logging.DEBUG)
    canopy.error = ValueError("Illegal header value b'Bearer something'")
    _row()
    with pytest.raises(CommandError) as err:
        call_command("report_area_usage")
    assert "ValueError" in caplog.text
    assert "Bearer" not in caplog.text + str(err.value)
