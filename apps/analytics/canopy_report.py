"""ace-web reports its product areas and weekly usage to canopy, as itself.

canopy's product API (`CANOPY_PRODUCT_API_URL`) takes a key bound to this one
product (`CANOPY_PRODUCT_KEY`). Two sends:

- `POST /manifest`: `.canopy/product-areas.yaml` as text. canopy proposes the
  difference for the product's owners to decide; the same text again is a no-op.
- `POST /area-usage`: one week, the body `GET /api/analytics/area-usage` returns.
  Posting a week again replaces it, so any send can be repeated.

Run by `manage.py report_area_usage`, weekly from
`.github/workflows/report-area-usage-labs.yml`. A failure is logged by status
code or exception class only: never the key, a header or a response body.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import date, timedelta

import httpx
from django.conf import settings

from . import manifest as manifest_mod
from .schemas import AreaUsageReportOut
from .usage import area_usage, last_complete_week

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 30

#: What canopy accepts as an error class name. It refuses a WHOLE report over one
#: name outside this (Django's own `Http404` is one), so `_error_class` renames.
_CLASS_RE = re.compile(r"^[A-Z][A-Za-z0-9]{1,63}$")
_FAILURE_ENDINGS = ("Error", "Exception", "Timeout", "Denied", "Refused", "NotFound", "Failure",
                    "Failed", "Unavailable", "Invalid", "Exceeded", "Conflict", "Forbidden",
                    "Unauthorized", "Interrupt")


def _error_class(name: str) -> str:
    if name == "Http404":
        return "HTTP404"
    if _CLASS_RE.match(name) and (sum(c.isupper() for c in name) >= 2
                                  or name.endswith(_FAILURE_ENDINGS)):
        return name
    return "OtherError"


def build_payload(week_start: date) -> dict:
    """The week's report: exactly the staff endpoint's body, unmeasured metrics omitted."""
    report = AreaUsageReportOut.model_validate(area_usage(week_start))
    payload = report.model_dump(mode="json", exclude_none=True)
    for area in payload["areas"]:
        classes = area["metrics"].get("error_classes")
        if classes:
            renamed: Counter = Counter()
            for name, count in classes.items():
                renamed[_error_class(name)] += count
            area["metrics"]["error_classes"] = dict(sorted(renamed.items()))
    return payload


def has_data(payload: dict) -> bool:
    """False for a week ace-web holds no record of: an all-zero week says nothing."""
    return bool(payload["unmapped"].get("requests")) or any(
        area["metrics"].get("requests") or area["metrics"].get("actions")
        for area in payload["areas"])


def recent_weeks(count: int) -> list[date]:
    """The last `count` complete weeks (their Mondays), oldest first."""
    last = last_complete_week()
    return [last - timedelta(weeks=i) for i in range(count - 1, -1, -1)]


def _post(path: str, body: dict, what: str) -> bool:
    url = settings.CANOPY_PRODUCT_API_URL.rstrip("/") + path
    try:
        response = httpx.post(
            url, json=body, timeout=TIMEOUT_SECONDS,
            headers={"Authorization": f"Bearer {settings.CANOPY_PRODUCT_KEY.strip()}"})
    except Exception as exc:  # noqa: BLE001 - its message can quote a header, so only its class
        log.warning("canopy report: %s not sent (%s)", what, type(exc).__name__)
        return False
    if response.status_code != 200:
        log.warning("canopy report: %s refused, HTTP %s", what, response.status_code)
        return False
    log.info("canopy report: %s sent", what)
    return True


def send(weeks: list[date]) -> bool:
    """Send the manifest, then each week. True when nothing failed (or no key is set).

    The manifest goes first because canopy keeps numbers only for areas it holds.
    One failed send does not stop the others.
    """
    if not settings.CANOPY_PRODUCT_KEY.strip():
        log.warning("canopy report: CANOPY_PRODUCT_KEY is not set, nothing sent")
        return True
    text = manifest_mod.MANIFEST_PATH.read_text(encoding="utf-8")
    ok = _post("/manifest", {"manifest": text}, "manifest")
    for week_start in weeks:
        payload = build_payload(week_start)
        if not has_data(payload):
            log.info("canopy report: week %s has no data, skipped", week_start)
            continue
        ok = _post("/area-usage", payload, f"week {week_start}") and ok
    return ok
