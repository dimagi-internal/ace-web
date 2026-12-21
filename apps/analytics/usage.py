"""Weekly per-area usage, aggregate only (`GET /api/analytics/area-usage`).

Two sources, both mapped through `.canopy/product-areas.yaml`:

- `request_log`: `AreaRequest` rows (`middleware.py`). Gives every metric:
  requests, actions (successful state-changing requests), people, sessions,
  errors, error classes and p95 latency.
- `audit_trail`: the audit rows ace-web already keeps (membership, tenancy,
  second-factor, token, run, upload, archive and share records), each mapped to
  an area by the manifest's `events`. Used only for a week the request log has
  no rows for (it started recording later); it can measure `actions` and
  `people` and nothing else, so the other metrics are omitted, not zeroed.

Browser page views (`views`) live in Umami, which ace-web does not read back,
so `views` is omitted.

Counts only: no user ids, emails, names, IPs, slugs, paths or free text.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta

from django.apps import apps as django_apps
from django.utils import timezone

from . import manifest as manifest_mod

#: event key -> (model label, timestamp field, person field). Every key a
#: manifest area lists under `events` must be here (enforced by a test).
AUDIT_SOURCES: dict[str, tuple[str, str, str]] = {
    "audit.membership_change": ("ace_workspaces.MembershipChange", "created_at", "actor_id"),
    "audit.tenancy_change": ("ace_workspaces.TenancyChange", "created_at", "changed_by_id"),
    "audit.mfa_event": ("ace_auth.MfaEvent", "created_at", "actor_id"),
    "audit.token_created": ("ace_auth.PersonalToken", "created_at", "user_id"),
    "audit.run_session": ("ace_sessions.Session", "created_at", "owner_id"),
    "audit.transcript_upload": ("ace_sessions.IngestUpload", "created_at", "uploaded_by_id"),
    "audit.run_archived": ("opps.ArchivedRun", "archived_at", "archived_by_id"),
    "audit.simulation_shared": ("opps.Simulation", "shared_at", "shared_by_id"),
}

TOP_UNMAPPED = 10


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def last_complete_week(today: date | None = None) -> date:
    today = today or timezone.now().astimezone(UTC).date()
    return monday_of(today) - timedelta(days=7)


def _window(week_start: date) -> tuple[datetime, datetime]:
    start = datetime.combine(week_start, time.min, tzinfo=UTC)
    return start, start + timedelta(days=7)


def _p95(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _from_request_log(rows: list[tuple], keys: tuple[str, ...]) -> tuple[dict, dict]:
    per_area: dict[str, dict] = {}
    durations: dict[str, list[int]] = defaultdict(list)
    people: dict[str, set] = defaultdict(set)
    visits: dict[str, set] = defaultdict(set)
    errors: dict[str, Counter] = defaultdict(Counter)
    counts: dict[str, Counter] = defaultdict(Counter)
    unmapped = Counter()
    for area, prefix, is_write, status, duration_ms, error_class, user_id, visit in rows:
        if not area:
            unmapped[prefix or "/"] += 1
            continue
        c = counts[area]
        c["requests"] += 1
        if is_write and status < 400:
            c["actions"] += 1
        if status >= 400:
            c["errors"] += 1
            errors[area][error_class or f"HTTP{status}"] += 1
        durations[area].append(duration_ms)
        if user_id is not None:
            people[area].add(user_id)
        if visit:
            visits[area].add(visit)
    for key in keys:
        c = counts.get(key, Counter())
        metrics: dict = {
            "requests": c["requests"],
            "actions": c["actions"],
            "people": len(people.get(key, ())),
            "sessions": len(visits.get(key, ())),
            "errors": c["errors"],
            "error_classes": dict(sorted(errors.get(key, Counter()).items())),
        }
        if durations.get(key):
            metrics["p95_ms"] = _p95(durations[key])
        per_area[key] = metrics
    top = [{"prefix": p, "requests": n} for p, n in
           sorted(unmapped.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_UNMAPPED]]
    return per_area, {"requests": sum(unmapped.values()), "top_prefixes": top}


def _from_audit_trail(m: manifest_mod.Manifest, start: datetime, end: datetime) -> dict:
    actions: Counter = Counter()
    people: dict[str, set] = defaultdict(set)
    measured: set[str] = set()
    for event, area in m.events.items():
        label, ts_field, person_field = AUDIT_SOURCES[event]
        model = django_apps.get_model(label)
        measured.add(area)
        qs = model.objects.filter(**{f"{ts_field}__gte": start, f"{ts_field}__lt": end})
        for person in qs.values_list(person_field, flat=True):
            actions[area] += 1
            if person is not None:
                people[area].add(person)
    return {key: ({"actions": actions[key], "people": len(people[key])} if key in measured else {})
            for key in m.area_keys}


def area_usage(week_start: date) -> dict:
    from .models import AreaRequest

    m = manifest_mod.load()
    start, end = _window(week_start)
    rows = list(
        AreaRequest.objects.filter(created_at__gte=start, created_at__lt=end).values_list(
            "area", "prefix", "is_write", "status", "duration_ms", "error_class", "user_id", "visit"
        )
    )
    # A recorded area the manifest has since dropped is reported as unmapped.
    known = set(m.area_keys)
    rows = [r if (not r[0] or r[0] in known) else ("", r[0], *r[2:]) for r in rows]
    if rows:
        source = ["request_log"]
        per_area, unmapped = _from_request_log(rows, m.area_keys)
    else:
        source = ["audit_trail"]
        per_area = _from_audit_trail(m, start, end)
        unmapped = {"top_prefixes": []}
    return {
        "product": m.product,
        "week_start": week_start.isoformat(),
        "generated_at": timezone.now().astimezone(UTC).replace(microsecond=0)
        .isoformat().replace("+00:00", "Z"),
        "source": source,
        "areas": [{"key": key, "metrics": per_area[key]} for key in m.area_keys],
        "unmapped": unmapped,
    }
