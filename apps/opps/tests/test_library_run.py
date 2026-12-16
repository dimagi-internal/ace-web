"""PovGrad library → ACE run: the Program design tab's backend.

POST /api/w/{ws}/opps/{slug}/actions/run and GET/PUT .../library-program.
Spec: ace docs/superpowers/specs/2026-12-10-povgrad-library-app-and-ace-web-embed.md § 4.
"""
from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from apps.opps.library_run import LIBRARY_SOURCE
from apps.opps.models import OppWorkspace
from apps.opps.tests.fixtures.fake_drive import FakeDriveClient
from apps.sessions.models import Session
from apps.workspaces.models import Workspace, WorkspaceMembership

User = get_user_model()

URL = "/api/w/ws1/opps/opp-1/actions/run"
LINK_URL = "/api/w/ws1/opps/opp-1/library-program"


def _payload(**over) -> dict:
    body = {
        "program_id": "prog-1",
        "program_name": "Smallholder Seasonal",
        "program_version": "v0.7",
        "library_version": "v2.3",
        "documents": [
            {"kind": "pdd", "title": "Smallholder Seasonal PDD v0.7", "markdown": "# PDD\n\nBody"},
            {"kind": "summary", "title": "Smallholder Seasonal at a glance",
             "markdown": "Short summary"},
        ],
        "idempotency_key": "",
    }
    body.update(over)
    return body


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


def _login(client, ws, email: str, role: str | None):
    user = User.objects.create_user(email=email)
    if role:
        WorkspaceMembership.objects.create(workspace=ws, user=user, role=role)
    client.force_login(user)
    return user


@pytest.fixture
def drive():
    return FakeDriveClient.from_tree({"ACE": {"opp-1": {"opp.yaml": "slug: opp-1\n"}}})


@pytest.fixture
def wired(monkeypatch, drive):
    """Real start_library_run against a fake Drive; preflights pass; the turn
    dispatch is captured."""
    started: list[int] = []
    monkeypatch.setattr(
        "apps.opps.access.resolve_ace_root_folder_id", lambda w: drive.folder_id("ACE"))
    monkeypatch.setattr("apps.opps.drive_client.get_drive_client", lambda workspace: drive)
    monkeypatch.setattr("apps.canopy.run_dispatch.preflight_run_actor", lambda email: None)
    monkeypatch.setattr(
        "apps.canopy.run_dispatch.start_turn", lambda mid, **kw: started.append(mid))
    return started


def _post(client, body):
    return client.post(URL, data=body, content_type="application/json")


# --- model -----------------------------------------------------------------


@pytest.mark.django_db
def test_library_program_id_defaults_to_null(ws):
    row = OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=ws.created_by)
    row.refresh_from_db()
    assert row.library_program_id is None
    row.library_program_id = "rec-123"
    row.save()
    row.refresh_from_db()
    assert row.library_program_id == "rec-123"


# --- GET/PUT library-program -----------------------------------------------


@pytest.mark.django_db
def test_get_library_program_unlinked_carries_embed_config(client, ws, settings):
    settings.CANOPY_PUBLIC_BASE_URL = "https://canopy.example.org"
    settings.CANOPY_APP_NAME = "ace-web"
    settings.CANOPY_WORKSPACE = "connect"
    _login(client, ws, "viewer@example.com", "viewer")
    body = client.get(LINK_URL).json()
    assert body == {
        "library_program_id": None,
        "library_program_name": None,
        "library_program_version": None,
        "library_program_label": None,
        "canopy_base_url": "https://canopy.example.org",
        "canopy_app": "ace-web",
        "canopy_workspace": "connect",
        "app_key": "povgrad-library",
        "library_url": "https://canopy.example.org/w/connect/apps/povgrad-library/programs",
        "can_edit": False,
    }


@pytest.mark.django_db
def test_get_library_program_falls_back_to_absolute_base_in_dev(client, ws, settings):
    settings.CANOPY_PUBLIC_BASE_URL = "/canopy"
    settings.CANOPY_BASE_URL = "http://127.0.0.1:8001/"
    _login(client, ws, "e@example.com", "editor")
    body = client.get(LINK_URL).json()
    assert body["canopy_base_url"] == "http://127.0.0.1:8001"
    assert body["can_edit"] is True


@pytest.mark.django_db
def test_put_library_program_sets_and_clears(client, ws):
    _login(client, ws, "e@example.com", "editor")
    r = client.put(LINK_URL, data={"library_program_id": " rec-9 "},
                   content_type="application/json")
    assert r.status_code == 200
    assert r.json()["library_program_id"] == "rec-9"
    assert OppWorkspace.objects.get(workspace=ws, slug="opp-1").library_program_id == "rec-9"
    r = client.put(LINK_URL, data={"library_program_id": None}, content_type="application/json")
    assert r.json()["library_program_id"] is None


@pytest.mark.django_db
def test_get_library_program_carries_the_stored_name(client, ws):
    user = _login(client, ws, "e@example.com", "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="smallholder-seasonal-v07",
        library_program_name="Smallholder Seasonal", library_program_version="v0.7")
    body = client.get(LINK_URL).json()
    assert body["library_program_id"] == "smallholder-seasonal-v07"
    assert body["library_program_name"] == "Smallholder Seasonal"
    assert body["library_program_version"] == "v0.7"
    assert body["library_program_label"] == "Smallholder Seasonal v0.7"


@pytest.mark.django_db
def test_get_library_program_without_a_stored_name_has_no_label(client, ws):
    """Rows linked before the name was kept fall back gracefully."""
    user = _login(client, ws, "e@example.com", "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="smallholder-seasonal-v07")
    body = client.get(LINK_URL).json()
    assert body["library_program_id"] == "smallholder-seasonal-v07"
    assert body["library_program_name"] is None
    assert body["library_program_label"] is None


@pytest.mark.django_db
def test_relinking_forgets_the_old_programs_name(client, ws):
    user = _login(client, ws, "e@example.com", "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="prog-1",
        library_program_name="Smallholder Seasonal", library_program_version="v0.7")
    # Saving the same id keeps the name.
    r = client.put(LINK_URL, data={"library_program_id": "prog-1"},
                   content_type="application/json")
    assert r.json()["library_program_label"] == "Smallholder Seasonal v0.7"
    r = client.put(LINK_URL, data={"library_program_id": "prog-2"},
                   content_type="application/json")
    assert r.json()["library_program_id"] == "prog-2"
    assert r.json()["library_program_label"] is None
    row = OppWorkspace.objects.get(workspace=ws, slug="opp-1")
    assert (row.library_program_name, row.library_program_version) == (None, None)


@pytest.mark.django_db
def test_put_library_program_403_for_viewer(client, ws):
    _login(client, ws, "v@example.com", "viewer")
    r = client.put(LINK_URL, data={"library_program_id": "x"}, content_type="application/json")
    assert r.status_code == 403


@pytest.mark.django_db
def test_library_program_404_for_non_member(client, ws):
    _login(client, ws, "n@example.com", None)
    assert client.get(LINK_URL).status_code == 404


# --- POST actions/run: permissions -----------------------------------------


@pytest.mark.django_db
def test_run_404_for_non_member(client, ws, wired):
    _login(client, ws, "n@example.com", None)
    assert _post(client, _payload()).status_code == 404
    assert wired == []


@pytest.mark.django_db
def test_run_403_for_viewer(client, ws, wired):
    _login(client, ws, "v@example.com", "viewer")
    r = _post(client, _payload())
    assert r.status_code == 403
    assert wired == []


@pytest.mark.django_db
def test_run_401_anonymous(client, ws, wired):
    assert _post(client, _payload()).status_code == 401


# --- payload validation ----------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("mutate", [
    lambda b: b.update(documents=[]),
    lambda b: b.update(documents=[{"kind": "slides", "title": "t", "markdown": "m"}]),
    lambda b: b.update(documents=[{"kind": "summary", "title": "t", "markdown": "m"}]),  # no pdd
    lambda b: b.update(documents=[{"kind": "pdd", "title": "", "markdown": "m"}]),
    lambda b: b.update(documents=[{"kind": "pdd", "title": "t", "markdown": ""}]),
    lambda b: b.pop("program_id"),
    lambda b: b.pop("library_version"),
])
def test_run_422_bad_payload(client, ws, wired, mutate):
    _login(client, ws, "e@example.com", "editor")
    body = _payload()
    mutate(body)
    assert _post(client, body).status_code == 422
    assert wired == []


@pytest.mark.django_db
def test_run_422_over_two_megabytes(client, ws, wired):
    _login(client, ws, "e@example.com", "editor")
    big = "x" * (1024 * 1024 + 1)
    body = _payload(documents=[
        {"kind": "pdd", "title": "a", "markdown": big},
        {"kind": "common", "title": "b", "markdown": big},
    ])
    assert _post(client, body).status_code == 422
    assert wired == []


@pytest.mark.django_db
def test_run_ignores_fields_the_library_adds_later(client, ws, wired):
    _login(client, ws, "e@example.com", "editor")
    body = _payload(new_field={"x": 1})
    body["documents"][0]["extra"] = "y"
    assert _post(client, body).status_code == 202


# --- happy path: Drive writes, session, turn -------------------------------


@pytest.mark.django_db
def test_run_writes_docs_creates_session_and_starts_turn(client, ws, wired, drive):
    user = _login(client, ws, "e@example.com", "editor")
    r = _post(client, _payload())
    assert r.status_code == 202, r.content
    body = r.json()
    assert body["run_url"] == "/w/ws1/opps/opp-1?view=runs"
    assert body["superseded_count"] == 0

    inputs = drive.folder_id("ACE/opp-1/inputs")
    files = {f.name: f for f in drive.list_files(inputs)}
    title = next(n for n in files if n.startswith("Smallholder Seasonal PDD v0.7"))
    assert title.startswith("Smallholder Seasonal PDD v0.7 (library v2.3, 20")
    pdd = files[title]
    assert pdd.mime_type == "application/vnd.google-apps.document"
    assert drive.get_content(pdd.id, pdd.mime_type).content == "# PDD\n\nBody"
    assert drive.app_properties(pdd.id) == {
        "source": LIBRARY_SOURCE, "kind": "pdd", "program_id": "prog-1",
        "library_version": "v2.3",
    }
    assert len(files) == 2

    session = Session.objects.get(slug=body["session_id"])
    assert session.owner == user
    assert session.workspace == ws
    assert session.opp_slug == "opp-1"
    turn0 = session.messages.get(turn_index=0)
    assert turn0.plaintext == "/ace:run ws1/opp-1"
    assistant = session.messages.get(turn_index=1)
    assert assistant.status == "pending"
    assert wired == [assistant.id]

    # The first run links the opp to the program it was started from, and
    # keeps the program's name so the tab shows it rather than the key.
    row = OppWorkspace.objects.get(workspace=ws, slug="opp-1")
    assert row.library_program_id == "prog-1"
    assert (row.library_program_name, row.library_program_version) == (
        "Smallholder Seasonal", "v0.7")
    assert client.get(LINK_URL).json()["library_program_label"] == "Smallholder Seasonal v0.7"


@pytest.mark.django_db
def test_run_on_an_already_linked_opp_fills_in_the_name(client, ws, wired, drive):
    user = _login(client, ws, "e@example.com", "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="prog-1")
    assert _post(client, _payload(program_version="v0.8")).status_code == 202
    row = OppWorkspace.objects.get(workspace=ws, slug="opp-1")
    assert (row.library_program_name, row.library_program_version) == (
        "Smallholder Seasonal", "v0.8")
    # A payload without a name keeps what is stored.
    assert _post(client, _payload(program_name="", program_version="",
                                  idempotency_key="k2", force=True)).status_code == 202
    row.refresh_from_db()
    assert row.library_program_name == "Smallholder Seasonal"


@pytest.mark.django_db
def test_second_run_supersedes_earlier_library_docs_only(client, ws, wired, drive):
    _login(client, ws, "e@example.com", "editor")
    # A hand-written input that is NOT library output must stay put.
    assert _post(client, _payload()).status_code == 202
    inputs = drive.folder_id("ACE/opp-1/inputs")
    drive.upload_file(inputs, "notes.md", "mine", "text/markdown")

    second = _payload(library_version="v2.4", force=True)
    r = _post(client, second)
    assert r.status_code == 202
    assert r.json()["superseded_count"] == 2

    names = sorted(f.name for f in drive.list_files(inputs))
    assert "notes.md" in names
    assert "superseded" in names
    current = [n for n in names if n not in ("notes.md", "superseded")]
    assert len(current) == 2 and all("library v2.4" in n for n in current)
    old = [f.name for f in drive.list_files(drive.folder_id("ACE/opp-1/inputs/superseded"))]
    assert len(old) == 2 and all("library v2.3" in n for n in old)
    assert len(wired) == 2


@pytest.mark.django_db
def test_run_409_when_program_differs_from_linked(client, ws, wired, drive):
    user = _login(client, ws, "e@example.com", "editor")
    OppWorkspace.objects.create(
        workspace=ws, slug="opp-1", display_name="Opp", created_by=user,
        library_program_id="other-prog")
    r = _post(client, _payload())
    assert r.status_code == 409
    assert r.json()["extras"]["code"] == "library_program_mismatch"
    assert "other-prog" in r.json()["title"]
    assert "Smallholder Seasonal v0.7 (prog-1)" in r.json()["title"]
    assert wired == []
    # Nothing written to Drive.
    assert [f.name for f in drive.list_files(drive.folder_id("ACE/opp-1"))] == ["opp.yaml"]


@pytest.mark.django_db
def test_run_404_when_opp_has_no_drive_folder(client, ws, wired, drive):
    _login(client, ws, "e@example.com", "editor")
    r = client.post("/api/w/ws1/opps/missing/actions/run", data=_payload(),
                    content_type="application/json")
    assert r.status_code == 404
    assert "no Drive folder" in r.json()["title"]
    assert wired == []
    assert not Session.objects.exists()


@pytest.mark.django_db
def test_run_refused_by_preflight_writes_nothing(client, ws, wired, drive, monkeypatch):
    from apps.canopy.run_dispatch import RunActorUnresolvable

    def _contact(email):
        raise RunActorUnresolvable(email)

    monkeypatch.setattr("apps.canopy.run_dispatch.preflight_run_actor", _contact)
    _login(client, ws, "e@example.com", "editor")
    r = _post(client, _payload())
    assert r.status_code == 409
    assert r.json()["extras"]["code"] == "run_actor_unresolvable"
    assert [f.name for f in drive.list_files(drive.folder_id("ACE/opp-1"))] == ["opp.yaml"]
    assert not Session.objects.exists()


# --- idempotency -------------------------------------------------------------


@pytest.mark.django_db
def test_repeat_idempotency_key_returns_first_result(client, ws, wired, drive):
    _login(client, ws, "e@example.com", "editor")
    first = _post(client, _payload(idempotency_key="click-1"))
    again = _post(client, _payload(idempotency_key="click-1"))
    assert first.status_code == again.status_code == 202
    assert again.json() == first.json()
    assert len(wired) == 1
    assert Session.objects.count() == 1
    inputs = drive.folder_id("ACE/opp-1/inputs")
    assert len(drive.list_files(inputs)) == 2  # no second set, nothing superseded


@pytest.mark.django_db
def test_different_idempotency_key_starts_a_new_run(client, ws, wired):
    """A new key is a new start; within the window it needs `force`."""
    _login(client, ws, "e@example.com", "editor")
    a = _post(client, _payload(idempotency_key="click-1")).json()
    b = _post(client, _payload(idempotency_key="click-2", force=True)).json()
    assert a["session_id"] != b["session_id"]
    assert len(wired) == 2


@pytest.mark.django_db
def test_failed_attempt_does_not_pin_the_key(client, ws, wired, monkeypatch):
    from apps.canopy.run_dispatch import RunActorUnresolvable

    def _contact(email):
        raise RunActorUnresolvable(email)

    _login(client, ws, "e@example.com", "editor")
    monkeypatch.setattr("apps.canopy.run_dispatch.preflight_run_actor", _contact)
    assert _post(client, _payload(idempotency_key="k")).status_code == 409
    monkeypatch.setattr("apps.canopy.run_dispatch.preflight_run_actor", lambda email: None)
    assert _post(client, _payload(idempotency_key="k")).status_code == 202


@pytest.mark.django_db
def test_in_flight_key_is_refused(client, ws, wired):
    from apps.opps.library_run import idempotency_cache_key

    user = _login(client, ws, "e@example.com", "editor")
    cache.add(f"{idempotency_cache_key(ws, 'opp-1', user, 'k')}:lock", True)
    r = _post(client, _payload(idempotency_key="k"))
    assert r.status_code == 409
    assert r.json()["extras"]["code"] == "run_already_starting"
    assert wired == []


@pytest.mark.django_db
def test_second_start_within_the_window_is_refused(client, ws, wired, drive):
    """ace-web#991: a reload mints a new key, so the server refuses a second
    start on the same opp until the person confirms it."""
    _login(client, ws, "e@example.com", "editor")
    first = _post(client, _payload(idempotency_key="click-1"))
    assert first.status_code == 202
    r = _post(client, _payload(idempotency_key="after-reload"))
    assert r.status_code == 409
    body = r.json()
    assert body["extras"]["code"] == "run_recently_started"
    assert body["extras"]["session_id"] == first.json()["session_id"]
    assert "Start another anyway?" in body["title"]
    assert len(wired) == 1  # no second turn
    inputs = drive.folder_id("ACE/opp-1/inputs")
    assert not any(f.name == "superseded" for f in drive.list_files(inputs))


@pytest.mark.django_db
def test_force_starts_a_second_run(client, ws, wired):
    _login(client, ws, "e@example.com", "editor")
    assert _post(client, _payload(idempotency_key="a")).status_code == 202
    r = _post(client, _payload(idempotency_key="b", force=True))
    assert r.status_code == 202
    assert len(wired) == 2


@pytest.mark.django_db
def test_an_old_run_does_not_block(client, ws, wired):
    from datetime import timedelta

    from django.utils import timezone

    from apps.opps.library_run import RECENT_RUN_WINDOW_SECONDS
    from apps.sessions.models import Session

    _login(client, ws, "e@example.com", "editor")
    assert _post(client, _payload(idempotency_key="a")).status_code == 202
    Session.objects.filter(opp_slug="opp-1").update(
        created_at=timezone.now() - timedelta(seconds=RECENT_RUN_WINDOW_SECONDS + 60))
    assert _post(client, _payload(idempotency_key="b")).status_code == 202


@pytest.mark.django_db
def test_a_start_in_flight_on_the_opp_refuses_any_key(client, ws, wired):
    from apps.opps.library_run import opp_lock_cache_key

    _login(client, ws, "e@example.com", "editor")
    cache.add(opp_lock_cache_key(ws, "opp-1"), True)
    r = _post(client, _payload(idempotency_key="fresh-key"))
    assert r.status_code == 409
    assert r.json()["extras"]["code"] == "run_already_starting"
    assert wired == []


# --- NewOppDialog contract (the dialog sent `display_name`) -----------------


@pytest.mark.django_db
def test_create_opp_refuses_display_name_and_takes_title(client, ws, monkeypatch):
    """OppCreateIn is strict: the field is `title`. The New opp dialog sent
    `display_name` (and no `title`), so every create from the UI was a 422."""
    _login(client, ws, "e@example.com", "editor")
    seen = {}

    def _create(workspace, user, body):
        seen["title"] = body.title
        return {"slug": body.slug, "title": body.title, "current_phase": None,
                "current_skill": None, "run_count": 1, "last_run_id": None,
                "updated_at": None}

    monkeypatch.setattr("apps.opps.api.create_opp_and_return_card", _create)
    old = client.post("/api/w/ws1/opps", data={
        "slug": "new-opp", "display_name": "New Opp", "idea": "x", "mode": "review",
    }, content_type="application/json")
    assert old.status_code == 422
    new = client.post("/api/w/ws1/opps", data={
        "slug": "new-opp", "title": "New Opp", "idea": "x", "mode": "review",
    }, content_type="application/json")
    assert new.status_code == 201
    assert seen["title"] == "New Opp"


@pytest.mark.django_db
def test_program_json_is_written_verbatim_as_a_tagged_json_file(client, ws, wired, drive):
    """The library's machine-readable program (kind ``program-json``) is ACE's
    to parse: it lands as a plain .json file, bytes unchanged, tagged like the
    Docs so the next run supersedes it too."""
    _login(client, ws, "e@example.com", "editor")
    body = _payload()
    program = '{"program": "prog-1", "components": [{"key": "savings", "on": true}]}'
    body["documents"].append({
        "kind": "program-json", "title": "Smallholder Seasonal program.json", "markdown": program,
    })
    r = _post(client, body)
    assert r.status_code == 202, r.content

    inputs = drive.folder_id("ACE/opp-1/inputs")
    files = {f.name: f for f in drive.list_files(inputs)}
    name = next(n for n in files if n.startswith("Smallholder Seasonal program.json"))
    assert name.endswith(".json")
    f = files[name]
    assert f.mime_type == "application/json"
    assert drive.get_content(f.id, f.mime_type).content == program
    assert drive.app_properties(f.id)["kind"] == "program-json"
