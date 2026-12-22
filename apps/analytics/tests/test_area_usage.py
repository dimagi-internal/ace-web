"""The request recorder and GET /api/analytics/area-usage."""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.analytics import usage
from apps.analytics.models import AreaRequest
from apps.analytics.usage import area_usage, last_complete_week, monday_of

User = get_user_model()

URL = "/api/analytics/area-usage"
BROWSER = "Mozilla/5.0 (X11; Linux x86_64) Chrome/130"
METRIC_KEYS = {"requests", "actions", "people", "sessions", "errors", "error_classes",
               "p95_ms", "views"}


@pytest.fixture(autouse=True)
def log_since_long_ago(monkeypatch):
    monkeypatch.setattr(usage, "REQUEST_LOG_STARTED", datetime(2026, 1, 1, tzinfo=UTC))


@pytest.fixture
def audit_weeks(monkeypatch):
    """The last week ended before the request log started."""
    monkeypatch.setattr(usage, "REQUEST_LOG_STARTED", timezone.now())


@pytest.fixture
def recording(settings):
    settings.ANALYTICS_RECORD_REQUESTS = True


@pytest.fixture
def staff_client(db, client):
    user = User.objects.create_user(email="staff@example.com")
    user.is_staff = True
    user.save()
    client.force_login(user)
    return client


def _row(area="opp-workbench", when=None, **kw):
    defaults = dict(created_at=when or _in_last_week(), area=area, prefix="", is_write=False,
                    status=200, duration_ms=100, error_class="", user_id=None, visit="",
                    actor="person")
    defaults.update(kw)
    return AreaRequest.objects.create(**defaults)


def _in_last_week(hours=12):
    start = datetime.combine(last_complete_week(), datetime.min.time(), tzinfo=UTC)
    return start + timedelta(hours=hours)


# --- the recorder ---------------------------------------------------------------


def test_recorder_maps_a_request_to_its_area(db, client, recording):
    user = User.objects.create_user(email="member@example.com")
    client.force_login(user)
    client.get("/api/w/some-ws/opps", HTTP_USER_AGENT=BROWSER)
    row = AreaRequest.objects.get()
    assert row.area == "opp-workbench"
    assert row.prefix == ""
    assert row.user_id == user.pk
    assert row.status == 404  # not a member: 404, still counted
    assert row.error_class == "HTTP404"
    assert len(row.visit) == 16
    assert not row.is_write


def test_recorder_keeps_only_an_identifier_free_prefix_when_unmapped(db, client, recording):
    client.get("/api/not-a-thing/someone@example.org/secret-token", HTTP_USER_AGENT=BROWSER)
    row = AreaRequest.objects.get()
    assert row.area == ""
    assert row.prefix == "/api/*/"


@pytest.mark.parametrize(("path", "ua"), [
    ("/api/health", BROWSER),
    ("/static/app.js", BROWSER),
    ("/assets/index.js", BROWSER),
    ("/api/analytics/area-usage", BROWSER),
    ("/api/w/ws/opps", "ELB-HealthChecker/2.0"),
    ("/api/w/ws/opps", "Mozilla/5.0 (compatible; Googlebot/2.1)"),
])
def test_recorder_skips_probes_static_bots_and_itself(db, client, recording, path, ua):
    client.get(path, HTTP_USER_AGENT=ua)
    assert not AreaRequest.objects.exists()


def test_recorder_is_off_when_disabled(db, client, settings):
    settings.ANALYTICS_RECORD_REQUESTS = False
    client.get("/api/w/ws/opps", HTTP_USER_AGENT=BROWSER)
    assert not AreaRequest.objects.exists()


def test_recorder_names_the_exception_class_of_an_unhandled_error(db, client, recording,
                                                                   monkeypatch):
    from apps.system import api as system_api

    def boom():
        raise TimeoutError("upstream said something with an id in it")

    monkeypatch.setattr(system_api, "get_system_overview", boom)
    user = User.objects.create_user(email="staff2@example.com")
    client.force_login(user)
    client.get("/api/system/overview", HTTP_USER_AGENT=BROWSER)
    row = AreaRequest.objects.get()
    assert row.area == "system-overview"
    assert row.status == 500
    assert row.error_class == "TimeoutError"


def test_a_recording_failure_never_fails_the_request(db, client, recording, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(AreaRequest.objects, "create", broken)
    response = client.get("/api/health", HTTP_USER_AGENT=BROWSER)
    assert response.status_code in (200, 503)
    response = client.get("/api/w/ws/opps", HTTP_USER_AGENT=BROWSER)
    assert response.status_code == 401


def test_a_signed_in_browser_is_a_person(db, client, recording):
    client.force_login(User.objects.create_user(email="member@example.com"))
    client.get("/api/w/ws/opps", HTTP_USER_AGENT=BROWSER)
    assert AreaRequest.objects.get().actor == "person"


def test_a_token_and_a_cookie_traded_for_one_are_an_agent(db, client, recording):
    from django.test import Client

    from apps.auth.models import PersonalToken

    user = User.objects.create_user(email="member@example.com")
    raw, _token = PersonalToken.create_for_user(user=user, label="cli")
    client.get("/api/w/ws/opps", HTTP_AUTHORIZATION=f"Bearer {raw}")
    client.get("/api/w/ws/opps", HTTP_AUTHORIZATION="Bearer refused")
    traded = Client()
    traded.post("/api/auth/pat-to-session", HTTP_AUTHORIZATION=f"Bearer {raw}")
    traded.get("/api/w/ws/opps", HTTP_USER_AGENT=BROWSER)
    assert list(AreaRequest.objects.values_list("actor", flat=True)) == ["agent"] * 4


def test_a_request_nobody_signed_in_to_make_is_unclear(db, client, recording):
    client.get("/api/opps/public/ws/o/runs/r/summary", HTTP_USER_AGENT=BROWSER)
    assert AreaRequest.objects.get().actor == "unclear"


# --- the report -----------------------------------------------------------------


def test_report_counts_per_area_from_the_request_log(db):
    for i in range(20):
        _row(duration_ms=(i + 1) * 10, user_id=1 + i % 2, visit=f"v{i % 3}")
    _row(is_write=True, status=201, user_id=1)
    _row(is_write=True, status=403, error_class="HTTP403", user_id=3)
    _row(area="videos", status=500, error_class="TimeoutError")
    _row(area="", prefix="/foo/")
    _row(area="", prefix="/foo/")
    _row(area="retired-area")  # an area the manifest dropped: reported as unmapped
    _row(when=_in_last_week(24 * 8))  # the following week: not counted

    report = area_usage(last_complete_week())
    assert report["source"] == ["request_log"]
    areas = {a["key"]: a["metrics"] for a in report["areas"]}
    wb = areas["opp-workbench"]
    assert wb["requests"] == 22
    assert wb["actions"] == 1
    assert wb["people"] == 3
    assert wb["sessions"] == 3
    assert wb["errors"] == 1
    assert wb["error_classes"] == {"HTTP403": 1}
    assert wb["p95_ms"] == 190
    assert areas["videos"]["error_classes"] == {"TimeoutError": 1}
    assert areas["simulations"] == {"requests": 0, "actions": 0, "people": 0, "sessions": 0,
                                    "errors": 0, "error_classes": {}}
    assert report["unmapped"]["requests"] == 3
    assert report["unmapped"]["top_prefixes"][0] == {"prefix": "/foo/", "requests": 2}


def test_report_splits_people_from_agents(db):
    _row(user_id=1, visit="a", is_write=True)
    _row(user_id=1, visit="b", actor="agent")  # the same person's token
    _row(user_id=2, visit="b", actor="agent", status=500, error_class="TimeoutError")
    _row(actor="unclear", status=401, error_class="HTTP401")
    area = next(a for a in area_usage(last_complete_week())["areas"] if a["key"] == "opp-workbench")
    assert area["by_actor"] == {
        "person": {"requests": 1, "actions": 1, "people": 1, "sessions": 1, "errors": 0},
        "agent": {"requests": 2, "actions": 0, "people": 2, "sessions": 1, "errors": 1}}
    metrics = area["metrics"]
    assert (metrics["requests"], metrics["people"], metrics["errors"]) == (4, 2, 2)
    for metric in ("requests", "actions", "errors"):
        assert sum(p[metric] for p in area["by_actor"].values()) <= metrics[metric]
    for metric in ("people", "sessions"):
        assert max(p[metric] for p in area["by_actor"].values()) <= metrics[metric]


def test_a_week_with_any_row_from_before_the_split_is_not_split(db):
    _row()
    _row(area="videos", actor="")
    assert not any("by_actor" in a for a in area_usage(last_complete_week())["areas"])


def test_every_metric_sent_has_a_definition(db, monkeypatch):
    _row()
    for started in (usage.REQUEST_LOG_STARTED, timezone.now()):  # request log, then audit trail
        monkeypatch.setattr(usage, "REQUEST_LOG_STARTED", started)
        report = area_usage(last_complete_week())
        # Error classes are part of `errors`; canopy takes no definition of their own.
        sent = {m for a in report["areas"] for m in a["metrics"]} - {"error_classes"}
        assert sent and set(report["definitions"]) == sent
        for definition in report["definitions"].values():
            assert definition["version"] >= 1
            assert 0 < len(definition["means"]) <= 300
            assert not set("@\n") & set(definition["means"])


def test_the_two_sources_never_share_a_version():
    audit, log = usage.DEFINITIONS["audit_trail"], usage.DEFINITIONS["request_log"]
    assert {m: (audit[m]["version"], log[m]["version"]) for m in audit} == {
        "actions": (1, 2), "people": (1, 2)}


def test_the_week_the_request_log_started_in_is_partial(db, monkeypatch):
    _row(when=_in_last_week(100))
    monkeypatch.setattr(usage, "REQUEST_LOG_STARTED", _in_last_week(99))
    report = area_usage(last_complete_week())
    assert (report["source"], report["complete"]) == (["request_log"], False)


def test_a_whole_week_is_complete_and_the_current_one_is_not(db):
    assert area_usage(last_complete_week())["complete"] is True
    assert area_usage(last_complete_week() + timedelta(days=7))["complete"] is False


def test_a_pruned_week_is_partial(db, settings):
    settings.ANALYTICS_RETENTION_DAYS = 7
    assert usage.is_pruned(last_complete_week())
    assert area_usage(last_complete_week())["complete"] is False


@pytest.mark.parametrize(("week", "metrics", "complete"), [
    (date(2026, 10, 12), {}, True),  # before memberships were audited: not known, not zero
    (date(2026, 10, 19), {"actions": 0, "people": 0}, False),
    (date(2026, 10, 26), {"actions": 0, "people": 0}, True),
])
def test_an_audit_record_that_began_later(db, audit_weeks, week, metrics, complete):
    report = area_usage(week)
    areas = {a["key"]: a["metrics"] for a in report["areas"]}
    assert (areas["workspaces"], report["complete"]) == (metrics, complete)
    assert areas["tokens"] == {"actions": 0, "people": 0}


def test_report_counts_a_week_before_the_request_log_from_the_audit_trail(db, audit_weeks):
    from apps.auth.models import PersonalToken
    from apps.workspaces.models import MembershipChange, Workspace

    user = User.objects.create_user(email="owner@example.com")
    ws = Workspace.objects.create(slug="ws-one", display_name="Workspace One",
                                 drive_root_folder_id="folder1", created_by=user)
    change = MembershipChange.objects.create(workspace=ws, action=MembershipChange.INVITE_SENT,
                                             email="invitee@example.org", actor=user)
    MembershipChange.objects.filter(pk=change.pk).update(created_at=_in_last_week())
    _raw, token = PersonalToken.create_for_user(user=user, label="cli")
    PersonalToken.objects.filter(pk=token.pk).update(created_at=_in_last_week())

    report = area_usage(last_complete_week())
    assert report["source"] == ["audit_trail"]
    areas = {a["key"]: a["metrics"] for a in report["areas"]}
    assert areas["workspaces"] == {"actions": 1, "people": 1}
    assert areas["tokens"] == {"actions": 1, "people": 1}
    assert areas["run-launch"] == {"actions": 0, "people": 0}
    assert areas["opp-workbench"] == {}  # nothing measures it before the request log
    assert "requests" not in report["unmapped"]


def test_last_complete_week_is_the_previous_monday():
    assert last_complete_week(date(2026, 12, 21)) == date(2026, 12, 14)  # a Monday
    assert last_complete_week(date(2026, 12, 27)) == date(2026, 12, 14)  # a Sunday
    assert monday_of(date(2026, 12, 17)) == date(2026, 12, 14)


# --- the endpoint ---------------------------------------------------------------


def test_endpoint_shape(staff_client):
    _row(user_id=7, visit="abc")
    response = staff_client.get(URL)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"product", "week_start", "generated_at", "complete", "source",
                         "definitions", "areas", "unmapped"}
    assert body["product"] == "ace-web"
    assert body["week_start"] == last_complete_week().isoformat()
    assert body["generated_at"].endswith("Z")
    for area in body["areas"]:
        assert set(area) == {"key", "metrics", "by_actor"}
        assert set(area["metrics"]) <= METRIC_KEYS
        assert "p95_ms" not in area["metrics"] or area["metrics"]["requests"] > 0
    assert set(body["unmapped"]) <= {"requests", "top_prefixes"}


def test_endpoint_takes_any_day_of_the_week(staff_client):
    day = last_complete_week() + timedelta(days=3)
    body = staff_client.get(URL, {"week": day.isoformat()}).json()
    assert body["week_start"] == last_complete_week().isoformat()


def test_endpoint_refuses_a_future_week(staff_client):
    future = (timezone.now() + timedelta(days=21)).date().isoformat()
    assert staff_client.get(URL, {"week": future}).status_code == 422
    assert staff_client.get(URL, {"week": "not-a-date"}).status_code == 422


def test_endpoint_needs_sign_in(db, client):
    assert client.get(URL).status_code == 401


def test_endpoint_is_staff_only(db, client, settings):
    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["example.com"]
    outsider = User.objects.create_user(email="reviewer@example.org")
    client.force_login(outsider)
    assert client.get(URL).status_code == 403


def test_endpoint_accepts_a_personal_token(db, client, settings):
    from apps.auth.models import PersonalToken

    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["example.com"]
    agent = User.objects.create_user(email="agent@example.com")
    raw, _token = PersonalToken.create_for_user(user=agent, label="weekly pull")
    response = client.get(URL, HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert response.status_code == 200


def test_no_identifying_value_can_appear(staff_client, db, recording):
    """Drive real requests full of identifiers through the recorder, then check
    none of them reaches the report."""
    secrets_ = ["someone@example.org", "partner-workspace-slug", "opp-slug-xyz",
                "run-20261215-abc", "invite-token-zzz", "10.1.2.3", "Some Person"]
    member = User.objects.create_user(email=secrets_[0], display_name=secrets_[6])
    from django.test import Client

    c = Client(REMOTE_ADDR=secrets_[5])
    c.force_login(member)
    c.get(f"/api/w/{secrets_[1]}/opps/{secrets_[2]}/runs/{secrets_[3]}?q={secrets_[0]}",
          HTTP_USER_AGENT=BROWSER)
    c.get(f"/invite/{secrets_[4]}", HTTP_USER_AGENT=BROWSER)
    c.get(f"/{secrets_[4]}/{secrets_[1]}", HTTP_USER_AGENT=BROWSER)
    AreaRequest.objects.update(created_at=_in_last_week())
    assert AreaRequest.objects.count() == 3

    text = json.dumps(staff_client.get(URL).json())
    for value in secrets_ + [str(member.pk) + '"']:
        assert value not in text, f"{value!r} leaked into the report"
