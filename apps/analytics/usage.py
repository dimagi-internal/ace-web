"""Weekly per-area usage, aggregate only (`GET /api/analytics/area-usage`).

Two sources, both mapped through `.canopy/product-areas.yaml`:

- `request_log`: `AreaRequest` rows (`middleware.py`). Gives every metric:
  requests, actions (successful state-changing requests), people, sessions,
  errors, error classes and p95 latency.
- `audit_trail`: the audit rows ace-web already keeps (membership, tenancy,
  second-factor, token, run, upload, archive and share records), each mapped to
  an area by the manifest's `events`. Used only for a week that ended before the
  request log started; it can measure `actions` and `people` and nothing else, so
  the other metrics are omitted, not zeroed.

`DEFINITIONS` says what each metric counts in each source.

Browser page views (`views`) live in Umami, which ace-web does not read back,
so `views` is omitted.

Counts only: no user ids, emails, names, IPs, slugs, paths or free text.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta

from django.apps import apps as django_apps
from django.conf import settings
from django.utils import timezone

from . import manifest as manifest_mod
from .models import Actor, AreaRequest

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

#: Records that began after what they record did: nothing before is known, so the
#: area is not measured for an earlier week and the week it began in is partial.
#: (The other sources began with the feature they record.)
AUDIT_STARTED: dict[str, datetime] = {
    "audit.membership_change": datetime(2026, 10, 20, 13, 48, tzinfo=UTC),
}

REQUEST_LOG, AUDIT_TRAIL = "request_log", "audit_trail"

#: When production began recording requests (the end of that deploy).
REQUEST_LOG_STARTED = datetime(2026, 12, 21, 15, 44, tzinfo=UTC)

#: What each metric counts, by source; sent to canopy with the numbers. RAISE a
#: metric's `version` whenever its counting below (or in `middleware.py`) changes:
#: canopy does not compare weeks across versions. `actions` and `people` count
#: different things in the two sources, so they never share a version. Error classes
#: are part of `errors`.
DEFINITIONS: dict[str, dict[str, dict]] = {
    AUDIT_TRAIL: {
        "actions": {"version": 1, "means":
                    "Audit records written in the area, such as a membership change, a token "
                    "created, a run started or a transcript uploaded."},
        "people": {"version": 1, "means":
                   "Different accounts named as the one who acted in the area's audit records."},
    },
    REQUEST_LOG: {
        "requests": {"version": 1, "means":
                     "HTTP requests the server answered for the area: page loads, API calls and "
                     "MCP tool calls. Health checks, static files and known bots are left out."},
        "actions": {"version": 2, "means":
                    "POST, PUT, PATCH and DELETE requests to the area answered without an error."},
        "people": {"version": 2, "means":
                   "Different signed-in accounts that made at least one request to the area, in a "
                   "browser or with a token."},
        "sessions": {"version": 1, "means":
                     "Different browser sessions and access tokens that made at least one request "
                     "to the area."},
        "errors": {"version": 1, "means":
                   "Requests to the area answered with a 4xx or 5xx status, refusals included."},
        "p95_ms": {"version": 1, "means":
                   "The server time 95% of the area's requests finished within, in milliseconds."},
    },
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


def source_of(week_start: date) -> str:
    """Which record counts this week: decided by when the request log started, never by
    it being empty, so a log that recorded nothing is not papered over."""
    return AUDIT_TRAIL if _window(week_start)[1] <= REQUEST_LOG_STARTED else REQUEST_LOG


def is_pruned(week_start: date) -> bool:
    """Some of the week's request-log rows are past the retention window."""
    kept_from = timezone.now() - timedelta(days=int(settings.ANALYTICS_RETENTION_DAYS))
    return source_of(week_start) == REQUEST_LOG and _window(week_start)[0] < kept_from


def _is_complete(week_start: date, counted_at: datetime) -> bool:
    start, end = _window(week_start)
    began = ([REQUEST_LOG_STARTED] if source_of(week_start) == REQUEST_LOG
             else list(AUDIT_STARTED.values()))
    return (end <= counted_at and not is_pruned(week_start)
            and not any(start < at < end for at in began))


def _p95(values: list[int]) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


#: The metrics an area's numbers are split by actor for.
SPLIT = ("requests", "actions", "people", "sessions", "errors")


def _by_actor(rows: list[tuple], keys: tuple[str, ...]) -> dict[str, dict]:
    """{area: {person, agent}}: the same count over each side's rows. Empty when any
    row predates `actor`. An `unclear` row is in the total and in neither part."""
    if not all(r[-1] for r in rows):
        return {}
    parts = {who: _from_request_log([r for r in rows if r[-1] == who], keys)[0]
             for who in (Actor.PERSON.value, Actor.AGENT.value)}
    return {key: {who: {m: per_area[key][m] for m in SPLIT} for who, per_area in parts.items()}
            for key in keys}


def _from_request_log(rows: list[tuple], keys: tuple[str, ...]) -> tuple[dict, dict]:
    per_area: dict[str, dict] = {}
    durations: dict[str, list[int]] = defaultdict(list)
    people: dict[str, set] = defaultdict(set)
    visits: dict[str, set] = defaultdict(set)
    errors: dict[str, Counter] = defaultdict(Counter)
    counts: dict[str, Counter] = defaultdict(Counter)
    unmapped = Counter()
    for area, prefix, is_write, status, duration_ms, error_class, user_id, visit, _who in rows:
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
        if event in AUDIT_STARTED and end <= AUDIT_STARTED[event]:
            continue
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
    m = manifest_mod.load()
    start, end = _window(week_start)
    counted_at = timezone.now().astimezone(UTC)
    source = source_of(week_start)
    split: dict[str, dict] = {}
    if source == REQUEST_LOG:
        rows = list(
            AreaRequest.objects.filter(created_at__gte=start, created_at__lt=end).values_list(
                "area", "prefix", "is_write", "status", "duration_ms", "error_class", "user_id",
                "visit", "actor"
            )
        )
        # A recorded area the manifest has since dropped is reported as unmapped.
        known = set(m.area_keys)
        rows = [r if (not r[0] or r[0] in known) else ("", r[0], *r[2:]) for r in rows]
        per_area, unmapped = _from_request_log(rows, m.area_keys)
        split = _by_actor(rows, m.area_keys)
    else:
        per_area = _from_audit_trail(m, start, end)
        unmapped = {"top_prefixes": []}
    sent = {metric for metrics in per_area.values() for metric in metrics}
    return {
        "product": m.product,
        "week_start": week_start.isoformat(),
        "generated_at": counted_at.isoformat().replace("+00:00", "Z"),
        "complete": _is_complete(week_start, counted_at),
        "source": [source],
        "definitions": {k: d for k, d in DEFINITIONS[source].items() if k in sent},
        "areas": [{"key": key, "metrics": per_area[key],
                   **({"by_actor": split[key]} if key in split else {})} for key in m.area_keys],
        "unmapped": unmapped,
    }
