"""Contract tests for apps.auth.api."""
import pytest
from django.contrib.auth import get_user_model

User = get_user_model()

_FAKE_ME = {
    "id": 1,
    "email": "user@example.com",
    "display_name": "Test User",
    "is_staff": False,
    "workspaces": [{"slug": "my-ws", "name": "My Workspace"}],
}

_FAKE_CLI_STATUS = {
    "authenticated": True,
    "user": {"has_blob": True, "token_prefix": "sk-ant-oa"},
    "global_": {"has_blob": True},
}


@pytest.fixture
def auth_client(db, client):
    user = User.objects.create_user(email="user@example.com")
    client.force_login(user)
    return client, user


@pytest.fixture
def anon_client(db, client):
    return client


# ---------------------------------------------------------------------------
# GET /auth/me
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_me_200(auth_client, monkeypatch):
    client, _ = auth_client
    monkeypatch.setattr(
        "apps.auth.api.get_me_data",
        lambda user: _FAKE_ME,
    )
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "user@example.com"
    assert body["workspaces"][0]["slug"] == "my-ws"


@pytest.mark.django_db
def test_me_anon_401(anon_client):
    resp = anon_client.get("/api/auth/me")
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# POST /auth/logout
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_logout_204(auth_client):
    client, _ = auth_client
    resp = client.post("/api/auth/logout")
    assert resp.status_code == 204


@pytest.mark.django_db
def test_logout_anon_401(anon_client):
    resp = anon_client.post("/api/auth/logout")
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# GET /auth/cli/status
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_cli_status_200(auth_client, monkeypatch):
    client, _ = auth_client
    monkeypatch.setattr(
        "apps.auth.api.get_cli_auth_status",
        lambda user: _FAKE_CLI_STATUS,
    )
    resp = client.get("/api/auth/cli/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["authenticated"] is True


@pytest.mark.django_db
def test_cli_status_anon_401(anon_client):
    resp = anon_client.get("/api/auth/cli/status")
    assert resp.status_code == 401
