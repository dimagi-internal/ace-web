"""A Google call never waits with a pooled database connection checked out."""
from unittest.mock import MagicMock, patch

import httplib2
import pytest
from google.auth.credentials import AnonymousCredentials

from apps.common import db
from apps.opps.drive_client import GoogleDriveClient


def _conn(*, pool=True, atomic=False, autocommit=True, connected=True):
    conn = MagicMock()
    conn.settings_dict = {"OPTIONS": {"pool": {"max_size": 8}} if pool else {}}
    conn.connection = object() if connected else None
    conn.in_atomic_block = atomic
    conn.get_autocommit.return_value = autocommit
    return conn


@pytest.mark.parametrize(
    ("state", "released"),
    [
        ({}, True),
        ({"pool": False}, False),
        ({"atomic": True}, False),
        ({"autocommit": False}, False),
        ({"connected": False}, False),
    ],
)
def test_releases_only_an_idle_pooled_connection(state, released):
    conn = _conn(**state)
    with patch.object(db, "connections") as connections:
        connections.all.return_value = [conn]
        db.release_pooled_connections()
    assert conn.close.called is released


@pytest.mark.parametrize("call", ["get_file", "list_files"])
def test_the_connection_is_back_before_google_is_called(call):
    """Both transports: the service's own (get_file) and the per-thread one (list_files)."""
    order = []

    def google(self, uri, *args, **kwargs):
        order.append("google")
        body = b'{"id": "f", "name": "n", "mimeType": "text/plain", "files": []}'
        return httplib2.Response({"status": "200", "content-type": "application/json"}), body

    client = GoogleDriveClient(AnonymousCredentials())
    with (
        patch("apps.opps.drive_client.release_pooled_connections",
              side_effect=lambda: order.append("released")),
        patch.object(httplib2.Http, "request", google),
    ):
        getattr(client, call)("f")
    assert order == ["released", "google"]
