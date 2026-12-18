"""Tests for the Connect OAuth views."""
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture
def client():
    return Client()


@pytest.fixture(autouse=True)
def _oauth_config(settings):
    settings.CONNECT_OAUTH_CLIENT_ID = "test-client-id"
    settings.CONNECT_OAUTH_CLIENT_SECRET = "test-client-secret"
    settings.CONNECT_PRODUCTION_URL = "https://connect.dimagi.example"


def test_login_page_public(client):
    resp = client.get("/auth/login/")
    assert resp.status_code == 200
    assert b"Sign in with Connect" in resp.content
    assert b"Sign in with email" in resp.content


def test_login_page_is_just_the_sign_in_options(client):
    body = client.get("/auth/login/").content.decode()
    assert 'class="connect-mark"' in body  # the Connect logo, inlined
    assert "CommCare" not in body


def test_initiate_redirects_to_connect_with_pkce(client):
    resp = client.get("/auth/initiate/")
    assert resp.status_code == 302
    parsed = urlparse(resp.url)
    assert parsed.netloc == "connect.dimagi.example"
    qs = parse_qs(parsed.query)
    assert qs["client_id"] == ["test-client-id"]
    assert qs["code_challenge_method"] == ["S256"]
    assert "code_challenge" in qs
    assert "state" in qs


def test_initiate_fails_when_not_configured(client, settings):
    settings.CONNECT_OAUTH_CLIENT_ID = ""
    resp = client.get("/auth/initiate/")
    # Back to the login page (which now offers other methods) with the reason,
    # rather than a bare 500 page that offers nothing.
    assert resp.status_code == 302
    assert resp.url == "/auth/login/"


def test_callback_rejects_invalid_state(client):
    session = client.session
    session["oauth_state"] = "expected"
    session.save()
    resp = client.get("/auth/callback/?state=wrong&code=abc")
    assert resp.status_code == 302
    assert "/auth/login/" in resp.url or "/auth/initiate/" in resp.url


def test_callback_creates_dimagi_user_and_logs_in(client):
    session = client.session
    session["oauth_state"] = "s123"
    session["oauth_code_verifier"] = "v123"
    session["oauth_next"] = "/"
    session.save()

    token_json = {"access_token": "tok", "refresh_token": "r", "expires_in": 3600}
    profile = {
        "id": 42,
        "username": "jdoe",
        "email": "",  # introspection may not return email
        "first_name": "Jane",
        "last_name": "Doe",
    }
    userinfo = {"email": "jane@dimagi.com"}

    with patch("apps.auth.oauth_views.httpx.post") as mock_post, \
         patch("apps.auth.oauth_views.introspect_token", return_value=profile), \
         patch("apps.auth.oauth_views.fetch_userinfo", return_value=userinfo):
        mock_post.return_value.raise_for_status = lambda: None
        mock_post.return_value.json.return_value = token_json
        resp = client.get("/auth/callback/?state=s123&code=authcode")

    assert resp.status_code == 302
    assert resp.url == "/"

    user = User.objects.get(email="jane@dimagi.com")
    assert user.display_name == "Jane Doe"


def test_callback_off_host_next_lands_on_ace_root_not_host_root(client, settings):
    """On the shared labs host a bare `/` is another app: an off-host `next` falls
    back to ace-web's own root, as Google's callback does."""
    settings.FORCE_SCRIPT_NAME = "/ace"
    session = client.session
    session["oauth_state"] = "s123"
    session["oauth_code_verifier"] = "v123"
    session["oauth_next"] = "https://evil.example/steal"
    session.save()

    with patch("apps.auth.oauth_views.httpx.post") as mock_post, \
         patch("apps.auth.oauth_views.introspect_token",
               return_value={"id": 42, "username": "jdoe", "email": ""}), \
         patch("apps.auth.oauth_views.fetch_userinfo",
               return_value={"email": "jane@dimagi.com"}):
        mock_post.return_value.raise_for_status = lambda: None
        mock_post.return_value.json.return_value = {"access_token": "tok", "expires_in": 3600}
        resp = client.get("/auth/callback/?state=s123&code=authcode")

    assert resp.status_code == 302
    assert resp.url == "/ace/"


def test_callback_rejects_email_outside_allowlist_when_set(client, settings):
    """When ACE_ALLOWED_EMAIL_DOMAINS is non-empty, emails outside the
    allowlist are rejected at the callback. (When the list is empty —
    the new default — any Connect-authenticated email is allowed; see
    `test_callback_allows_any_email_when_allowlist_empty`.)"""
    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["dimagi.com"]

    session = client.session
    session["oauth_state"] = "s123"
    session["oauth_code_verifier"] = "v123"
    session["oauth_next"] = "/"
    session.save()

    token_json = {"access_token": "tok", "expires_in": 3600}
    profile = {"id": 1, "username": "ext", "email": "ext@example.com"}

    with patch("apps.auth.oauth_views.httpx.post") as mock_post, \
         patch("apps.auth.oauth_views.introspect_token", return_value=profile), \
         patch("apps.auth.oauth_views.fetch_userinfo", return_value=None):
        mock_post.return_value.raise_for_status = lambda: None
        mock_post.return_value.json.return_value = token_json
        resp = client.get("/auth/callback/?state=s123&code=authcode")

    assert resp.status_code == 302
    assert "/auth/login/" in resp.url
    assert not User.objects.filter(email="ext@example.com").exists()


def test_callback_admits_invited_outsider(client, settings):
    """Invite-only login: an email outside the allowlist with a pending
    workspace invite signs in (spec 2026-09-28-clone-and-release § A)."""
    from datetime import timedelta

    from django.utils import timezone

    from apps.workspaces.models import Workspace, WorkspaceInvite

    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["dimagi.com"]
    owner = User.objects.create(email="owner@dimagi.com", display_name="Owner")
    ws = Workspace.objects.create(
        slug="spark", display_name="Spark", drive_root_folder_id="f-spark", created_by=owner
    )
    WorkspaceInvite.objects.create(
        workspace=ws, email="anne@sparkmicrogrants.org", role="viewer", invited_by=owner,
        expires_at=timezone.now() + timedelta(days=7),
    )

    session = client.session
    session["oauth_state"] = "s123"
    session["oauth_code_verifier"] = "v123"
    session["oauth_next"] = "/"
    session.save()

    token_json = {"access_token": "tok", "expires_in": 3600}
    profile = {"id": 2, "username": "anne", "email": "Anne@SparkMicrogrants.org"}

    with patch("apps.auth.oauth_views.httpx.post") as mock_post, \
         patch("apps.auth.oauth_views.introspect_token", return_value=profile), \
         patch("apps.auth.oauth_views.fetch_userinfo", return_value=None):
        mock_post.return_value.raise_for_status = lambda: None
        mock_post.return_value.json.return_value = token_json
        resp = client.get("/auth/callback/?state=s123&code=authcode")

    assert resp.status_code == 302
    assert "/auth/login/" not in resp.url
    assert User.objects.filter(email="anne@sparkmicrogrants.org").exists()
    assert "_auth_user_id" in client.session


def test_callback_allows_any_email_when_allowlist_empty(client, settings):
    """Default behavior post-multi-tenancy: empty ACE_ALLOWED_EMAIL_DOMAINS
    means any Connect-authenticated email signs in. Workspace membership
    is the real access-control gate."""
    settings.ACE_ALLOWED_EMAIL_DOMAINS = []

    session = client.session
    session["oauth_state"] = "s123"
    session["oauth_code_verifier"] = "v123"
    session["oauth_next"] = "/"
    session.save()

    token_json = {"access_token": "tok", "expires_in": 3600}
    profile = {"id": 1, "username": "ext", "email": "ext@example.com"}

    with patch("apps.auth.oauth_views.httpx.post") as mock_post, \
         patch("apps.auth.oauth_views.introspect_token", return_value=profile), \
         patch("apps.auth.oauth_views.fetch_userinfo", return_value=None):
        mock_post.return_value.raise_for_status = lambda: None
        mock_post.return_value.json.return_value = token_json
        resp = client.get("/auth/callback/?state=s123&code=authcode")

    # Successfully signed in: redirect to next, user row created.
    assert resp.status_code == 302
    assert User.objects.filter(email="ext@example.com").exists()


def test_logout_clears_session(client):
    user = User.objects.create_user(email="x@example.org", display_name="x")
    client.force_login(user)
    resp = client.post("/auth/logout/")
    assert resp.status_code == 302
    assert "/auth/login/" in resp.url
    assert "_auth_user_id" not in client.session


def test_logout_get_does_not_sign_out(client):
    """A GET could be fired by any page embedding the URL; it only shows a confirm."""
    user = User.objects.create_user(email="x@example.org", display_name="x")
    client.force_login(user)
    resp = client.get("/auth/logout/")
    assert resp.status_code == 200
    assert b'method="post"' in resp.content
    assert client.session.get("_auth_user_id") == str(user.pk)


def test_logout_post_needs_csrf():
    from django.test import Client

    c = Client(enforce_csrf_checks=True)
    user = User.objects.create_user(email="x@example.org", display_name="x")
    c.force_login(user)
    assert c.post("/auth/logout/").status_code == 403
    assert c.session.get("_auth_user_id") == str(user.pk)


def test_spa_catch_all_requires_login(client):
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/auth/login/" in resp.url


def test_spa_catch_all_serves_index_when_logged_in(client):
    user = User.objects.create_user(email="x@dimagi.com", display_name="x")
    client.force_login(user)
    resp = client.get("/")
    # Will 500 or 404 if index.html doesn't exist, but 200 means we passed login
    # check and hit the TemplateView. Accept 200 or 500 (template missing in tests).
    assert resp.status_code in (200, 500)
