"""ace-web reports its product areas and weekly usage to canopy, as itself.

Through the canopy SDK's product client, signed with the key ace-web already
signs with as a canopy host site (`CANOPY_SIGNING_KEY`): canopy holds only the
public half, so there is no second secret. Two sends:

- the manifest: `.canopy/product-areas.yaml` as text. canopy applies the
  difference at once, except what a person changed there; the same text again is a no-op.
- one week's counts, as `GET /api/analytics/area-usage` reports them, with what each
  metric counts, when it was counted and whether the week is whole. Sending a week
  again replaces ALL of it, so a week ace-web can no longer count in full from the
  same source (`send`) is not sent over the numbers canopy has.

Run by `manage.py report_area_usage`, weekly from
`.github/workflows/report-area-usage-labs.yml`. A failure is logged by its code
and status only: never a token, a header or canopy's words.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta

from canopy_sdk.django import conf
from canopy_sdk.products import ProductClient, ProductError, manifest_version
from django.conf import settings

from . import manifest as manifest_mod
from .schemas import AreaUsageReportOut
from .usage import REQUEST_LOG, area_usage, is_pruned, last_complete_week

log = logging.getLogger(__name__)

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


def _client() -> ProductClient:
    # The workspace is named here, not in CANOPY_HOST, where it would change
    # everything else ace-web signs. A site name is unique only within one.
    host = replace(conf.get_host_config(), workspace=settings.CANOPY_WORKSPACE)
    return ProductClient.from_host(host, manifest_mod.load().product)


def _try(what: str, call: Callable[[], dict]) -> bool:
    try:
        answer = call()
    except ProductError as exc:
        log.warning("canopy report: %s not sent (%s, HTTP %s)", what, exc.code, exc.status)
        return False
    except Exception as exc:  # noqa: BLE001 - its message is not ours to log, so only its class
        log.warning("canopy report: %s not sent (%s)", what, type(exc).__name__)
        return False
    log.info("canopy report: %s sent%s", what, "".join(
        f", {k}={answer[k]}" for k in ("stored", "complete") if k in answer))
    if answer.get("unknown"):
        log.warning("canopy report: %s: canopy keeps no numbers for %d areas it does not hold",
                    what, len(answer["unknown"]))
    return True


def _report(client: ProductClient, payload: dict, areas_version: str) -> dict:
    return client.report_week(
        payload["week_start"],
        {area["key"]: {**area["metrics"], **({"by_actor": area["by_actor"]}
                                             if "by_actor" in area else {})}
         for area in payload["areas"]},
        unmapped_requests=payload["unmapped"].get("requests"), source=payload["source"],
        definitions=payload["definitions"], areas_version=areas_version,
        counted_at=datetime.fromisoformat(payload["generated_at"]), complete=payload["complete"])


def send(weeks: list[date]) -> bool:
    """Send the manifest, then each week. True when nothing failed (or ace-web is
    not set up to sign for canopy, as in local development).

    The manifest goes first because canopy keeps numbers only for areas it holds.
    One failed count or send does not stop the others. A week is skipped, and the log
    says so, when ace-web has no record of it, or when the request log should hold it
    and does not (pruned, or empty: a failure).
    """
    if not conf.is_configured():
        log.warning("canopy report: CANOPY_SIGNING_KEY or CANOPY_BASE_URL is not set, nothing sent")
        return True
    client = _client()
    text = manifest_mod.MANIFEST_PATH.read_text(encoding="utf-8")
    version = manifest_version(text)
    ok = _try("manifest", lambda: client.propose_areas(text))
    for week_start in weeks:
        if is_pruned(week_start):
            log.warning("canopy report: week %s is no longer all in the request log, skipped",
                        week_start)
            continue
        try:
            payload = build_payload(week_start)
        except Exception as exc:  # noqa: BLE001 - as in `_try`
            log.warning("canopy report: week %s not counted, skipped (%s)", week_start,
                        type(exc).__name__)
            ok = False
            continue
        if not has_data(payload):
            if payload["source"] == [REQUEST_LOG]:
                log.warning("canopy report: the request log holds nothing for week %s, skipped",
                            week_start)
                ok = False
            else:
                log.info("canopy report: week %s has no data, skipped", week_start)
            continue
        ok = _try(f"week {week_start}", lambda p=payload: _report(client, p, version)) and ok
    return ok
