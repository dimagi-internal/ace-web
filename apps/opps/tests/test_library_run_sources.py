"""PovGrad library → ACE run: instrument source files and named links (library 2.5.0).

A ``[FIXED]`` instrument is digitised from its published file, and ACE's build
halts when that file is not in the opp's ``inputs/`` (pdd-to-deliver-app
Step 4k; run trickleup-povgrad/20261217-0038 halted on the Nigeria 2018 PPI).
The start-run payload names each file (``source_files``); the endpoint copies
it from the library's Drive folder.
"""
from __future__ import annotations

import pytest

from apps.opps.library_run import LIBRARY_SOURCE
from apps.opps.tests.fixtures.fake_drive import FakeDriveClient
from apps.opps.tests.test_library_run import LINK_URL, _login, _payload, _post
from apps.sessions.models import Session

PPI_NAME = "Nigeria 2018 PPI Scorecards and Look-up Tables (IPA, from povertyindex.org).xlsx"


@pytest.fixture(autouse=True)
def _clear_cache():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def ws(db):
    from django.contrib.auth import get_user_model

    from apps.workspaces.models import Workspace

    return Workspace.objects.create(
        slug="ws1", display_name="WS1", drive_root_folder_id="folder-1",
        created_by=get_user_model().objects.create_user(email="creator@example.com"),
    )


@pytest.fixture
def drive(monkeypatch, settings):
    drive = FakeDriveClient.from_tree({
        "ACE": {"opp-1": {"opp.yaml": "slug: opp-1\n"}},
        "Library": {PPI_NAME: "scorecard bytes"},
        "Elsewhere": {"private.xlsx": "not the library's"},
    })
    settings.LIBRARY_SOURCE_FOLDER_IDS = [drive.folder_id("Library")]
    monkeypatch.setattr(
        "apps.opps.access.resolve_ace_root_folder_id", lambda w: drive.folder_id("ACE"))
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client", lambda workspace: drive)
    monkeypatch.setattr("apps.canopy.run_dispatch.preflight_run_actor", lambda email: None)
    monkeypatch.setattr("apps.canopy.run_dispatch.start_turn", lambda mid, **kw: None)
    return drive


def _file_id(drive, folder: str, name: str) -> str:
    return next(f.id for f in drive.list_files(drive.folder_id(folder)) if f.name == name)


def _source(drive, folder="Library", name=PPI_NAME) -> dict:
    return {"block": "instrument.ppi", "title": "Poverty Probability Index (PPI), Nigeria 2018",
            "drive_file_id": _file_id(drive, folder, name), "name": name}


def _inputs(drive) -> list:
    opp = drive.folder_id("ACE/opp-1")
    if not any(f.name == "inputs" for f in drive.list_files(opp)):
        return []
    return drive.list_files(drive.folder_id("ACE/opp-1/inputs"))


@pytest.mark.django_db
def test_run_copies_each_instrument_source_file_into_inputs(client, ws, drive):
    _login(client, ws, "e@example.com", "editor")
    r = _post(client, _payload(source_files=[_source(drive)]))
    assert r.status_code == 202, r.content
    files = {f.name: f for f in _inputs(drive)}
    # the published file keeps its name: ACE matches the instrument to it by name
    assert PPI_NAME in files
    copy = files[PPI_NAME]
    assert drive.get_content(copy.id, copy.mime_type).content == "scorecard bytes"
    assert drive.app_properties(copy.id) == {
        "source": LIBRARY_SOURCE, "kind": "instrument-source", "block": "instrument.ppi",
        "program_id": "prog-1", "library_version": "v2.3",
    }
    made = {"kind": "instrument-source", "title": PPI_NAME, "file_id": copy.id}
    assert made in r.json()["documents"]
    # the library's own file stays where it is
    assert _file_id(drive, "Library", PPI_NAME) != copy.id


@pytest.mark.django_db
def test_the_next_run_supersedes_the_copied_source_file_too(client, ws, drive):
    _login(client, ws, "e@example.com", "editor")
    assert _post(client, _payload(source_files=[_source(drive)])).status_code == 202
    # the library now names a newer published workbook (the fake Drive keys a
    # folder's files by name, so the two copies need different names here)
    newer = "Nigeria 2018 PPI Scorecards (2027 reissue).xlsx"
    drive.upload_file(drive.folder_id("Library"), newer, "newer bytes", "application/octet-stream")
    r = _post(client, _payload(
        source_files=[_source(drive, name=newer)], force=True, idempotency_key="k2"))
    assert r.status_code == 202
    assert r.json()["superseded_count"] == 3
    current = [f.name for f in _inputs(drive)]
    assert newer in current and PPI_NAME not in current
    old = [f.name for f in drive.list_files(drive.folder_id("ACE/opp-1/inputs/superseded"))]
    assert PPI_NAME in old


@pytest.mark.django_db
def test_a_payload_without_source_files_still_runs(client, ws, drive):
    _login(client, ws, "e@example.com", "editor")
    assert _post(client, _payload()).status_code == 202
    assert PPI_NAME not in [f.name for f in _inputs(drive)]


@pytest.mark.django_db
def test_a_source_file_outside_the_library_folder_is_refused_before_any_write(client, ws, drive):
    _login(client, ws, "e@example.com", "editor")
    r = _post(client, _payload(source_files=[_source(drive, "Elsewhere", "private.xlsx")]))
    assert r.status_code == 409, r.content
    assert r.json()["extras"]["code"] == "source_file_not_in_library"
    assert _inputs(drive) == []
    assert not Session.objects.filter(opp_slug="opp-1").exists()


@pytest.mark.django_db
def test_a_source_file_drive_cannot_find_is_refused(client, ws, drive):
    _login(client, ws, "e@example.com", "editor")
    gone = {"block": "instrument.ppi", "drive_file_id": "1NoSuchFileAnywhere0000", "name": PPI_NAME}
    r = _post(client, _payload(source_files=[gone]))
    assert r.status_code == 409, r.content
    assert r.json()["extras"]["code"] == "source_file_missing"
    assert _inputs(drive) == []
    assert not Session.objects.filter(opp_slug="opp-1").exists()


@pytest.mark.django_db
def test_put_library_program_keeps_the_name_the_library_sends(client, ws):
    """``link-program``: the library page names the program it links, so the
    tab shows it from the start, never its key."""
    _login(client, ws, "e@example.com", "editor")
    r = client.put(LINK_URL, data={
        "library_program_id": "smallholder-seasonal-from-scratch",
        "library_program_name": "Smallholder Seasonal (from scratch)",
        "library_program_version": "v0.1",
    }, content_type="application/json")
    assert r.status_code == 200, r.content
    assert r.json()["library_program_label"] == "Smallholder Seasonal (from scratch) v0.1"
    # relinking by key alone to another program forgets the old name
    r = client.put(LINK_URL, data={"library_program_id": "other"}, content_type="application/json")
    assert r.json()["library_program_label"] is None
