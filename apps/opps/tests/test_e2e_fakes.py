"""The Playwright e2e fakes (apps/opps/e2e_fakes.py) never install outside e2e,
and their run dispatch does what ACE does first: create the run folder."""
from __future__ import annotations

import re

import pytest
from django.contrib.auth import get_user_model

from apps.opps import e2e_fakes

User = get_user_model()


@pytest.mark.parametrize("flag,debug", [(False, True), (True, False), (False, False)])
def test_install_refuses_outside_the_e2e_server(settings, flag, debug):
    settings.ACE_E2E_FAKES = flag
    settings.DEBUG = debug
    import apps.opps.drive_client as drive_client

    real = drive_client.get_drive_client
    with pytest.raises(RuntimeError):
        e2e_fakes.install()
    assert drive_client.get_drive_client is real


def test_production_settings_do_not_enable_the_fakes():
    from config.settings import base

    assert getattr(base, "ACE_E2E_FAKES", False) is False


@pytest.mark.django_db
def test_fake_start_turn_creates_the_run_folder(monkeypatch):
    from apps.sessions.models import Message, Session
    from apps.workspaces.models import Workspace

    monkeypatch.setattr(e2e_fakes, "_drive", None)
    user = User.objects.create_user(email="e2e@example.com")
    ws = Workspace.objects.create(slug="w", display_name="W", drive_root_folder_id="fake-1",
                                  created_by=user)
    session = Session.create_with_owner(
        owner=user, title="t", backend_kind="cli", status="active", source="web",
        opp_slug=e2e_fakes.E2E_OPP, workspace=ws)
    msg = Message.objects.create(session=session, turn_index=1, role="assistant",
                                 content={"text": ""}, plaintext="", status="pending")

    e2e_fakes._start_turn(msg.id)

    d = e2e_fakes.drive()
    runs = d.list_files(d.folder_id(f"ACE/{e2e_fakes.E2E_OPP}/runs"))
    assert len(runs) == 1 and re.fullmatch(r"\d{8}-\d{4}", runs[0].name)
    state = d.list_files(runs[0].id)[0]
    assert state.name == "run_state.yaml" and state.modified_time
    msg.refresh_from_db()
    assert msg.status == "complete"
    assert e2e_fakes.ace_root_folder_id() == "fake-1"
