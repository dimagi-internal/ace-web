"""ace-web's error reports to canopy: what is sent, and that sending can never hurt a request."""
from __future__ import annotations

import json
import logging
import threading

import pytest
from canopy_sdk import errors as sdk
from canopy_sdk import products
from canopy_sdk.errors import check_report
from canopy_sdk.keys import generate_private_key, private_pem

from apps.analytics import error_reports
from apps.common import logging_middleware

PEM = private_pem(generate_private_key())
log = logging.getLogger("apps.opps.something")


@pytest.fixture
def canopy(monkeypatch, settings):
    """The reports canopy was sent, and the status it answers with."""
    settings.CANOPY_BASE_URL = "https://canopy.example.org"
    settings.CANOPY_SIGNING_KEY = PEM
    settings.CANOPY_APP_NAME = "ace-web"
    settings.CANOPY_WORKSPACE = "connect"
    settings.CANOPY_REPORT_ERRORS = True
    settings.APP_RELEASE = "4f2c1e9"
    got = type("Canopy", (), {"sent": [], "status": 200})()

    def send(method, url, body, headers):
        got.sent.append((url, json.loads(body)))
        return got.status, b"{}"

    monkeypatch.setattr(products, "_send", send)
    # The test decides when to send, so no thread of its own.
    monkeypatch.setattr(sdk.Reporter, "start", lambda self: None)
    yield got
    sdk.uninstall()


def _fail(secret: str) -> None:
    raise ValueError(secret)


def _job() -> None:
    for _ in range(40):
        try:
            _fail("key sk-secret refused for person@example.org")
        except ValueError as exc:
            log.error("the job failed for person@example.org: %s", exc)


def test_errors_a_background_job_catches_and_logs_are_one_problem(canopy):
    assert error_reports.install() is True
    job = threading.Thread(target=_job)
    job.start()
    job.join()
    assert sdk._installed.send() is True
    (url, body), = canopy.sent
    assert url == "https://canopy.example.org/api/product/v1/errors"
    check_report(body)  # canopy's own check of what it takes
    problem, = body["problems"]
    assert (body["product"], body["release"], problem["count"]) == ("ace-web", "4f2c1e9", 40)
    assert (problem["type"], problem["function"]) == ("ValueError", "_fail")
    assert problem["file"] == "apps/analytics/tests/test_error_reports.py"
    assert "secret" not in json.dumps(body) and "example" not in json.dumps(body)


def test_a_request_says_its_area_and_only_an_id_ace_web_made(canopy):
    error_reports.install()
    path = error_reports.current_path.set("/api/w/acme/videos/programs")
    rid = logging_middleware._request_id_var.set("0b9f6f0e8c1d4f6aa1b2c3d4e5f60718")
    try:
        log.error("one")
        logging_middleware._request_id_var.set("jane.doe-was-here")
        assert error_reports.request_id() == ""
    finally:
        error_reports.current_path.reset(path)
        logging_middleware._request_id_var.reset(rid)
    sdk._installed.send()
    problem, = canopy.sent[0][1]["problems"]
    assert problem["area"] == "videos"
    assert problem["request_id"] == "0b9f6f0e8c1d4f6aa1b2c3d4e5f60718"


def test_a_canopy_without_the_route_is_harmless_and_quiet(canopy, caplog):
    canopy.status = 404
    error_reports.install()
    log.error("one")
    caplog.clear()
    assert sdk._installed.send() is False
    assert caplog.text == ""
    log.error("and the app carries on")
    assert len(canopy.sent) == 1


def test_off_or_unconfigured_sends_nothing(canopy, settings):
    settings.CANOPY_REPORT_ERRORS = False
    assert error_reports.install() is False
    settings.CANOPY_REPORT_ERRORS, settings.CANOPY_SIGNING_KEY = True, ""
    error_reports.install()
    log.error("one")
    assert sdk._installed.send() is False
    assert canopy.sent == []
