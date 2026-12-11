"""Time-based simulations: Drive reader + API.

Spec: docs/specs/2026-12-08-time-based-simulation-design.md
"""
from __future__ import annotations

from typing import Any, cast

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
        "access": "Connect org members", "blocked": None, "status": None,
        "checked_at": None}]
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
    api[0].get("/api/w/test-workspace/simulations")  # the workspace exists from first touch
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


# --- First-class storage (docs/specs/2026-12-09-simulation-first-class-storage.md) ---


@pytest.fixture
def stored_api(api, settings, tmp_path):
    settings.SIMULATION_ASSETS_BUCKET = ""
    settings.MEDIA_ROOT = str(tmp_path)
    return api


def test_sync_copies_the_simulation_and_the_view_never_touches_drive(stored_api, monkeypatch):
    from apps.opps.models import Simulation, SimulationAsset

    client, drive = stored_api
    before = client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()
    assert before["storage"] == "drive"

    r = client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    assert r.status_code == 200, r.content
    report = r.json()
    # Three captures copied; study.png and study.phone.png share bytes, so two objects.
    assert report["steps"] == 2 and report["uploaded"] == 3 and report["assets"] == 2
    sim = Simulation.objects.get(sim_id="rutf-followup-4wk")
    assert sim.steps.count() == 2
    # Content addressed: study.png and study.phone.png have the same bytes → one object.
    assert {a.key.rsplit(".", 1)[-1] for a in SimulationAsset.objects.all()} == {"png", "json"}

    # From here on Drive is never read for this simulation.
    def boom(*a, **k):
        raise AssertionError("Drive was read")
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client", boom)
    after = client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()
    assert after["storage"] == "ace-web"
    strip = lambda p: {k: v for k, v in p.items() if k not in ("storage",)}  # noqa: E731
    # Same viewer payload, except where the captures come from.
    f_before, f_after = before["frames"][0], after["frames"][0]
    assert f_after["label"] == f_before["label"]
    assert [p["title"] for p in f_after["panels"]] == [p["title"] for p in f_before["panels"]]
    assert after["events"] == before["events"] and after["period_days"] == before["period_days"]
    assert strip(after).keys() == strip(before).keys()
    img = f_after["panels"][0]["image_url"]
    assert "/assets/" in img and f_after["panels"][1]["image_url"] is None
    r = client.get(img[img.index("/api/"):])
    assert r.status_code == 200 and r.content == PNG and r["Content-Type"] == "image/png"
    assert "immutable" in r["Cache-Control"]
    assert client.get("/api/w/test-workspace/simulations/rutf-followup-4wk/frames/1").json()[
        "events"][0]["text"] == "4 firms responded"
    cards = client.get("/api/w/test-workspace/simulations").json()["simulations"]
    assert [c["id"] for c in cards] == ["rutf-followup-4wk"]
    assert cards[0]["frame_count"] == 2


def test_resync_skips_unchanged_captures(stored_api):
    client, drive = stored_api
    base = "ACE/rutf-followup-survey/simulations/rutf-followup-4wk/frames/00-setup/"
    for name in ("study.png", "study.phone.png", "study.json"):
        drive.set_modified_time(base + name, "2026-12-09T10:00:00Z")
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    again = client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync").json()
    assert again["uploaded"] == 0 and again["assets"] == 2
    # A capture that changed in Drive is copied again.
    drive.set_modified_time(base + "study.png", "2026-12-09T11:00:00Z")
    third = client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync").json()
    assert third["uploaded"] == 1


def test_an_asset_resolves_only_inside_its_own_simulation(stored_api):
    client, _ = stored_api
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    client.post("/api/w/test-workspace/simulations/v2-sim/sync")
    v2 = client.get("/api/w/test-workspace/simulations/v2-sim").json()
    name = v2["frames"][0]["gallery"][0]["image_url"].split("/assets/")[1].split("?")[0]
    assert client.get(f"/api/w/test-workspace/simulations/v2-sim/assets/{name}").status_code == 200
    r = client.get(f"/api/w/test-workspace/simulations/rutf-followup-4wk/assets/{name}")
    assert r.status_code == 404


def test_sync_of_an_unknown_simulation_404s(stored_api):
    client, _ = stored_api
    assert client.post("/api/w/test-workspace/simulations/nope/sync").status_code == 404


def test_sync_needs_write_access(stored_api, monkeypatch):
    client, _ = stored_api
    monkeypatch.setattr("apps.workspaces.permissions.can", lambda *a, **k: False)
    r = client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    assert r.status_code == 403


def test_s3_store_uploads_immutable_and_reuses_a_signed_url(monkeypatch):
    from apps.opps import simulation_store as store

    calls = {"put": [], "sign": 0}

    class FakeS3:
        def put_object(self, **kw):
            calls["put"].append(kw)

        def generate_presigned_url(self, op, Params, ExpiresIn):
            calls["sign"] += 1
            return f"https://bucket.s3.amazonaws.com/{Params['Key']}?sig={calls['sign']}"

    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **k: FakeS3())
    s3 = store.S3AssetStore("b")
    s3.put("media/ace-web/simulations/abc.png", b"x", "image/png")
    assert calls["put"][0]["CacheControl"] == "public, max-age=31536000, immutable"
    assert calls["put"][0]["ContentType"] == "image/png"
    # The same URL comes back on a reload, so the browser's cache hits.
    key = "media/ace-web/simulations/abc.png"
    u1, u2 = s3.url(key), s3.url(key)
    assert u1 == u2 and calls["sign"] == 1


def test_images_go_direct_to_s3_but_panel_json_stays_same_origin(stored_api, monkeypatch):
    from apps.opps import simulation_store as store

    client, _ = stored_api
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")

    class Signed(store.DjangoStorageAssetStore):
        def url(self, key):
            return f"https://bucket.s3.amazonaws.com/{key}?sig=1"
    monkeypatch.setattr(store, "get_store", lambda: Signed())
    panel = client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()[
        "frames"][0]["panels"][0]
    assert panel["image_url"].startswith("https://bucket.s3.amazonaws.com/")
    assert "/api/w/test-workspace/simulations/rutf-followup-4wk/assets/" in panel["data_url"]
    r = client.get(panel["data_url"][panel["data_url"].index("/api/"):])
    assert r.status_code == 200 and r.json() == {"n": 605}


def test_sync_never_shares_one_drive_transport_across_threads(api, drive, settings, tmp_path):
    """Regression (CON-597 first live sync, HTTP 500 after 77 s): the caching
    wrapper hid ``get_binary_threadsafe``, so 8 threads used the real client's
    single httplib2 transport. Sync must read bytes through a per-thread
    reader (looked up through the wrapper), take metadata from the listing,
    and go one at a time when no per-thread reader exists."""
    import threading
    import time

    from apps.opps import simulation_store as store
    from apps.opps.drive_cache import CachedDriveClient
    from apps.workspaces.models import Workspace

    settings.MEDIA_ROOT = str(tmp_path)
    api[0].get("/api/w/test-workspace/simulations")  # the workspace exists from first touch
    ws = Workspace.objects.get(slug="test-workspace")
    root = drive.folder_id("ACE")
    state = {"active": 0, "peak": 0, "safe": 0}
    lock = threading.Lock()
    plain = drive.get_binary

    def tracked(fid):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.02)
        with lock:
            state["active"] -= 1
        return plain(fid)

    drive.get_binary = tracked
    orig_get_file = drive.get_file
    drive.get_file = lambda fid: (_ for _ in ()).throw(AssertionError("per-file metadata call"))
    try:
        # No per-thread reader: strictly one at a time.
        store.sync_from_drive(ws, CachedDriveClient(drive, bypass=True), root, "rutf-followup-4wk")
        assert state["peak"] == 1

        # A per-thread reader on the INNER client is found through the wrapper.
        def safe(fid):
            state["safe"] += 1
            return plain(fid)
        drive.get_binary_threadsafe = safe
        from apps.opps.models import SimulationAsset
        SimulationAsset.objects.all().delete()
        store.sync_from_drive(ws, CachedDriveClient(drive, bypass=True), root, "rutf-followup-4wk")
        assert state["safe"] == 3
    finally:
        drive.get_file = orig_get_file


# --- Panel honesty fields + the read-only share link ----------------------------------


FRAME_HONEST = """\
as_of: "Day 1"
manage_links:
  - {label: Monitor, url: "https://labs.example/m/", status: wrong_page,
     checked_at: "2026-12-10T09:00:00Z"}
gallery:
  - {title: Report, url: "https://labs.example/r/", status: ok}
panels:
  - surface: web
    title: Connect Web
    shown_on: Browser
    screen: Connect Web
    signed_in_as: "ACE Test 5 (test worker)"
    played_by: "ACE played the worker's side"
    captured_at: "2026-12-10T09:00:00Z"
  - {surface: phone, title: Phone, shown_on: tablet}
"""


def test_panel_says_what_the_screen_is_and_how_it_was_captured(drive):
    drive.update_file(
        drive.file_id("ACE/rutf-followup-survey/simulations/v2-sim/frames/00-start/frame.yaml"),
        FRAME_HONEST, "text/yaml")
    sim = sims.find_simulation(drive, drive.folder_id("ACE"), "v2-sim")
    frame = sims.build_simulation(drive, sim, _url)["frames"][0]
    web, phone = frame["panels"]
    assert web["shown_on"] == "browser" and web["screen"] == "Connect Web"
    assert web["signed_in_as"] == "ACE Test 5 (test worker)"
    assert web["played_by"] == "ACE played the worker's side"
    assert web["captured_at"] == "2026-12-10T09:00:00Z"
    # An unknown place is None, never a guess; absent fields are None.
    assert phone["shown_on"] is None and phone["screen"] is None and phone["played_by"] is None
    assert phone["signed_in_as"] is None
    assert frame["manage_links"][0]["status"] == "wrong_page"
    assert frame["manage_links"][0]["checked_at"] == "2026-12-10T09:00:00Z"
    assert frame["gallery"][0]["status"] == "ok"


SHARE = "/api/w/test-workspace/simulations/{sim}/share"


def _member(role: str):
    import uuid

    from apps.workspaces.models import Workspace, WorkspaceMembership

    user = get_user_model().objects.create(email=f"{role}-{uuid.uuid4().hex[:8]}@example.com")
    ws = Workspace.objects.get(slug="test-workspace")
    if role == "outsider":
        WorkspaceMembership.objects.filter(workspace=ws, user=user).delete()
    else:
        WorkspaceMembership.objects.filter(workspace=ws, user=user).update(role=role)
    c = Client()
    c.force_login(user)
    return c


def test_share_link_needs_membership_and_write(stored_api):
    client, _ = stored_api
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    url = SHARE.format(sim="rutf-followup-4wk")
    outsider = _member("outsider")
    assert outsider.post(url).status_code == 404
    assert outsider.delete(url).status_code == 404
    viewer = _member("viewer")
    assert viewer.post(url).status_code == 403
    assert viewer.delete(url).status_code == 403
    # A viewer is told it can't share; nothing is public by default.
    detail = viewer.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()
    assert detail["can_share"] is False and detail["share_url"] is None
    assert client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()[
        "can_share"] is True


def test_share_link_on_a_drive_only_simulation_asks_for_a_sync(stored_api):
    client, _ = stored_api
    r = client.post(SHARE.format(sim="rutf-followup-4wk"))
    assert r.status_code == 409
    assert client.post(SHARE.format(sim="nope")).status_code == 404
    detail = client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()
    assert detail["can_share"] is False and detail["share_url"] is None


def test_share_link_serves_the_simulation_read_only_until_turned_off(stored_api):
    client, _ = stored_api
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    client.post("/api/w/test-workspace/simulations/v2-sim/sync")
    r = client.post(SHARE.format(sim="rutf-followup-4wk"))
    assert r.status_code == 200, r.content
    link = r.json()["url"]
    token = link.rsplit("/sims/", 1)[1]
    assert len(token) >= 32
    # Idempotent: the same link comes back, and the members' view shows it.
    assert client.post(SHARE.format(sim="rutf-followup-4wk")).json()["url"] == link
    assert client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()[
        "share_url"] == link

    anon: Any = Client()
    r = anon.get(f"/api/opps/public/simulations/{token}")
    assert r.status_code == 200, r.content
    assert "noindex" in r.headers["X-Robots-Tag"]
    payload = r.json()
    assert payload["title"] == "RUTF follow-up survey: four weeks"
    assert len(payload["frames"]) == 2
    for key in ("source_folder_id", "share_url", "can_share", "storage"):
        assert key not in payload
    body = r.content.decode()
    assert "/files/" not in body and "/api/w/" not in body
    img = payload["frames"][0]["panels"][0]["image_url"]
    assert img.startswith(f"/api/opps/public/simulations/{token}/assets/")
    got = anon.get(img)
    assert got.status_code == 200 and got.content == PNG
    data = anon.get(payload["frames"][0]["panels"][0]["data_url"])
    assert data.status_code == 200 and data.json() == {"n": 605}

    # An asset of ANOTHER simulation does not resolve through this link.
    v2 = client.get("/api/w/test-workspace/simulations/v2-sim").json()
    other = v2["frames"][0]["gallery"][0]["image_url"].split("/assets/")[1].split("?")[0]
    assert anon.get(f"/api/opps/public/simulations/{token}/assets/{other}").status_code == 404

    # Turned off: the link 404s exactly like one that never existed.
    assert client.delete(SHARE.format(sim="rutf-followup-4wk")).status_code == 200
    gone = anon.get(f"/api/opps/public/simulations/{token}")
    never = anon.get(f"/api/opps/public/simulations/{'x' * 43}")
    assert gone.status_code == never.status_code == 404
    strip = lambda r: {k: v for k, v in r.json().items() if k != "instance"}  # noqa: E731
    assert strip(gone) == strip(never)
    assert anon.get(img).status_code == 404
    assert client.get("/api/w/test-workspace/simulations/rutf-followup-4wk").json()[
        "share_url"] is None
    # A new link is a new token.
    again = client.post(SHARE.format(sim="rutf-followup-4wk")).json()["url"]
    assert again != link


def test_a_resync_keeps_the_share_link(stored_api):
    client, _ = stored_api
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    link = client.post(SHARE.format(sim="rutf-followup-4wk")).json()["url"]
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    token = link.rsplit("/sims/", 1)[1]
    assert Client().get(f"/api/opps/public/simulations/{token}").status_code == 200


def test_shared_images_redirect_to_signed_storage(stored_api, monkeypatch):
    from apps.opps import simulation_store as store

    client, _ = stored_api
    client.post("/api/w/test-workspace/simulations/rutf-followup-4wk/sync")
    token = client.post(SHARE.format(sim="rutf-followup-4wk")).json()["url"].rsplit("/", 1)[1]

    class Signed(store.DjangoStorageAssetStore):
        def url(self, key):
            return f"https://bucket.s3.amazonaws.com/{key}?sig=1"
    monkeypatch.setattr(store, "get_store", lambda: Signed())
    panel = Client().get(f"/api/opps/public/simulations/{token}").json()["frames"][0]["panels"][0]
    r = cast(Any, Client()).get(panel["image_url"])
    assert r.status_code == 302 and r.headers["Location"].startswith("https://bucket.s3.amazonaws.com/")
    # Panel JSON is fetched by the page: same origin, streamed.
    assert Client().get(panel["data_url"]).json() == {"n": 605}
