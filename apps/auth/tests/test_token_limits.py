"""A token can't mint a token — nor can a session traded for one.

A bearer `PersonalToken`, and the cookie `POST /api/auth/pat-to-session` trades it for,
carry a token's authority, not a browser sign-in's (`mfa_enforcement.acts_by_token`):
they use the app, but `POST /api/tokens`, `/auth/cli/authorize/` and the admin refuse
them. Otherwise one leaked token could make itself permanent.
"""
from urllib.parse import urlencode

import pytest
from django.test import Client

from apps.auth.mfa_enforcement import PAT_SESSION_KEY
from apps.auth.models import PersonalToken

pytestmark = pytest.mark.django_db

AUTHORIZE = "/auth/cli/authorize/?" + urlencode(
    {"cb": "http://127.0.0.1:54321/cb", "state": "abc123", "label": "x"})


@pytest.fixture
def user(django_user_model):
    u = django_user_model.objects.create_user(email="staffer@example.com", display_name="s")
    u.is_staff = True
    u.save(update_fields=["is_staff"])
    return u


@pytest.fixture
def raw(user):
    raw, _ = PersonalToken.create_for_user(user=user, label="leaked")
    return raw


def _tokens(user) -> int:
    return PersonalToken.objects.filter(user=user, revoked_at__isnull=True).count()


def _assert_refused_mint(resp):
    assert resp.status_code == 403
    assert resp["Content-Type"].startswith("application/problem+json")
    assert resp.json()["title"] == "A token cannot mint a token"


# --- a bearer request --------------------------------------------------------

def test_bearer_cannot_create_a_token(user, raw):
    resp = Client().post("/api/tokens", {"name": "more"}, content_type="application/json",
                         HTTP_AUTHORIZATION=f"Bearer {raw}")
    _assert_refused_mint(resp)
    assert _tokens(user) == 1


def test_bearer_beside_a_session_cookie_still_cannot_create_a_token(user, raw):
    """The bearer middleware skips a request whose cookie already signed it in; the API
    auth still takes the Bearer first, and must stamp it as one."""
    c = Client()
    c.force_login(user)
    resp = c.post("/api/tokens", {"name": "more"}, content_type="application/json",
                  HTTP_AUTHORIZATION=f"Bearer {raw}")
    _assert_refused_mint(resp)
    assert _tokens(user) == 1


def test_bearer_may_list_and_revoke(user, raw):
    c = Client()
    listed = c.get("/api/tokens", HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert listed.status_code == 200 and len(listed.json()) == 1
    token_id = listed.json()[0]["id"]
    assert c.delete(f"/api/tokens/{token_id}",
                    HTTP_AUTHORIZATION=f"Bearer {raw}").status_code == 204
    assert _tokens(user) == 0


def test_browser_session_creates_a_token(user):
    c = Client()
    c.force_login(user)
    resp = c.post("/api/tokens", {"name": "more"}, content_type="application/json")
    assert resp.status_code == 201
    assert _tokens(user) == 1


# --- a session traded for a token at pat-to-session -------------------------

@pytest.fixture
def pat_session(raw):
    c = Client()
    resp = c.post("/api/auth/pat-to-session", HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert resp.status_code == 204
    assert c.session.get(PAT_SESSION_KEY) is True
    return c


def test_pat_session_still_uses_the_app(pat_session, user):
    """Its purpose: a cookie for contexts that can't send the header."""
    resp = pat_session.get("/api/auth/me")
    assert resp.status_code == 200 and resp.json()["email"] == user.email


def test_pat_session_cannot_create_a_token(pat_session, user):
    resp = pat_session.post("/api/tokens", {"name": "more"},
                            content_type="application/json")
    _assert_refused_mint(resp)
    assert _tokens(user) == 1


def test_pat_session_cannot_authorize_a_cli(pat_session, user):
    assert pat_session.get(AUTHORIZE).status_code == 403
    assert pat_session.post(AUTHORIZE).status_code == 403
    assert _tokens(user) == 1


def test_pat_session_cannot_open_the_admin(pat_session):
    assert pat_session.get("/admin/").status_code != 200
    assert pat_session.get("/admin/login/").status_code == 403


def test_pat_session_drops_an_earlier_sign_in(user, raw):
    """A cookie that was a complete browser session is not kept as one."""
    c = Client()
    c.force_login(user)
    assert c.get("/admin/").status_code == 200
    c.post("/api/auth/pat-to-session", HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert c.get("/admin/").status_code != 200
    assert c.get(AUTHORIZE).status_code == 403


def test_a_real_sign_in_afterwards_is_a_full_session_again(pat_session, user):
    pat_session.force_login(user)  # any door ends in django's login()
    assert PAT_SESSION_KEY not in pat_session.session
    assert pat_session.get(AUTHORIZE).status_code == 200
    assert pat_session.get("/admin/").status_code == 200
