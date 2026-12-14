"""Playwright E2E fakes: an in-memory Drive and a run dispatch that "runs" ACE.

The e2e server (``config.asgi_e2e``, ``config.settings.e2e``) has no Google
service account and no canopy runner, so the opp pages that read Drive and
the start-run endpoint that dispatches a turn cannot be exercised for real.
``install()`` swaps exactly those seams, process-wide:

* ``apps.opps.drive_client.get_drive_client`` → one shared in-memory
  ``FakeDriveClient`` holding ``ACE/<E2E_OPP>/opp.yaml`` (every reader imports
  it lazily, so patching the module attribute reaches them all). Files it
  creates are stamped with a real ``modifiedTime``, as Drive does.
* ``apps.canopy.run_dispatch.preflight_run_actor`` → allow.
* ``apps.canopy.run_dispatch.start_turn`` → what ACE's ``/ace:run`` does first:
  create ``runs/<YYYYMMDD-HHMM>/run_state.yaml`` (UTC start) for the session's
  opp, and mark the turn complete.

Refuses to install unless ``settings.ACE_E2E_FAKES`` and ``DEBUG`` are both
true — only ``config/settings/e2e.py`` sets the first, and production runs
with ``DEBUG=False`` — so it can never be active in a deployed ace-web.
"""
from __future__ import annotations

import datetime as dt
import logging
import threading

log = logging.getLogger(__name__)

#: The opp the e2e Drive holds. Its ACE folder is the workspace's Drive root.
E2E_OPP = "povgrad-e2e"
E2E_OPP_YAML = (
    "display_name: PovGrad E2E\n"
    f"slug: {E2E_OPP}\n"
    "created_at: 2026-12-01T09:00:00Z\n"
    "created_by: e2e@dimagi.com\n"
)

_lock = threading.Lock()
_drive = None


def _now_iso() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _make_drive():
    from apps.opps.tests.fixtures.fake_drive import FakeDriveClient

    class E2EDrive(FakeDriveClient):
        """Thread-safe enough for one uvicorn process; stamps modifiedTime."""

        def create_folder(self, parent_id, name):
            with _lock:
                nid = super().create_folder(parent_id, name)
                self._nodes_by_id[nid].modified_time = _now_iso()
                return nid

        def upload_file(self, parent_id, name, content, mime_type):
            with _lock:
                nid = super().upload_file(parent_id, name, content, mime_type)
                self._nodes_by_id[nid].modified_time = _now_iso()
                return nid

        def move_file(self, file_id, new_parent_id):
            with _lock:
                return super().move_file(file_id, new_parent_id)

    return E2EDrive.from_tree({"ACE": {E2E_OPP: {"opp.yaml": E2E_OPP_YAML}}})


def drive():
    """The process's e2e Drive (created on first use)."""
    global _drive
    with _lock:
        if _drive is None:
            _drive = _make_drive()
        return _drive


def ace_root_folder_id() -> str:
    return drive().folder_id("ACE")


def _get_drive_client(workspace=None, on_behalf_of=None):
    return drive()


def _preflight_run_actor(email: str) -> None:
    return None


def _start_turn(assistant_message_id: int, *, actor=None) -> None:
    """Stand-in for ACE starting ``/ace:run``: mint the run folder."""
    from django.utils import timezone

    from apps.opps.sync import _find_child_folder
    from apps.sessions.models import Message

    msg = Message.objects.select_related("session").get(pk=assistant_message_id)
    slug = msg.session.opp_slug
    d = drive()
    opp = _find_child_folder(d.list_files(ace_root_folder_id()), slug)
    if opp is None:
        log.warning("e2e start_turn: no Drive folder for opp %r", slug)
        return
    runs = _find_child_folder(d.list_files(opp.id), "runs")
    runs_id = runs.id if runs else d.create_folder(opp.id, "runs")
    now = dt.datetime.now(dt.UTC)
    run_id = now.strftime("%Y%m%d-%H%M")
    existing = _find_child_folder(d.list_files(runs_id), run_id)
    run_folder = existing.id if existing else d.create_folder(runs_id, run_id)
    d.upload_file(
        run_folder,
        "run_state.yaml",
        (
            "current_phase: idea-to-design\n"
            "current_step: idea-to-pdd\n"
            "mode: auto\n"
            f"started_at: {now.strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
            f"initiated_by: {msg.session.requested_by or 'e2e@dimagi.com'}\n"
        ),
        "application/x-yaml",
    )
    Message.objects.filter(pk=assistant_message_id).update(
        status="complete", completed_at=timezone.now(),
        content={"text": f"Started run {run_id}."}, plaintext=f"Started run {run_id}.",
    )


def install() -> None:
    from django.conf import settings

    if not (getattr(settings, "ACE_E2E_FAKES", False) and settings.DEBUG):
        raise RuntimeError("apps.opps.e2e_fakes is for the Playwright e2e server only")

    import apps.canopy.run_dispatch as run_dispatch
    import apps.opps.drive_client as drive_client

    drive_client.get_drive_client = _get_drive_client  # type: ignore[assignment]
    run_dispatch.preflight_run_actor = _preflight_run_actor  # type: ignore[assignment]
    run_dispatch.start_turn = _start_turn  # type: ignore[assignment]
    log.warning("e2e fakes installed: in-memory Drive (root %s), fake run dispatch",
                ace_root_folder_id())
