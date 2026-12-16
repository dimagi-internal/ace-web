"""OppConsumer authorization: workspace in the URL, membership checked live.

The Workbench socket used to check only that the user was signed in, and its
group and edit buffer carried no workspace — so any signed-in user could read
another workspace's decision edits as they were broadcast and write the buffer
a member's later decisions commit treats as authoritative. These tests pin the
rule in docs/architecture/realtime.md § OppConsumer.

Users made with ``create_user`` in this package are auto-owners of
``test-workspace`` (``apps/opps/tests/conftest.py``); every workspace here is a
different one, so membership in it is exactly what each test sets up.
"""
import sys
import types as _types

if "daphne" not in sys.modules:
    _daphne = _types.ModuleType("daphne")
    _daphne_testing = _types.ModuleType("daphne.testing")
    _daphne_testing.DaphneProcess = object  # type: ignore[attr-defined]
    _daphne.testing = _daphne_testing  # type: ignore[attr-defined]
    sys.modules["daphne"] = _daphne
    sys.modules["daphne.testing"] = _daphne_testing

import pytest  # noqa: E402
from asgiref.sync import sync_to_async  # noqa: E402
from channels.layers import get_channel_layer  # noqa: E402
from channels.routing import URLRouter  # noqa: E402
from channels.testing.websocket import WebsocketCommunicator  # noqa: E402
from django.conf import settings  # noqa: E402
from django.contrib.auth import SESSION_KEY, get_user_model  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402

from apps.common.channels_auth import AceSessionAuthMiddleware  # noqa: E402
from apps.opps.consumers import CLOSE_FORBIDDEN, group_name  # noqa: E402
from apps.opps.decisions_buffer import get_edits  # noqa: E402
from apps.opps.routing import websocket_urlpatterns  # noqa: E402
from apps.workspaces.models import Workspace, WorkspaceMembership  # noqa: E402

pytestmark = pytest.mark.django_db(transaction=True)

SLUG = "malaria-pilot"
RUN = "run-001"


def _path(ws: str) -> str:
    return f"/ws/w/{ws}/opps/{SLUG}/runs/{RUN}/"


@sync_to_async
def _workspace(slug: str) -> Workspace:
    founder = get_user_model().objects.create_user(email=f"founder@{slug}.org")
    return Workspace.objects.create(
        slug=slug, display_name=slug, drive_root_folder_id=f"root-{slug}", created_by=founder,
    )


@sync_to_async
def _user(email: str, ws: Workspace | None = None, role: str | None = None):
    u = get_user_model().objects.create_user(email=email, display_name=email.split("@")[0])
    if ws is not None:
        WorkspaceMembership.objects.create(workspace=ws, user=u, role=role)
    return u


def _cookie(user):
    store = SessionStore()
    store[SESSION_KEY] = str(user.pk)
    store["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
    store["_auth_user_hash"] = user.get_session_auth_hash()
    store.save()
    return store.session_key


async def _connect(user, path: str):
    key = await sync_to_async(_cookie)(user)
    comm = WebsocketCommunicator(
        AceSessionAuthMiddleware(URLRouter(websocket_urlpatterns)),
        path,
        headers=[(b"cookie", f"{settings.SESSION_COOKIE_NAME}={key}".encode())],
    )
    connected, code = await comm.connect()
    return comm, connected, code


def _edit(row_id="row-1", answer="No"):
    return {"type": "decision.edit", "row_id": row_id, "new_answer": answer}


async def test_non_member_cannot_connect():
    ws = await _workspace("ws-a")
    outsider = await _user("outsider@x.org")

    _, connected, code = await _connect(outsider, _path(ws.slug))

    assert connected is False
    assert code == CLOSE_FORBIDDEN


async def test_unknown_workspace_closes_like_a_foreign_one():
    """Same close code whether the workspace exists or not: the socket must
    not confirm which workspaces exist."""
    await _workspace("ws-a")
    outsider = await _user("outsider@x.org")

    _, _, foreign = await _connect(outsider, _path("ws-a"))
    _, connected, missing = await _connect(outsider, _path("no-such-ws"))

    assert connected is False
    assert foreign == missing == CLOSE_FORBIDDEN


async def test_non_member_cannot_hear_or_write_another_workspaces_opp():
    ws = await _workspace("ws-a")
    editor = await _user("editor@a.org", ws, "editor")
    outsider = await _user("outsider@x.org")

    comm_ed, ok, _ = await _connect(editor, _path(ws.slug))
    assert ok
    _, connected, _ = await _connect(outsider, _path(ws.slug))
    assert connected is False

    await comm_ed.send_json_to(_edit())
    assert (await comm_ed.receive_json_from())["event"] == "decision.edited"
    assert set(await sync_to_async(get_edits)(ws.slug, SLUG, RUN)) == {"row-1"}
    await comm_ed.disconnect()


async def test_viewer_reads_edits_but_cannot_write():
    ws = await _workspace("ws-a")
    editor = await _user("editor@a.org", ws, "editor")
    viewer = await _user("viewer@a.org", ws, "viewer")

    comm_ed, ok_ed, _ = await _connect(editor, _path(ws.slug))
    comm_vw, ok_vw, _ = await _connect(viewer, _path(ws.slug))
    assert ok_ed and ok_vw

    # The viewer's write is refused and never reaches the buffer or the group.
    await comm_vw.send_json_to(_edit("row-v", "Hijacked"))
    rejected = await comm_vw.receive_json_from()
    assert rejected["event"] == "decision.rejected"
    assert rejected["data"]["row_id"] == "row-v"
    await comm_vw.send_json_to({"type": "decision.revert", "row_id": "row-e"})
    assert (await comm_vw.receive_json_from())["event"] == "decision.rejected"
    assert await comm_ed.receive_nothing() is True
    assert await sync_to_async(get_edits)(ws.slug, SLUG, RUN) == {}

    # The editor's write lands, and the viewer hears it.
    await comm_ed.send_json_to(_edit("row-e", "Yes"))
    assert (await comm_ed.receive_json_from())["data"]["row_id"] == "row-e"
    heard = await comm_vw.receive_json_from()
    assert heard["event"] == "decision.edited"
    assert heard["data"]["new_answer"] == "Yes"
    assert set(await sync_to_async(get_edits)(ws.slug, SLUG, RUN)) == {"row-e"}

    await comm_ed.disconnect()
    await comm_vw.disconnect()


async def test_same_slug_in_two_workspaces_shares_neither_group_nor_buffer():
    ws_a = await _workspace("ws-a")
    ws_b = await _workspace("ws-b")
    alice = await _user("alice@a.org", ws_a, "editor")
    bob = await _user("bob@b.org", ws_b, "editor")

    assert group_name("ws-a", SLUG, RUN) != group_name("ws-b", SLUG, RUN)

    comm_a, ok_a, _ = await _connect(alice, _path(ws_a.slug))
    comm_b, ok_b, _ = await _connect(bob, _path(ws_b.slug))
    assert ok_a and ok_b

    await comm_a.send_json_to(_edit("row-a", "A"))
    assert (await comm_a.receive_json_from())["data"]["row_id"] == "row-a"
    assert await comm_b.receive_nothing() is True

    assert set(await sync_to_async(get_edits)("ws-a", SLUG, RUN)) == {"row-a"}
    assert await sync_to_async(get_edits)("ws-b", SLUG, RUN) == {}

    await comm_a.disconnect()
    await comm_b.disconnect()


async def test_member_removed_mid_session_stops_hearing_and_is_dropped():
    ws = await _workspace("ws-a")
    editor = await _user("editor@a.org", ws, "editor")
    leaver = await _user("leaver@a.org", ws, "viewer")

    comm_ed, _, _ = await _connect(editor, _path(ws.slug))
    comm_lv, ok, _ = await _connect(leaver, _path(ws.slug))
    assert ok

    await sync_to_async(
        WorkspaceMembership.objects.filter(workspace=ws, user=leaver).delete
    )()

    await comm_ed.send_json_to(_edit("row-1", "Secret"))
    await comm_ed.receive_json_from()
    out = await comm_lv.receive_output()
    assert out == {"type": "websocket.close", "code": CLOSE_FORBIDDEN}

    await comm_ed.disconnect()


async def test_member_demoted_mid_session_cannot_write():
    ws = await _workspace("ws-a")
    user = await _user("demoted@a.org", ws, "editor")
    comm, ok, _ = await _connect(user, _path(ws.slug))
    assert ok

    await sync_to_async(
        WorkspaceMembership.objects.filter(workspace=ws, user=user).update
    )(role="viewer")

    await comm.send_json_to(_edit())
    assert (await comm.receive_json_from())["event"] == "decision.rejected"
    assert await sync_to_async(get_edits)(ws.slug, SLUG, RUN) == {}
    await comm.disconnect()


async def test_unscoped_legacy_route_is_gone():
    comm = WebsocketCommunicator(URLRouter(websocket_urlpatterns), f"/ws/opps/{SLUG}/")
    with pytest.raises(ValueError, match="No route found"):
        await comm.connect()


async def test_group_event_from_another_workspace_is_not_relayed():
    """A broadcast to ws-b's group never reaches a ws-a socket."""
    ws_a = await _workspace("ws-a")
    alice = await _user("alice@a.org", ws_a, "viewer")
    comm, ok, _ = await _connect(alice, _path(ws_a.slug))
    assert ok

    await get_channel_layer().group_send(
        group_name("ws-b", SLUG, RUN),
        {"type": "decision.reverted", "row_id": "row-1", "editor_email": "bob@b.org"},
    )
    assert await comm.receive_nothing() is True
    await comm.disconnect()
