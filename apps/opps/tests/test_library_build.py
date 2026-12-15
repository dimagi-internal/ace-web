"""What a run was built from: GET /api/w/{ws}/opps/{slug}/library-build.

The fixture is a trimmed copy of the live ``Smallholder Seasonal v0.7``
program the library wrote for ``dimagi-team/trickleup-povgrad`` run
``20261214-1730`` (components, choices and undecided kept whole).
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from apps.opps import library_build as lb
from apps.opps.library_run import LIBRARY_SOURCE
from apps.opps.tests.fixtures.fake_drive import FakeDriveClient
from apps.workspaces.models import Workspace, WorkspaceMembership

User = get_user_model()

FIXTURE = Path(__file__).parent / "fixtures" / "library" / "smallholder-seasonal-v07.program.json"
PROGRAM = json.loads(FIXTURE.read_text())
URL = "/api/w/ws1/opps/opp-1/library-build"
PROGRAMS_URL = "https://canopy.example.org/w/connect/apps/povgrad-library/programs"


def _file(fid: str, modified: str | None, *, superseded: bool = False) -> lb.ProgramFile:
    return lb.ProgramFile(id=fid, name=f"{fid}.json", modified_time=modified,
                          web_view_link=f"https://drive/{fid}", superseded=superseded)


# --- pure: summarising the program -------------------------------------------


def test_summary_counts_match_the_live_program():
    s = lb.summarise_program(PROGRAM)
    assert s["program"] == {
        "key": "smallholder-seasonal-v07", "name": "Smallholder Seasonal", "version": "v0.7",
        "status": "draft", "replaces": "Smallholder Seasonal v0.6",
    }
    assert s["library_version"] == "2.2.1"
    assert s["counts"] == {
        "components_on": 16, "components_total": 17, "settings_set": 78, "open_questions": 20,
    }


def test_components_are_grouped_by_phase_in_program_order():
    s = lb.summarise_program(PROGRAM)
    assert [p["label"] for p in s["phases"]] == ["Find", "Support", "Track", "Oversee"]
    find = s["phases"][0]["components"]
    assert find[0]["name"] == "Community entry"
    assert find[0]["variant"] == "Markets and services walk"
    assert find[0]["settings"][0] == {"label": "Focus", "text": "farming", "set": True}
    off = next(c for p in s["phases"] for c in p["components"] if not c["enabled"])
    assert off == {
        "name": "Business group formation", "enabled": False, "variant": None, "settings": [],
    }


def test_setting_text_is_tidied_for_people():
    s = lb.summarise_program(PROGRAM)
    settings = {st["label"]: st["text"] for p in s["phases"] for c in p["components"]
                for st in c["settings"]}
    # the library's trailing ";" goes, a bare number gets its unit
    assert settings["Compound count"] == "on (feeds the survey coverage count)"
    assert settings["Come-back attempts"] == "3 tries"


def test_open_questions_name_components_not_keys():
    q = lb.summarise_program(PROGRAM)["open_questions"]
    assert q[1]["title"].startswith("How many privacy tries")
    assert q[1]["components"] == ["Graduation and exit"]


def test_unset_choice_has_no_text_and_bool_value_reads_on_off():
    data = {"format": "povgrad-program/1", "program": {}, "components": [{
        "key": "a", "name": "A", "phase": "find", "enabled": True, "variant": None,
        "choices": [
            {"label": "X", "text": "", "value": True, "set": True},
            {"label": "Y", "text": "should not show", "set": False},
        ],
    }]}
    settings = lb.summarise_program(data)["phases"][0]["components"][0]["settings"]
    assert settings == [{"label": "X", "text": "on", "set": True},
                        {"label": "Y", "text": "", "set": False}]


@pytest.mark.parametrize("data", [{}, {"format": "something-else"}, [], "x"])
def test_summary_refuses_what_is_not_a_library_program(data):
    with pytest.raises(ValueError):
        lb.summarise_program(data)


# --- pure: which file a run used ---------------------------------------------


def test_run_start_is_the_run_id():
    assert lb.run_start_from_id("20261214-1730") == dt.datetime(2026, 12, 14, 17, 30,
                                                                  tzinfo=dt.UTC)
    assert lb.run_start_from_id("20261214-1730-fork2") is not None
    assert lb.run_start_from_id("golden") is None
    assert lb.run_start_from_id("20261399-9999") is None


def test_pick_for_run_takes_the_newest_written_before_start_plus_grace():
    files = [
        _file("old", "2026-12-10T09:00:00Z", superseded=True),
        _file("live", "2026-12-14T17:29:26.000Z"),
        _file("later", "2026-12-14T18:00:00Z"),
    ]
    start = lb.run_start_from_id("20261214-1730")
    assert lb.pick_for_run(files, start).id == "live"
    # written two minutes after the (minute-truncated) id: still this run's
    late = [_file("late", "2026-12-14T17:32:59Z")]
    assert lb.pick_for_run(late, start).id == "late"
    assert lb.pick_for_run([_file("x", "2026-12-14T17:33:01Z")], start) is None
    # a run before the library existed
    assert lb.pick_for_run(files, lb.run_start_from_id("20261001-1929")) is None


def test_a_move_into_superseded_does_not_make_a_file_newer():
    """Live, run 20261214-1730: the earlier set was moved into superseded/
    at 17:29:30, AFTER the current program was written at 17:29:26, and the
    move bumped its modifiedTime — so ordering by modifiedTime picked the
    superseded copy. createdTime is when the build wrote the file."""
    files = [
        lb.ProgramFile(id="current", name="c.json", modified_time="2026-12-14T17:29:26.187Z",
                       created_time="2026-12-14T17:29:26.187Z", web_view_link="",
                       superseded=False),
        lb.ProgramFile(id="earlier", name="e.json", modified_time="2026-12-14T17:29:30.255Z",
                       created_time="2026-12-14T17:20:02.000Z", web_view_link="",
                       superseded=True),
    ]
    start = lb.run_start_from_id("20261214-1730")
    assert lb.pick_for_run(files, start).id == "current"
    assert lb.pick_for_run(files, lb.run_start_from_id("20261214-1722")).id == "earlier"


def test_pick_current_ignores_superseded():
    files = [_file("new-but-old", "2026-12-20T00:00:00Z", superseded=True),
             _file("current", "2026-12-14T17:29:26Z")]
    assert lb.pick_current(files).id == "current"
    assert lb.pick_current([files[0]]) is None


def test_library_program_url_is_derived_from_the_programs_list():
    assert lb.library_program_url(PROGRAMS_URL, "smallholder-seasonal-v07") == (
        "https://canopy.example.org/w/connect/apps/povgrad-library/program"
        "?program=smallholder-seasonal-v07")
    assert lb.library_program_url("", "k") == ""


# --- the endpoint, against a fake Drive -------------------------------------


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def ws(db):
    return Workspace.objects.create(
        slug="ws1", display_name="WS1", drive_root_folder_id="folder-1",
        created_by=User.objects.create_user(email="creator@example.com"),
    )


def _login(client, ws, role: str | None):
    user = User.objects.create_user(email=f"{role or 'none'}@example.com")
    if role:
        WorkspaceMembership.objects.create(workspace=ws, user=user, role=role)
    client.force_login(user)
    return user


def _program(version: str) -> str:
    data = json.loads(json.dumps(PROGRAM))
    data["program"]["version"] = version
    return json.dumps(data)


@pytest.fixture
def drive(monkeypatch, settings):
    settings.CANOPY_PUBLIC_BASE_URL = "https://canopy.example.org"
    settings.CANOPY_WORKSPACE = "connect"
    d = FakeDriveClient.from_tree({"ACE": {"opp-1": {"opp.yaml": "slug: opp-1\n"}}})
    monkeypatch.setattr(
        "apps.opps.access.resolve_ace_root_folder_id", lambda w: d.folder_id("ACE"))
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client", lambda workspace: d)
    return d


def _write(drive, folder: str, name: str, body: str, modified: str, **props) -> str:
    parent = drive.folder_id(folder)
    tags = {"source": LIBRARY_SOURCE, "kind": "program-json", **props}
    if name.endswith(".json"):
        fid = drive.create_text_file(parent, name, body, "application/json",
                                     app_properties=tags)
    else:
        fid = drive.create_doc_from_markdown(parent, name, body, app_properties=tags)
    drive._nodes_by_id[fid].modified_time = modified
    return fid


@pytest.fixture
def two_builds(drive):
    opp = drive.folder_id("ACE/opp-1")
    inputs = drive.create_folder(opp, "inputs")
    drive.create_folder(inputs, "superseded")
    _write(drive, "ACE/opp-1/inputs/superseded", "v0.6 program.json", _program("v0.6"),
           "2026-12-10T09:00:00Z")
    _write(drive, "ACE/opp-1/inputs", "v0.7 program.json", _program("v0.7"),
           "2026-12-14T17:29:26Z")
    # the PDD Doc of the same set is not a program file
    _write(drive, "ACE/opp-1/inputs", "Smallholder PDD", "# PDD", "2026-12-14T17:29:20Z",
           kind="pdd")
    # an untagged JSON someone dropped in inputs/ is not library output
    drive.upload_file(inputs, "notes.json", "{}", "application/json")
    return drive


@pytest.mark.django_db
def test_without_run_id_returns_the_current_build(client, ws, two_builds):
    _login(client, ws, "viewer")
    r = client.get(URL)
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["found"] is True
    assert body["run_id"] is None
    assert body["superseded"] is False
    assert body["program"]["name"] == "Smallholder Seasonal"
    assert body["program"]["version"] == "v0.7"
    assert body["library_version"] == "2.2.1"
    assert body["generated_at"] == "2026-12-14T17:29:26Z"
    assert body["library_program_url"] == (
        "https://canopy.example.org/w/connect/apps/povgrad-library/program"
        "?program=smallholder-seasonal-v07")
    assert body["file"]["name"] == "v0.7 program.json"
    assert body["counts"]["components_on"] == 16
    assert [p["key"] for p in body["phases"]] == ["find", "support", "track", "oversee"]


@pytest.mark.django_db
def test_current_build_backfills_the_linked_programs_name(client, ws, two_builds):
    from apps.opps.models import OppWorkspace

    user = _login(client, ws, "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="smallholder-seasonal-v07")
    assert client.get(URL).status_code == 200
    row = OppWorkspace.objects.get(workspace=ws, slug="opp-1")
    assert (row.library_program_name, row.library_program_version) == (
        "Smallholder Seasonal", "v0.7")


@pytest.mark.django_db
def test_backfill_leaves_another_programs_link_alone(client, ws, two_builds):
    from apps.opps.models import OppWorkspace

    user = _login(client, ws, "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="some-other-program")
    assert client.get(URL).status_code == 200
    assert OppWorkspace.objects.get(workspace=ws, slug="opp-1").library_program_name is None


@pytest.mark.django_db
def test_with_run_id_picks_the_build_the_run_started_from(client, ws, two_builds):
    _login(client, ws, "viewer")
    body = client.get(URL, {"run_id": "20261214-1730"}).json()
    assert body["found"] is True and body["run_id"] == "20261214-1730"
    assert body["program"]["version"] == "v0.7"

    # an earlier run used the build that has since been superseded
    body = client.get(URL, {"run_id": "20261212-0800"}).json()
    assert body["program"]["version"] == "v0.6"
    assert body["superseded"] is True


@pytest.mark.django_db
def test_run_uses_created_time_not_the_moved_files_modified_time(client, ws, drive):
    opp = drive.folder_id("ACE/opp-1")
    inputs = drive.create_folder(opp, "inputs")
    drive.create_folder(inputs, "superseded")
    old = _write(drive, "ACE/opp-1/inputs/superseded", "v0.6 program.json", _program("v0.6"),
                 "2026-12-14T17:29:30Z")  # modified by the move
    drive._nodes_by_id[old].created_time = "2026-12-14T17:20:00Z"
    _write(drive, "ACE/opp-1/inputs", "v0.7 program.json", _program("v0.7"),
           "2026-12-14T17:29:26Z")
    _login(client, ws, "viewer")
    body = client.get(URL, {"run_id": "20261214-1730"}).json()
    assert body["program"]["version"] == "v0.7"
    assert body["superseded"] is False
    assert body["generated_at"] == "2026-12-14T17:29:26Z"
    body = client.get(URL, {"run_id": "20261214-1725"}).json()
    assert body["program"]["version"] == "v0.6"
    assert body["generated_at"] == "2026-12-14T17:20:00Z"


@pytest.mark.django_db
def test_run_before_the_library_is_not_found(client, ws, two_builds):
    _login(client, ws, "viewer")
    body = client.get(URL, {"run_id": "20261001-1929"}).json()
    assert body == {
        "found": False, "run_id": "20261001-1929",
        "reason": "This run was not built from a program in the content library.",
        "superseded": False, "generated_at": None, "library_program_url": "", "file": None,
        "program": None, "library_version": "", "phases": [], "open_questions": [],
        "counts": None,
    }


@pytest.mark.django_db
def test_opp_without_library_inputs_is_not_found(client, ws, drive):
    _login(client, ws, "viewer")
    body = client.get(URL).json()
    assert body["found"] is False
    assert "No build has been started" in body["reason"]


@pytest.mark.django_db
def test_non_timestamp_run_id_falls_back_to_run_state_started_at(client, ws, two_builds):
    opp = two_builds.folder_id("ACE/opp-1")
    runs = two_builds.create_folder(opp, "runs")
    run = two_builds.create_folder(runs, "golden")
    two_builds.upload_file(run, "run_state.yaml", "started_at: '2026-12-14T17:31:00Z'\n",
                           "application/x-yaml")
    _login(client, ws, "viewer")
    body = client.get(URL, {"run_id": "golden"}).json()
    assert body["found"] is True and body["program"]["version"] == "v0.7"
    body = client.get(URL, {"run_id": "no-such-run"}).json()
    assert body["found"] is False
    assert body["reason"] == "This run's start time could not be read."


@pytest.mark.django_db
def test_unreadable_program_file_is_a_plain_not_found(client, ws, drive):
    inputs = drive.create_folder(drive.folder_id("ACE/opp-1"), "inputs")
    assert inputs
    _write(drive, "ACE/opp-1/inputs", "broken program.json", "{not json",
           "2026-12-14T17:29:26Z")
    _login(client, ws, "viewer")
    body = client.get(URL).json()
    assert body["found"] is False
    assert "could not be read" in body["reason"]


@pytest.mark.django_db
def test_listing_and_summary_are_cached(client, ws, two_builds, monkeypatch):
    _login(client, ws, "viewer")
    assert client.get(URL).json()["found"] is True
    calls = []
    real = two_builds.list_files_with_app_property
    monkeypatch.setattr(two_builds, "list_files_with_app_property",
                        lambda *a: calls.append(a) or real(*a))
    reads = []
    real_get = two_builds.get_content
    monkeypatch.setattr(two_builds, "get_content",
                        lambda *a, **k: reads.append(a) or real_get(*a, **k))
    assert client.get(URL).json()["found"] is True
    assert client.get(URL, {"run_id": "20261214-1730"}).json()["found"] is True
    assert calls == [] and reads == []


@pytest.mark.django_db
def test_starting_a_library_run_shows_the_new_build_at_once(client, ws, two_builds, monkeypatch):
    monkeypatch.setattr("apps.canopy.run_dispatch.preflight_run_actor", lambda email: None)
    monkeypatch.setattr("apps.canopy.run_dispatch.start_turn", lambda mid, **kw: None)
    _login(client, ws, "editor")
    assert client.get(URL).json()["program"]["version"] == "v0.7"  # cached now
    r = client.post("/api/w/ws1/opps/opp-1/actions/run", data={
        "program_id": "smallholder-seasonal-v07", "library_version": "2.2.2",
        "documents": [
            {"kind": "pdd", "title": "PDD", "markdown": "# PDD"},
            {"kind": "program-json", "title": "v0.8 program.json", "markdown": _program("v0.8")},
        ],
    }, content_type="application/json")
    assert r.status_code == 202, r.content
    body = client.get(URL).json()
    assert body["program"]["version"] == "v0.8"


@pytest.mark.django_db
def test_unknown_opp_is_404(client, ws, drive):
    _login(client, ws, "viewer")
    assert client.get("/api/w/ws1/opps/missing/library-build").status_code == 404


@pytest.mark.django_db
def test_non_member_gets_404(client, ws, two_builds):
    _login(client, ws, None)
    assert client.get(URL).status_code == 404


@pytest.mark.django_db
def test_anonymous_gets_401(client, ws, two_builds):
    assert client.get(URL).status_code == 401
