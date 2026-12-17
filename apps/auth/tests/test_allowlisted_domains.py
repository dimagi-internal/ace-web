"""An address on an allowlisted domain signs in with its organisation's Google account.

`login_gate.must_sign_in_with_google` and `google_account_vouches_for`, ported from
canopy-web (`password_auth.refusal_for` → USE_GOOGLE; the `hd` check in
`auth_adapter.pre_social_login`): no password account from an invite, no password added
in settings, no password sign-in (an old password is kept, unused), and a Google sign-in
for such an address must come from the domain's own Google Workspace (`hd`). Bearer
tokens — how agents (hal@, ada@ at dimagi-ai.com) call ace-web — are untouched.
"""
import pytest
from allauth.mfa.totp.internal.auth import TOTP
from django.core import mail
from django.test import Client

from apps.auth.mfa_enforcement import session_is_unfinished
from apps.auth.models import PersonalToken, User

from .conftest import (
    SECRET,
    idp_session,
    invite,
    password_user,
    pw_login,
    signed_in,
    totp_code,
)

pytestmark = pytest.mark.django_db

ME = "/api/auth/me"
PW = "invitee-chosen-passphrase-8"


@pytest.fixture
def allowlist(settings, google_cfg):
    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["dimagi.com", "dimagi-ai.com"]


# --- an invite never makes a password account for an allowlisted address ---------------

def test_an_allowlisted_invitee_is_sent_to_google_not_given_a_password_account(
        client, workspace, allowlist):
    inv = invite(workspace, "new.hire@dimagi.com")
    page = client.get(f"/auth/invite/{inv.token}/")
    body = page.content.decode()
    assert page.status_code == 200
    assert "Sign in with Google" in body and "Sign in with Connect" in body
    assert "@dimagi.com accounts sign in with their organisation&#x27;s Google" in body
    assert "Create a password account" not in body
    assert f"/auth/invite/{inv.token}/password/" not in body
    assert "Sign in with email" not in body
    # The password link itself sends them back to the choice, and opens no signup.
    entry = client.get(f"/auth/invite/{inv.token}/password/")
    assert entry.status_code == 302 and entry.url == f"/auth/invite/{inv.token}/"
    assert "ace_signup_invite" not in client.session


def test_allauth_signup_stays_closed_to_an_allowlisted_invite(client, workspace, allowlist):
    inv = invite(workspace, "new.hire@dimagi.com")
    session = client.session
    session["ace_signup_invite"] = inv.token  # as if it had come through the link
    session.save()
    client.post("/auth/signup/", {"password1": PW, "password2": PW})
    assert not User.objects.filter(email="new.hire@dimagi.com").exists()


def test_an_outside_invitee_still_makes_a_password_account(client, workspace, allowlist):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    assert "Create a password account" in client.get(f"/auth/invite/{inv.token}/").content.decode()
    entry = client.get(f"/auth/invite/{inv.token}/password/")
    assert entry.url.startswith("/auth/signup/")
    client.post(entry.url, {"password1": PW, "password2": PW})
    assert User.objects.get(email="anne@sparkmicrogrants.org").check_password(PW)


# --- nor does account settings add one ---------------------------------------------------

def test_settings_refuses_a_password_to_an_allowlisted_account(client, allowlist):
    user = User.objects.create_user(email="pat@dimagi.com")
    TOTP.activate(user, SECRET)  # a factor: without the domain rule, the page would open
    idp_session(client, user)
    for url in ("/auth/password/set/", "/auth/password/"):
        resp = client.get(url)
        assert resp.status_code == 403, url
        assert "@dimagi.com accounts sign in with their organisation" in resp.content.decode()
    client.post("/auth/password/set/", {"password1": PW, "password2": PW})
    user.refresh_from_db()
    assert not user.has_usable_password()
    account = client.get("/auth/account/").content.decode()
    assert "Set a password" not in account and "not used" in account.lower()


def test_settings_still_offers_a_password_to_an_outside_member(client, allowlist):
    user = User.objects.create_user(email="anne@sparkmicrogrants.org")
    TOTP.activate(user, SECRET)
    idp_session(client, user)
    assert client.get("/auth/password/set/").status_code == 200
    assert "Set a password" in client.get("/auth/account/").content.decode()


# --- and an existing password no longer signs in (kept, not deleted) --------------------

def test_an_allowlisted_password_sign_in_is_refused_and_the_password_kept(client, allowlist):
    user = password_user("pat@dimagi.com", totp=True)
    resp = pw_login(client, "pat@dimagi.com")
    assert resp.status_code == 403
    body = resp.content.decode()
    assert "@dimagi.com accounts sign in with their organisation" in body
    assert "/auth/google/initiate/" in body
    assert not signed_in(client)
    user.refresh_from_db()
    assert user.has_usable_password()  # nothing deleted


def test_an_agent_on_an_allowlisted_domain_is_refused_a_password_too(client, allowlist):
    password_user("hal@dimagi-ai.com", totp=True)
    assert pw_login(client, "hal@dimagi-ai.com").status_code == 403
    assert not signed_in(client)


def test_an_outside_member_still_signs_in_with_a_password(client, allowlist, workspace):
    from apps.workspaces.models import WorkspaceMembership

    user = password_user("anne@sparkmicrogrants.org")
    WorkspaceMembership.objects.create(workspace=workspace, user=user, role="viewer")
    pw_login(client, "anne@sparkmicrogrants.org")
    assert signed_in(client)


def test_without_google_configured_the_password_still_works(client, settings):
    """No Google door to send them to: refusing the password would lock them out."""
    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["dimagi.com"]
    settings.GOOGLE_OAUTH_CLIENT_ID = settings.GOOGLE_OAUTH_CLIENT_SECRET = ""
    password_user("pat@dimagi.com")
    pw_login(client, "pat@dimagi.com")
    assert signed_in(client)


def test_a_password_session_from_before_the_rule_is_signed_out(client, settings, google_cfg):
    settings.ACE_ALLOWED_EMAIL_DOMAINS = []
    user = password_user("pat@dimagi.com", totp=True)
    pw_login(client, "pat@dimagi.com")
    client.post("/auth/2fa/authenticate/", {"code": totp_code()})
    assert client.get(ME).status_code == 200          # a complete password session
    settings.ACE_ALLOWED_EMAIL_DOMAINS = ["dimagi.com"]  # the rule ships
    assert session_is_unfinished(client.session, user)   # the socket refuses it too
    assert client.get(ME).status_code == 401
    assert not signed_in(client)


def test_a_google_session_of_an_allowlisted_account_is_untouched(client, allowlist):
    user = User.objects.create_user(email="pat@dimagi.com")
    idp_session(client, user)
    assert client.get(ME).status_code == 200
    assert signed_in(client)


def test_no_reset_mail_for_an_allowlisted_account(client, allowlist):
    password_user("pat@dimagi.com")
    password_user("anne@sparkmicrogrants.org")
    for email in ("pat@dimagi.com", "anne@sparkmicrogrants.org"):
        Client().post("/auth/password/reset/", {"email": email})
    assert [m.to for m in mail.outbox] == [["anne@sparkmicrogrants.org"]]


# --- bearer tokens (agents) are untouched --------------------------------------------------

def test_an_allowlisted_agents_bearer_token_keeps_working(allowlist):
    agent = password_user("hal@dimagi-ai.com")
    raw, _ = PersonalToken.create_for_user(user=agent, label="cli")
    bearer = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    resp = bearer.get(ME)
    assert resp.status_code == 200
    assert resp.json()["email"] == "hal@dimagi-ai.com"


# --- Google: an allowlisted address must come from its domain's Workspace (`hd`) ---------

@pytest.mark.parametrize("hd", [None, "", "gmail.com", "elsewhere.org"],
                         ids=["consumer", "blank", "gmail", "other-workspace"])
def test_google_refuses_an_allowlisted_address_without_its_workspace(
        client, google_signin, allowlist, hd):
    resp = google_signin(client, email="pat@dimagi.com", hd=hd)
    assert resp.url == "/auth/login/"
    assert not signed_in(client)
    assert not User.objects.filter(email="pat@dimagi.com").exists()


@pytest.mark.parametrize("email,hd", [("pat@dimagi.com", "dimagi.com"),
                                      ("hal@dimagi-ai.com", "dimagi-ai.com"),
                                      ("Pat@Dimagi.com", "DIMAGI.COM")])
def test_google_admits_an_allowlisted_address_from_its_workspace(
        client, google_signin, allowlist, email, hd):
    google_signin(client, email=email, hd=hd)
    assert signed_in(client)


def test_google_refuses_a_consumer_account_for_an_existing_allowlisted_user(
        client, google_signin, allowlist):
    """Even one already linked by `sub`: the check is made on every sign-in."""
    User.objects.create_user(email="pat@dimagi.com", google_sub="google-sub-1")
    google_signin(client, email="pat@dimagi.com", sub="google-sub-1")
    assert not signed_in(client)


def test_google_needs_no_workspace_for_an_invited_outsider(
        client, google_signin, allowlist, workspace):
    invite(workspace, "anne@sparkmicrogrants.org")
    google_signin(client, email="anne@sparkmicrogrants.org")  # a consumer account
    assert signed_in(client)


def test_google_link_refuses_a_consumer_account_for_an_allowlisted_user(
        client, google_signin, allowlist):
    user = User.objects.create_user(email="pat@dimagi.com")
    idp_session(client, user, provider="connect")
    google_signin(client, mode="link", email="pat@dimagi.com", sub="g-consumer")
    user.refresh_from_db()
    assert user.google_sub is None
    google_signin(client, mode="link", email="pat@dimagi.com", sub="g-work", hd="dimagi.com")
    user.refresh_from_db()
    assert user.google_sub == "g-work"


def test_google_needs_no_workspace_without_an_allowlist(client, google_signin, settings):
    settings.ACE_ALLOWED_EMAIL_DOMAINS = []
    google_signin(client, email="pat@dimagi.com")
    assert signed_in(client)
