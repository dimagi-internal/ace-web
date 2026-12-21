"""Reporting to canopy's product API: payload shape, no-key skip, nothing secret logged."""
from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import yaml
from django.core.management import CommandError, call_command
from django.utils import timezone

from apps.analytics import canopy_report
from apps.analytics.models import AreaRequest
from apps.analytics.usage import last_complete_week

KEY = "cprk_test-key-that-must-never-be-logged"
API = "https://canopy.example.org/api/product/v1"


class Canopy:
    """Stands in for `httpx.post`: records each send, answers `status` or raises `error`."""

    def __init__(self):
        self.sent: list[tuple[str, dict, dict]] = []
        self.status: dict[str, int] = {}
        self.error: Exception | None = None

    def post(self, url, *, json, headers, timeout):
        self.sent.append((url, json, headers))
        if self.error:
            raise self.error
        path = url.removeprefix(API)
        return httpx.Response(self.status.get(path, 200), text=f"echo {headers}")

    def weeks(self):
        return [b["week_start"] for u, b, _ in self.sent if u.endswith("/area-usage")]


@pytest.fixture
def canopy(monkeypatch, settings):
    settings.CANOPY_PRODUCT_API_URL = API
    settings.CANOPY_PRODUCT_KEY = KEY
    fake = Canopy()
    monkeypatch.setattr(canopy_report.httpx, "post", fake.post)
    return fake


def _row(weeks_ago=0, **kw):
    monday = last_complete_week() - timedelta(weeks=weeks_ago)
    when = datetime.combine(monday, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    defaults = dict(created_at=when, area="opp-workbench", prefix="", is_write=False, status=200,
                    duration_ms=100, error_class="", user_id=7, visit="abc")
    return AreaRequest.objects.create(**{**defaults, **kw})


def test_the_payload_is_exactly_the_contract(db):
    _row()
    _row(status=500, error_class="TimeoutError")
    _row(area="", prefix="/api/*/")
    payload = canopy_report.build_payload(last_complete_week())
    assert set(payload) == {"product", "week_start", "generated_at", "source", "areas", "unmapped"}
    assert payload["product"] == "ace-web"
    assert payload["week_start"] == last_complete_week().isoformat()
    assert all(set(a) == {"key", "metrics"} for a in payload["areas"])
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
    assert [u for u, _, _ in canopy.sent] == [
        f"{API}/manifest", f"{API}/area-usage", f"{API}/area-usage"]
    assert all(h == {"Authorization": f"Bearer {KEY}"} for _, _, h in canopy.sent)
    manifest = canopy.sent[0][1]
    assert set(manifest) == {"manifest"}
    assert yaml.safe_load(manifest["manifest"])["product"] == "ace-web"
    last = last_complete_week()
    assert canopy.weeks() == [(last - timedelta(weeks=1)).isoformat(), last.isoformat()]


def test_a_week_with_no_records_is_not_sent_as_zeros(db, canopy):
    _row()
    call_command("report_area_usage", "--weeks=6")
    assert canopy.weeks() == [last_complete_week().isoformat()]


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


def test_no_key_logs_and_skips(db, canopy, settings, caplog):
    settings.CANOPY_PRODUCT_KEY = ""
    _row()
    call_command("report_area_usage")
    assert canopy.sent == []
    assert "CANOPY_PRODUCT_KEY is not set" in caplog.text


def test_a_refusal_logs_the_status_only_and_the_other_sends_still_go(db, canopy, caplog):
    caplog.set_level(logging.DEBUG)
    canopy.status = {"/manifest": 422}
    _row()
    with pytest.raises(CommandError) as err:
        call_command("report_area_usage")
    assert canopy.weeks() == [last_complete_week().isoformat()]
    assert "HTTP 422" in caplog.text
    assert "echo" not in caplog.text
    assert KEY not in caplog.text + str(err.value)


def test_the_key_is_never_logged_when_the_send_raises(db, canopy, caplog):
    caplog.set_level(logging.DEBUG)
    canopy.error = httpx.LocalProtocolError(f"Illegal header value b'Bearer {KEY}'")
    _row()
    with pytest.raises(CommandError) as err:
        call_command("report_area_usage")
    assert "LocalProtocolError" in caplog.text
    assert KEY not in caplog.text + str(err.value)
