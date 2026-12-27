"""A failed Drive read must never read as "there is nothing here".

Each surface is driven through its real endpoint with a Drive that fails, and
again with a Drive that is healthy and truly empty: the two must differ.
"""
from __future__ import annotations

import logging

import pytest
import yaml
from django.contrib.auth import get_user_model

from apps.opps.tests.fixtures.fake_drive import FakeDriveClient
from apps.workspaces.models import Workspace, WorkspaceMembership

User = get_user_model()


class FlakyDrive(FakeDriveClient):
    """A fake Drive with the real client's bulk reads, and reads that can fail."""

    def __init__(self):
        super().__init__()
        self.down = False
        self.broken: set[str] = set()

    def _check(self, file_id: str) -> None:
        if self.down or file_id in self.broken:
            raise TimeoutError("The read operation timed out")

    def list_files(self, folder_id, recursive=False, page_size=100):
        self._check(folder_id)
        return super().list_files(folder_id, recursive=recursive, page_size=page_size)

    def get_content(self, file_id, mime_type, *, export_as=None):
        self._check(file_id)
        return super().get_content(file_id, mime_type, export_as=export_as)

    def find_in_folders(self, parent_ids, name):
        self._check("")
        return {
            pid: next((f for f in super(FlakyDrive, self).list_files(pid) if f.name == name), None)
            for pid in parent_ids
        }

    def get_contents(self, specs):
        # Like GoogleDriveClient: one failed body is omitted, never raised.
        out = {}
        for file_id, mime in specs:
            try:
                out[file_id] = self.get_content(file_id, mime).content
            except TimeoutError:
                continue
        return out


STATE = yaml.safe_dump({
    "phases": {"design": {"status": "done", "products": {
        "pdd": {"title": "The design", "file_id": "fake-pdd"}}}},
})
DECISIONS = yaml.safe_dump({"decisions": [
    {"id": "d1", "phase": "1-design", "question": "Q?", "ai_default": "A"}]})


def _tree() -> dict:
    run = {"run_state.yaml": STATE, "decisions.yaml": DECISIONS}
    return {"ACE": {
        "alpha": {"opp.yaml": "display_name: Alpha", "runs": {
            "20260101-0900": dict(run), "20260102-0900": dict(run)}},
        "beta": {"opp.yaml": "display_name: Beta", "runs": {"20260103-0900": dict(run)}},
        "new": {"idea.md": "an idea", "runs": {}},
    }}


def _signed_in(client, role):
    user = User.objects.create_user(email=f"{role}@example.org")
    ws = Workspace.objects.create(slug="ws-drive", display_name="WS", created_by=user)
    WorkspaceMembership.objects.create(workspace=ws, user=user, role=role)
    client.force_login(user)
    return client, ws, user


@pytest.fixture
def member_client(db):
    from django.test import Client

    return _signed_in(Client(), "editor")


@pytest.fixture
def owner_client(db, client):
    return _signed_in(client, "owner")


@pytest.fixture(autouse=True)
def _clear_cache():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def site(member_client, monkeypatch):
    """``(client, workspace, drive)`` over a healthy Drive."""
    client, workspace, _user = member_client
    drive = FlakyDrive.from_tree(_tree())
    workspace.drive_root_folder_id = drive.folder_id("ACE")
    workspace.save()
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client",
                        lambda workspace=None, on_behalf_of=None: drive)
    return client, workspace, drive


def _opps(ws):
    return f"/api/w/{ws.slug}/opps"


def _summary(ws, slug="alpha", run="20260102-0900"):
    return f"/api/opps/public/{ws.slug}/{slug}/runs/{run}/summary"


def _assert_says_unreadable(resp):
    assert resp.status_code == 503, resp.content
    body = resp.json()
    assert body["extras"]["code"] == "drive_unreadable"
    assert "does not mean" in body["detail"]
    assert "ry again" in body["detail"]
    assert "timed out" not in resp.content.decode()  # no internals to a partner


# --- everything down ---------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("path", [
    "", "/alpha", "/alpha?run_id=20260102-0900", "/alpha/runs",
    "/alpha/runs/20260102-0900", "/alpha/scorecard",
])
def test_drive_down_is_an_error_not_an_empty_answer(site, path):
    client, ws, drive = site
    drive.down = True
    _assert_says_unreadable(client.get(_opps(ws) + path))


@pytest.mark.django_db
def test_drive_down_on_the_partner_page_is_an_error_not_a_404(site, client):
    _, ws, drive = site
    drive.down = True
    _assert_says_unreadable(client.get(_summary(ws)))


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["", "/alpha", "/alpha/runs", "public summary", "public lineage"])
def test_a_missing_credential_is_unreadable_too(site, monkeypatch, path):
    from apps.service_accounts.exceptions import ServiceAccountNotFound

    client, ws, _ = site

    def _none(workspace=None, on_behalf_of=None):
        raise ServiceAccountNotFound("Service account 'ace-drive' not found or inactive")

    monkeypatch.setattr("apps.opps.drive_client.get_drive_client", _none)
    url = _opps(ws) + path
    if path.startswith("public"):
        url = _summary(ws).replace("/summary", "/" + path.split()[1])
    _assert_says_unreadable(client.get(url))


# --- a true empty still reads as empty ---------------------------------------


@pytest.mark.django_db
def test_a_true_empty_still_reads_as_empty(site, monkeypatch):
    client, ws, _ = site
    empty = FlakyDrive.from_tree({"ACE": {}})
    ws.drive_root_folder_id = empty.folder_id("ACE")
    ws.save()
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client",
                        lambda workspace=None, on_behalf_of=None: empty)
    resp = client.get(_opps(ws))
    assert resp.status_code == 200
    assert resp.json()["items"] == [] and resp.json()["total"] == 0


@pytest.mark.django_db
def test_an_opp_with_no_runs_and_a_run_that_does_not_exist(site):
    client, ws, _ = site
    resp = client.get(_opps(ws) + "/new/runs")
    assert resp.status_code == 200 and resp.json()["items"] == []
    assert client.get(_opps(ws) + "/alpha/runs/20990101-0000").status_code == 404
    assert client.get(_opps(ws) + "/nope").status_code == 404
    assert client.get(_summary(ws, run="20990101-0000")).status_code == 404


@pytest.mark.django_db
def test_a_healthy_read_carries_no_warning(site):
    client, ws, _ = site
    cards = client.get(_opps(ws)).json()["items"]
    assert {c["slug"] for c in cards} == {"alpha", "beta", "new"}
    assert not [c for c in cards if c["status"] == "error"]
    assert not client.get(_opps(ws) + "/alpha").json()["drive_incomplete"]
    assert "unreadable" not in client.get(_summary(ws)).json()


# --- part of Drive down ------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("broken", ["ACE/alpha", "ACE/alpha/runs", "ACE/alpha/opp.yaml"])
def test_one_unreadable_opp_stays_on_the_list_and_heals(site, broken):
    client, ws, drive = site
    drive.broken = {drive.file_id(broken)}
    cards = {c["slug"]: c for c in client.get(_opps(ws)).json()["items"]}
    assert cards["alpha"]["status"] == "error"
    assert cards["beta"]["status"] != "error"
    # The card cache never expires: a half-read card must not be stored.
    from django.core.cache import cache

    drive.broken = set()
    _forget_drive_ttl(cache)
    cards = {c["slug"]: c for c in client.get(_opps(ws)).json()["items"]}
    assert cards["alpha"]["status"] != "error"
    assert cards["alpha"]["run_count"] == 2


def _forget_drive_ttl(cache) -> None:
    """Drop the 30s Drive entries only; the long-lived snapshot entries stay."""
    for raw in list(cache._cache):
        if ":drive:" in raw:
            cache.delete(raw.split(":", 2)[2])


@pytest.mark.django_db
def test_a_run_whose_state_cannot_be_read_is_listed_as_unreadable(site):
    client, ws, drive = site
    drive.broken = {drive.file_id("ACE/alpha/runs/20260102-0900/run_state.yaml")}
    rows = {r["run_id"]: r for r in client.get(_opps(ws) + "/alpha/runs").json()["items"]}
    assert rows["20260102-0900"]["unreadable"] is True
    assert rows["20260102-0900"]["folder_id"]
    assert rows["20260101-0900"]["unreadable"] is False
    # Opening it is "could not read", not "no such run".
    _assert_says_unreadable(client.get(_opps(ws) + "/alpha?run_id=20260102-0900"))
    assert client.get(_opps(ws) + "/alpha?run_id=20260101-0900").status_code == 200


@pytest.mark.django_db
def test_a_half_read_run_page_says_so_and_is_not_cached(site):
    client, ws, drive = site
    drive.broken = {drive.file_id("ACE/alpha/runs/20260102-0900/decisions.yaml")}
    url = _opps(ws) + "/alpha?run_id=20260102-0900"
    body = client.get(url).json()
    assert body["drive_incomplete"] is True
    assert body["current_run"]["decisions"] == []
    drive.broken = set()
    body = client.get(url).json()
    assert body["drive_incomplete"] is False
    assert len(body["current_run"]["decisions"]) == 1


@pytest.mark.django_db
def test_partner_page_without_its_run_state_does_not_say_not_created(site, client):
    """The reported bug: every section comes from run_state.yaml, so when only
    that read fails the page drew every row as "Not created"."""
    _, ws, drive = site
    drive.broken = {drive.file_id("ACE/alpha/runs/20260102-0900/run_state.yaml")}
    _assert_says_unreadable(client.get(_summary(ws)))


@pytest.mark.django_db
def test_partner_page_with_a_mangled_run_state_does_not_say_not_created(site, client):
    _, ws, drive = site
    run = "ACE/alpha/runs/20260102-0900/run_state.yaml"
    drive._nodes_by_id[drive.file_id(run)].body = "phases: {design: [unclosed"
    _assert_says_unreadable(client.get(_summary(ws)))


@pytest.mark.django_db
def test_an_outage_stops_the_list_instead_of_timing_out_on_every_opp(site):
    client, ws, drive = site
    drive.broken = {drive.file_id(f"ACE/{s}") for s in ("alpha", "beta", "new")}
    _assert_says_unreadable(client.get(_opps(ws)))


@pytest.mark.django_db
def test_partner_page_names_the_sections_it_could_not_read(site, client):
    _, ws, drive = site
    drive.broken = {drive.file_id("ACE/alpha/runs/20260102-0900/decisions.yaml")}
    body = client.get(_summary(ws)).json()
    assert body["unreadable"] == ["decisions"]
    assert body["design"]["docs"]  # what could be read is still shown
    drive.broken = set()
    body = client.get(_summary(ws)).json()  # not held by the 60s cache
    assert "unreadable" not in body and body["decisions"]


@pytest.mark.django_db
def test_lineage_does_not_answer_from_a_failed_read(site, client):
    _, ws, drive = site
    drive.down = True
    _assert_says_unreadable(client.get(_summary(ws).replace("/summary", "/lineage")))


# --- noticed before a partner notices ----------------------------------------


def _errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR
            and r.name == "apps.opps.drive_health"]


@pytest.mark.django_db
def test_every_failure_shown_is_logged_at_error(site, client, caplog):
    member, ws, drive = site
    drive.broken = {drive.file_id("ACE/alpha/runs/20260102-0900/decisions.yaml")}
    client.get(_summary(ws))
    assert len(_errors(caplog)) == 1
    caplog.clear()
    drive.down = True
    member.get(_opps(ws) + "/beta/runs")
    assert len(_errors(caplog)) == 1


@pytest.mark.django_db
def test_the_ten_minute_sweep_reads_drive(owner_client, monkeypatch, caplog):
    """Nobody has to open a page for an outage to be recorded."""
    client, ws, _ = owner_client
    drive = FlakyDrive.from_tree(_tree())
    ws.drive_root_folder_id = drive.folder_id("ACE")
    ws.save()
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client",
                        lambda workspace=None, on_behalf_of=None: drive)
    monkeypatch.setattr("apps.canopy.run_continue.continue_ended_runs",
                        lambda ws: {"continued": [], "skipped": [], "failed": []})
    url = f"/api/w/{ws.slug}/sessions/continue-ended"
    assert client.post(url).status_code == 200
    assert _errors(caplog) == []
    drive.down = True
    assert client.post(url).status_code == 200  # the sweep still does its own job
    assert len(_errors(caplog)) == 1
