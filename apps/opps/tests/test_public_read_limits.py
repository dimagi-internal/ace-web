"""Anonymous reads of the public run pages are rate-limited per IP, and only a
signed-in caller may skip the caches with ``?force=1``.

Run ids are minute timestamps, so the summary URL is guessable; the limit stops
a script walking them, and is far above what real reviewers do. Signed-in
callers (people, and agents with a PAT) are never limited here.
"""
import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.opps import api as opps_api
from apps.workspaces.models import Workspace

SUMMARY = "/api/opps/public/limits-ws/some-opp/runs/20261201-1200/summary"


@pytest.fixture
def wired(db, monkeypatch):
    user = get_user_model().objects.create_user(email="limits@example.org")
    Workspace.objects.create(slug="limits-ws", display_name="Limits",
                             drive_root_folder_id="root", created_by=user)
    seen = {"bypass": []}

    class _Cached:
        def __init__(self, inner, bypass=False):
            seen["bypass"].append(bypass)
            self.read_failures = []

    monkeypatch.setattr("apps.opps.drive_health.CachedDriveClient", _Cached)
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client", lambda **kw: object())
    monkeypatch.setattr("apps.opps.summary.build_summary_payload",
                        lambda *a, **kw: {"ok": True})
    return user, seen


def test_anonymous_reads_stop_at_the_per_ip_limit(wired, monkeypatch):
    monkeypatch.setattr(opps_api, "PUBLIC_READ_LIMIT", 3)
    c = Client()
    codes = [c.get(SUMMARY, HTTP_X_FORWARDED_FOR="203.0.113.5, 10.0.0.1").status_code
             for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    # Another client is unaffected.
    assert c.get(SUMMARY, HTTP_X_FORWARDED_FOR="198.51.100.9, 10.0.0.1").status_code == 200


def test_signed_in_reads_are_not_limited(wired, monkeypatch):
    user, _ = wired
    monkeypatch.setattr(opps_api, "PUBLIC_READ_LIMIT", 1)
    c = Client()
    c.force_login(user)
    assert all(c.get(SUMMARY).status_code == 200 for _ in range(3))


def test_force_is_ignored_for_an_anonymous_reader(wired):
    _, seen = wired
    Client().get(SUMMARY + "?force=1")
    assert seen["bypass"] == [False]


def test_force_still_works_for_a_signed_in_reader(wired):
    user, seen = wired
    c = Client()
    c.force_login(user)
    c.get(SUMMARY + "?force=1")
    assert seen["bypass"] == [True]


def test_lineage_reads_share_the_anonymous_budget(wired, monkeypatch):
    monkeypatch.setattr(opps_api, "PUBLIC_READ_LIMIT", 2)
    monkeypatch.setattr("apps.opps.decision_lineage.load_chain", lambda *a, **kw: [])
    c = Client()
    xff = {"HTTP_X_FORWARDED_FOR": "203.0.113.7, 10.0.0.1"}
    lineage = SUMMARY.replace("/summary", "/lineage")
    assert c.get(SUMMARY, **xff).status_code == 200
    assert c.get(lineage, **xff).status_code == 404  # no chain: a 404, but counted
    assert c.get(lineage, **xff).status_code == 429
