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
    assert sims.pretty_sim_time("W2 D3") == "Week 2, day 3 (simulated)"


def test_list_finds_simulations_and_skips_half_written(drive):
    out = sims.list_simulations(drive, drive.folder_id("ACE"))
    assert [s["id"] for s in out] == ["rutf-followup-4wk"]
    assert out[0]["opp"] == "rutf-followup-survey"
    assert out[0]["frame_count"] == 2
    assert out[0]["period"]["weeks"] == 4


def test_build_reads_frames_panels_and_provenance(drive):
    sim = sims.find_simulation(drive, drive.folder_id("ACE"), "rutf-followup-4wk")
    payload = sims.build_simulation(drive, sim, _url)
    f0, f1 = payload["frames"]
    assert f0["as_of_label"] == "Week 0, day 1 (simulated)"
    study, monitor = f0["panels"]
    assert study["provenance"] == "synthetic"
    assert study["image_url"].startswith("/f/") and study["phone_image_url"].startswith("/f/")
    assert study["data_url"].startswith("/f/")
    assert study["links"] == [{"label": "plan", "url": "https://labs.example/plan/13567/"}]
    # An unknown label is never promoted to "real".
    assert monitor["provenance"] == "unlabelled"
    # A missing capture stays missing rather than borrowing another frame's.
    assert monitor["image_url"] is None
    assert f1["panels"][0]["image_url"] is None
    assert f1["label"] == "Responses in, award"  # falls back to simulation.yaml
    assert payload["surfaces"] == ["study", "monitor"]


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


def test_api_unknown_simulation_404s(api):
    client, _ = api
    assert client.get("/api/w/test-workspace/simulations/nope").status_code == 404


def test_api_requires_login(db):
    r = Client().get("/api/w/test-workspace/simulations")
    assert r.status_code in (401, 403)
