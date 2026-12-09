"""Time-based simulations: Drive reader + API.

Spec: docs/specs/2026-12-08-time-based-simulation-design.md
"""
from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.opps import simulations as sims
from apps.opps.tests.fixtures.fake_drive import FakeDriveClient

PNG = b"\x89PNG\r\n\x1a\nfake"

SIM_YAML = """\
id: rutf-followup-4wk
title: "RUTF follow-up survey: four weeks"
period: {start: "week 0", weeks: 4}
surfaces: [study, monitor]
frames:
  - {dir: 00-setup, as_of: "W0 D1", label: "Study drawn, call published"}
  - {dir: 01-award, as_of: "W1 D3", label: "Responses in, award"}
events:
  - {at: "W0 D1", surface: study, text: "Quarter drawn", provenance: synthetic}
  - {at: "W1 D2", surface: solicitation, text: "4 firms responded", provenance: simulated}
  - {at: "whenever", surface: study, text: "Unplaced note", provenance: real}
  - {at: "W9", surface: study, text: "Pinned", provenance: real, frame: 00-setup}
"""

FRAME0 = """\
as_of: "W0 D1"
label: "Study drawn, call published"
panels:
  - surface: study
    title: Study plan
    provenance: synthetic
    caption: "605 households drawn"
    links: [{label: plan, url: "https://labs.example/plan/13567/"}]
  - surface: monitor
    title: Monitor
    provenance: made-up
"""

FRAME1 = """\
as_of: "W1 D3"
panels:
  - {surface: study, title: Study plan, provenance: real}
"""


SIM_V2_YAML = """\
id: v2-sim
banner: "A simulation: nothing here happened to real people."
title: "Schema v2"
period: {start: "week 0", weeks: 2}
frames:
  - {dir: 00-start, as_of: "W0 D1", label: "Start"}
links:
  - {group: Labs, label: "Follow-up study plan 13994", url: "https://labs.example/plan/13994/",
     provenance: synthetic, access: "Labs users in program 10242", status: ok, note: "dated copy"}
  - {group: Connect, label: "Opportunity 2554", url: "https://connect.example/opp/2554/",
     provenance: real, status: needs_access}
  - {label: "no url"}
"""

FRAME_V2 = """\
as_of: "W0 D1"
ran_for_real: "Ran for real on 5 Dec: a test phone passed Learn through Connect."
manage_links:
  - label: "Upload and assign work areas"
    url: "https://connect.example/a/org/microplanning/2554/"
    access: "Connect org members"
  - {label: "no url"}
  - {label: "not a web link", url: "javascript:alert(1)"}
gallery:
  - title: "Connect: work areas"
    url: "https://connect.example/a/org/microplanning/2554/"
    image: "g-01.png"
    blocked: "needs a Connect login"
  - title: "Firm's list"
    url: "https://labs.example/firm.csv"
    kind: csv
    preview: {columns: [id, lat, lon, extra1, extra2, extra3, extra4, extra5, extra6,
                        extra7, extra8, extra9, extra10],
              rows: [[HH-0001, 11.8, 13.1], [HH-0002, 11.9, null]],
              total_rows: 86, note: "batch 1 only"}
  - {title: "A kind the viewer does not know", kind: video}
  - {url: "https://labs.example/no-title/"}
  - {title: "Not a web link", url: "javascript:alert(1)"}
taken_at: "2026-12-09T01:23:45Z"
numbers: [{label: Visited, value: "106 of 207"}, {label: Refused}, {value: "orphan"}]
changes:
  - {surface: monitor, text: "Batch 1 issued", provenance: simulated}
  - {surface: monitor}
panels:
  - surface: monitor
    title: Monitor
    provenance: simulated
    snapshot: {url: "https://labs.example/workflow/77/?run=1000123", kind: workflow_run,
               label: "Saved run 1000123", taken_at: "2026-12-09T01:20:00Z"}
    links:
      - {label: "Live monitor", url: "https://labs.example/monitor/", provenance: synthetic,
         access: "Labs users in program 10242", status: login_required,
         checked_at: "2026-12-09T01:00:00Z"}
  - surface: phone
    title: Phone
    provenance: real
    source: "Real Connect app · real data (5 Dec test run)"
    snapshot: {kind: capture, url: "https://example/whatever"}
"""


def _tree():
    return {
        "ACE": {
            "other-opp": {"opp.yaml": "slug: other-opp\n"},
            "rutf-followup-survey": {
                "opp.yaml": "slug: rutf-followup-survey\n",
                "simulations": {
                    "rutf-followup-4wk": {
                        "simulation.yaml": SIM_YAML,
                        "frames": {
                            "00-setup": {"frame.yaml": FRAME0, "study.json": '{"n": 605}'},
                            "01-award": {"frame.yaml": FRAME1},
                        },
                    },
                    "half-written": {"frames": {}},
                    "v2-sim": {
                        "simulation.yaml": SIM_V2_YAML,
                        "frames": {"00-start": {"frame.yaml": FRAME_V2, "g-01.png": "png"}},
                    },
                },
            },
        },
        "elsewhere": {"secret.png": "nope"},
    }


@pytest.fixture
def drive():
    d = FakeDriveClient.from_tree(_tree())
    frame0 = d.folder_id("ACE/rutf-followup-survey/simulations/rutf-followup-4wk/frames/00-setup")
    d.upload_binary(frame0, "study.png", PNG, "image/png")
    d.upload_binary(frame0, "study.phone.png", PNG, "image/png")
    return d


def _url(fid):
    return f"/f/{fid}"


def test_sim_day_parses_simulated_time():
    assert sims.sim_day("W0 D1") == 1
    assert sims.sim_day("W2 D5") == 19
    assert sims.sim_day("Week 3") == 21
    assert sims.sim_day("2026-12-08") is None
    assert sims.sim_day("Day 8") == 8
    assert sims.sim_day("day 33") == 33
    # One plain day number; the page says once, at the top, that it is a simulation.
    assert sims.pretty_sim_time("W2 D3") == "Day 17"
    assert sims.pretty_sim_time("Day 8") == "Day 8"
    assert "simulated" not in sims.pretty_sim_time("W0 D1")


def test_list_finds_simulations_and_skips_half_written(drive):
    out = sims.list_simulations(drive, drive.folder_id("ACE"))
    assert sorted(s["id"] for s in out) == ["rutf-followup-4wk", "v2-sim"]
    out = [s for s in out if s["id"] == "rutf-followup-4wk"]
    assert out[0]["opp"] == "rutf-followup-survey"
    assert out[0]["frame_count"] == 2
    assert out[0]["period"]["weeks"] == 4


def test_build_reads_frames_panels_and_provenance(drive):
    sim = sims.find_simulation(drive, drive.folder_id("ACE"), "rutf-followup-4wk")
    payload = sims.build_simulation(drive, sim, _url)
    f0, f1 = payload["frames"]
    assert f0["as_of_label"] == "Day 1"
    study, monitor = f0["panels"]
    assert study["provenance"] == "synthetic"
    assert study["image_url"].startswith("/f/") and study["phone_image_url"].startswith("/f/")
    assert study["data_url"].startswith("/f/")
    # A v1 link (no provenance) still reads, labelled "unlabelled", every v2
    # field absent rather than guessed.
    assert study["links"] == [{
        "label": "plan", "url": "https://labs.example/plan/13567/",
        "provenance": "unlabelled", "access": None, "status": None, "note": None,
        "checked_at": None, "blocked": None,
    }]
    assert study["snapshot"] is None and "numbers" not in study
    assert f0["taken_at"] is None and f0["numbers"] == [] and f0["changes"] == []
    assert payload["links"] == []
    # An unknown label is never promoted to "real".
    assert monitor["provenance"] == "unlabelled"
    # A missing capture stays missing rather than borrowing another frame's.
    assert monitor["image_url"] is None
    assert f1["panels"][0]["image_url"] is None
    assert f1["label"] == "Responses in, award"  # falls back to simulation.yaml
    assert payload["surfaces"] == ["study", "monitor"]


def test_list_narrows_to_one_opp(drive):
    root = drive.folder_id("ACE")
    assert sorted(s["id"] for s in sims.list_simulations(
        drive, root, opp="rutf-followup-survey")) == ["rutf-followup-4wk", "v2-sim"]
    assert sims.list_simulations(drive, root, opp="other-opp") == []
    assert sims.list_simulations(drive, root, opp="no-such-opp") == []


def test_build_reads_schema_v2_fields(drive):
    sim = sims.find_simulation(drive, drive.folder_id("ACE"), "v2-sim")
    payload = sims.build_simulation(drive, sim, _url)
    assert payload["banner"] == "A simulation: nothing here happened to real people."
    labs, connect = payload["links"]  # the url-less entry is dropped
    assert labs == {
        "group": "Labs", "label": "Follow-up study plan 13994",
        "url": "https://labs.example/plan/13994/", "provenance": "synthetic",
        "access": "Labs users in program 10242", "status": "ok", "note": "dated copy",
        "checked_at": None, "blocked": None,
    }
    assert connect["provenance"] == "real" and connect["access"] is None
    assert connect["status"] == "needs_access"

    (frame,) = payload["frames"]
    assert frame["ran_for_real"] == (
        "Ran for real on 5 Dec: a test phone passed Learn through Connect.")
    assert frame["manage_links"] == [{
        "label": "Upload and assign work areas",
        "url": "https://connect.example/a/org/microplanning/2554/",
        "access": "Connect org members", "blocked": None}]
    page, csv, no_link = frame["gallery"]  # unknown kind and untitled entries are dropped
    assert page["kind"] == "page" and page["image_url"] and page["preview"] is None
    assert page["blocked"] == "needs a Connect login"
    assert csv["kind"] == "csv" and csv["image_url"] is None
    # A preview is a glimpse: at most 12 columns, cells as text, the true row count kept.
    cols = csv["preview"]["columns"]
    assert cols[:3] == ["id", "lat", "lon"] and len(cols) == 12
    assert csv["preview"]["rows"] == [["HH-0001", "11.8", "13.1"], ["HH-0002", "11.9", ""]]
    assert csv["preview"]["total_rows"] == 86 and csv["preview"]["note"] == "batch 1 only"
    assert no_link["url"] is None  # a non-web url is never offered as a link
    assert frame["taken_at"] == "2026-12-09T01:23:45Z"
    # A number with no value stays None ("not recorded"); one with no label is dropped.
    assert frame["numbers"] == [{"label": "Visited", "value": "106 of 207"},
                                {"label": "Refused", "value": None}]
    assert frame["changes"] == [
        {"surface": "monitor", "text": "Batch 1 issued", "provenance": "simulated"}]

    monitor, phone = frame["panels"]
    assert monitor["snapshot"] == {
        "url": "https://labs.example/workflow/77/?run=1000123", "kind": "workflow_run",
        "label": "Saved run 1000123", "taken_at": "2026-12-09T01:20:00Z"}
    assert monitor["links"] == [{
        "label": "Live monitor", "url": "https://labs.example/monitor/",
        "provenance": "synthetic", "access": "Labs users in program 10242",
        "status": "login_required", "note": None, "checked_at": "2026-12-09T01:00:00Z",
        "blocked": None}]
    # Only a Labs workflow saved run is a frozen snapshot: a phone (or call,
    # Connect, app) panel is shown live, so any other kind reads as none.
    assert phone["snapshot"] is None
    # Provenance in words, as written; absent stays "".
    assert phone["source"] == "Real Connect app · real data (5 Dec test run)"
    assert monitor["source"] == ""


def test_events_land_on_the_first_frame_at_or_after_them(drive):
    sim = sims.find_simulation(drive, drive.folder_id("ACE"), "rutf-followup-4wk")
    payload = sims.build_simulation(drive, sim, _url)
    by_text = {e["text"]: e for e in payload["events"]}
    assert by_text["Quarter drawn"]["frame_index"] == 0
    assert by_text["4 firms responded"]["frame_index"] == 1
    assert by_text["Unplaced note"]["frame_index"] is None
    assert by_text["Pinned"]["frame_index"] == 0  # explicit frame wins
    assert payload["frames"][1]["event_seqs"] == [by_text["4 firms responded"]["seq"]]
    assert payload["period_days"] >= 28


def test_file_bytes_only_serves_files_inside_the_simulation(drive):
    sim = sims.find_simulation(drive, drive.folder_id("ACE"), "rutf-followup-4wk")
    png_id = drive.file_id(
        "ACE/rutf-followup-survey/simulations/rutf-followup-4wk/frames/00-setup/study.png")
    body, ctype, name = sims.file_bytes(drive, sim, png_id)
    assert body == PNG and ctype == "image/png" and name == "study.png"
    json_id = drive.file_id(
        "ACE/rutf-followup-survey/simulations/rutf-followup-4wk/frames/00-setup/study.json")
    assert sims.file_bytes(drive, sim, json_id)[1] == "application/json"
    with pytest.raises(sims.SimulationNotFound):
        sims.file_bytes(drive, sim, drive.file_id("elsewhere/secret.png"))


def test_unknown_simulation_raises(drive):
    with pytest.raises(sims.SimulationNotFound):
        sims.find_simulation(drive, drive.folder_id("ACE"), "nope")


# --- API -------------------------------------------------------------------


@pytest.fixture
def api(db, drive, monkeypatch):
    monkeypatch.setattr("apps.opps.access.resolve_ace_root_folder_id",
                        lambda ws: drive.folder_id("ACE"))
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client",
                        lambda workspace=None: drive)
    user = get_user_model().objects.create(email="sim@example.com")
    client = Client()
    client.force_login(user)
    return client, drive


def test_api_list_detail_frame_and_file(api):
    client, drive = api
    r = client.get("/api/w/test-workspace/simulations")
    assert r.status_code == 200, r.content
    assert r.json()["simulations"][0]["id"] == "rutf-followup-4wk"

    r = client.get("/api/w/test-workspace/simulations/rutf-followup-4wk")
    assert r.status_code == 200
    payload = r.json()
    img = payload["frames"][0]["panels"][0]["image_url"]
    assert "/api/w/test-workspace/simulations/rutf-followup-4wk/files/" in img

    r = client.get("/api/w/test-workspace/simulations/rutf-followup-4wk/frames/1")
    assert r.status_code == 200
    assert [e["text"] for e in r.json()["events"]] == ["4 firms responded"]
    assert client.get(
        "/api/w/test-workspace/simulations/rutf-followup-4wk/frames/9").status_code == 404

    path = img[img.index("/api/"):]
    r = client.get(path)
    assert r.status_code == 200 and r["Content-Type"] == "image/png"
    assert r.content == PNG

    outside = drive.file_id("elsewhere/secret.png")
    r = client.get(
        f"/api/w/test-workspace/simulations/rutf-followup-4wk/files/{outside}")
    assert r.status_code == 404


def test_api_lists_one_opps_simulations_and_names_the_opp(api):
    from apps.opps.models import OppWorkspace
    from apps.workspaces.models import Workspace

    client, _ = api
    r = client.get("/api/w/test-workspace/simulations?opp=rutf-followup-survey")
    assert r.status_code == 200, r.content
    assert sorted(s["id"] for s in r.json()["simulations"]) == ["rutf-followup-4wk", "v2-sim"]
    assert client.get(
        "/api/w/test-workspace/simulations?opp=other-opp").json()["simulations"] == []

    # The viewer resolves the opp (and its display name) from the payload: the
    # old /simulations/<id> URL redirects into the opp's workbench with it.
    payload = client.get("/api/w/test-workspace/simulations/v2-sim").json()
    assert payload["opp"] == "rutf-followup-survey"
    assert payload["opp_display_name"] is None  # no OppWorkspace row: not guessed
    ws = Workspace.objects.get(slug="test-workspace")
    OppWorkspace.objects.create(workspace=ws, slug="rutf-followup-survey",
                                display_name="RUTF follow-up survey",
                                created_by=get_user_model().objects.get(email="sim@example.com"))
    payload = client.get("/api/w/test-workspace/simulations/v2-sim").json()
    assert payload["opp_display_name"] == "RUTF follow-up survey"
    assert payload["links"][0]["group"] == "Labs"
    assert payload["frames"][0]["panels"][0]["snapshot"]["kind"] == "workflow_run"


def test_api_unknown_simulation_404s(api):
    client, _ = api
    assert client.get("/api/w/test-workspace/simulations/nope").status_code == 404


def test_api_requires_login(db):
    r = Client().get("/api/w/test-workspace/simulations")
    assert r.status_code in (401, 403)
