"""The sign-in and account pages: one shell, the input hints a browser and a password
manager need, and every page a person can reach actually renders."""
import re

import pytest

from .conftest import idp_session, password_user, pw_login, with_totp

pytestmark = pytest.mark.django_db


def test_login_form_hints(client):
    body = client.get("/auth/login/").content.decode()
    login = re.search(r"<input[^>]*name=\"login\"[^>]*>", body).group(0)
    assert 'type="email"' in login and 'autocomplete="username"' in login
    assert 'autocapitalize="off"' in login and 'spellcheck="false"' in login
    password = re.search(r"<input[^>]*name=\"password\"[^>]*>", body).group(0)
    assert 'autocomplete="current-password"' in password
    # Every aria-describedby on the page names an element that exists.
    for ids in re.findall(r'aria-describedby="([^"]+)"', body):
        for ref in ids.split():
            assert f'id="{ref}"' in body, ref
    assert "Sign in to ACE" in body and "<h1>ace-web</h1>" not in body
    assert "Dimagi staff:" in body and "need an invite" in body


def test_login_errors_are_announced(client):
    password_user(email="anne@example.org")
    body = pw_login(client, "anne@example.org", "wrong-password").content.decode()
    assert 'role="alert"' in body


def test_second_factor_challenge_uses_the_shell(client):
    password_user(email="anne@example.org", totp=True)
    pw_login(client, "anne@example.org")
    body = client.get("/auth/2fa/authenticate/").content.decode()
    assert "Two-step sign-in" in body and 'autocomplete="one-time-code"' in body
    assert "mfa_webauthn_authenticate" in body  # the security key / passkey option


def test_totp_enrolment_page(client):
    user = password_user(email="ben@example.org")
    idp_session(client, user)
    body = client.get("/auth/2fa/totp/activate/").content.decode()
    code = re.search(r"<input[^>]*name=\"code\"[^>]*>", body).group(0)
    assert 'inputmode="numeric"' in code and 'maxlength="6"' in code
    assert 'autocomplete="one-time-code"' in code
    assert "data-copy-value=" in body and 'class="qr"' in body


@pytest.mark.parametrize("path", [
    "/auth/account/", "/auth/2fa/", "/auth/2fa/webauthn/", "/auth/2fa/webauthn/add/",
    "/auth/2fa/recovery-codes/generate/",
])
def test_signed_in_pages_render(client, path):
    """Includes the security-key list, which needs django.contrib.humanize."""
    user = password_user(email="anne@example.org", totp=True)
    with_totp(client, user)
    resp = client.get(path)
    assert resp.status_code == 200, path
    assert 'class="brand"' in resp.content.decode()
