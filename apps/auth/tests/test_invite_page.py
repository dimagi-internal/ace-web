"""The invite page: Connect, Google, or a new password account (allauth signup by invite)."""
import re
from datetime import timedelta

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.auth.models import User
from apps.workspaces.models import WorkspaceMembership

from .conftest import invite, signed_in

pytestmark = pytest.mark.django_db

PW = "invitee-chosen-passphrase-8"


def test_anonymous_invite_link_lands_on_the_choice_page(client, workspace):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    resp = client.get(f"/invite/{inv.token}")
    assert resp.status_code == 302 and resp.url == f"/auth/invite/{inv.token}/"


def test_signed_in_invitee_gets_the_spa_accept_page(client, workspace):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    client.force_login(User.objects.create_user(email="anne@sparkmicrogrants.org"))
    resp = client.get(f"/invite/{inv.token}")
    assert resp.status_code == 200
    assert client.get(f"/auth/invite/{inv.token}/").url == f"/invite/{inv.token}"


def signup(client, token, p1=PW, p2=PW):
    """Through the invite's password link to allauth's signup form, and submit it."""
    entry = client.get(f"/auth/invite/{token}/password/")
    if entry.status_code != 302 or not entry.url.startswith("/auth/signup/"):
        return entry
    return client.post(entry.url, {"password1": p1, "password2": p2})


def confirm_code(client):
    code = re.search(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b", mail.outbox[-1].body).group(1)
    return client.post("/auth/confirm-email/", {"code": code})


def test_page_offers_password_google_and_connect(client, workspace, google_cfg):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    body = client.get(f"/auth/invite/{inv.token}/").content.decode()
    assert "Create a password account" in body
    assert f"/auth/invite/{inv.token}/password/" in body
    assert "Sign in with Google" in body and "Sign in with Connect" in body
    assert "CommCare" not in body
    assert "anne@sparkmicrogrants.org" in body


def test_google_option_hidden_until_configured(client, workspace):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    body = client.get(f"/auth/invite/{inv.token}/").content.decode()
    assert "auth/google/initiate" not in body


def test_a_password_account_is_made_then_proved_then_held_to_a_second_factor(
        client, workspace, restricted):
    inv = invite(workspace, "Anne@SparkMicrogrants.org", role="editor")
    resp = signup(client, inv.token)
    assert resp.status_code == 302
    user = User.objects.get(email="anne@sparkmicrogrants.org")
    assert user.check_password(PW)
    assert not signed_in(client)                  # the mailbox is not proved yet
    done = confirm_code(client)
    assert signed_in(client) and client.session["_auth_user_id"] == str(user.pk)
    assert done.url == f"/invite/{inv.token}"     # the SPA's accept page
    assert client.get(f"/invite/{inv.token}").url == "/auth/2fa/"   # ...after a factor
    # The membership comes from accepting the invite (in the SPA), not from signing up.
    assert not WorkspaceMembership.objects.filter(workspace=workspace, user=user).exists()


def test_the_invite_link_makes_one_account(client, workspace):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    signup(client, inv.token)
    again = Client()
    entry = again.get(f"/auth/invite/{inv.token}/password/")
    assert entry.url == f"/auth/invite/{inv.token}/"   # the address has an account now
    again.post("/auth/signup/", {"password1": "x" * 15, "password2": "x" * 15})
    assert User.objects.get(email="anne@sparkmicrogrants.org").check_password(PW)


@pytest.mark.parametrize("make", [
    lambda ws: invite(ws, "a@x.org", expires_at=timezone.now() - timedelta(days=1)),
    lambda ws: invite(ws, "a@x.org", revoked_at=timezone.now()),
    lambda ws: invite(ws, "a@x.org", accepted_at=timezone.now()),
], ids=["expired", "revoked", "accepted"])
def test_dead_invites_are_gone(client, workspace, make):
    inv = make(workspace)
    assert client.get(f"/auth/invite/{inv.token}/").status_code == 410
    assert client.get(f"/auth/invite/{inv.token}/password/").status_code == 410
    client.post("/auth/signup/", {"email": "a@x.org", "password1": PW, "password2": PW})
    assert not User.objects.filter(email="a@x.org").exists()


def test_unknown_token_is_gone(client):
    assert client.get("/auth/invite/nope/").status_code == 410
    assert client.get("/auth/invite/nope/password/").status_code == 410


@pytest.mark.parametrize("p1,p2", [
    ("short", "short"),
    ("1234567890123", "1234567890123"),
    ("anne@sparkmicrogrants.org", "anne@sparkmicrogrants.org"),
    (PW, PW + "x"),
], ids=["short", "numeric", "similar-to-email", "mismatch"])
def test_bad_passwords_create_nothing(client, workspace, p1, p2):
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    r = signup(client, inv.token, p1, p2)
    assert r.status_code == 200 and r.context["form"].errors
    assert not User.objects.filter(email="anne@sparkmicrogrants.org").exists()
    inv.refresh_from_db()
    assert inv.accepted_at is None


def test_an_invite_link_cannot_reset_an_existing_accounts_password(client, workspace):
    """Whoever holds the link must not be able to take over a user that already exists."""
    victim = User.objects.create_user(email="anne@sparkmicrogrants.org")
    victim.set_password("victims-own-passphrase-1")
    victim.save()
    inv = invite(workspace, "anne@sparkmicrogrants.org")
    page = client.get(f"/auth/invite/{inv.token}/")
    assert page.context["existing_account"]
    assert "Create a password account" not in page.content.decode()
    signup(client, inv.token)
    # ...nor by posting allauth's signup directly with the invite in the session.
    session = client.session
    session["ace_signup_invite"] = inv.token
    session.save()
    client.post("/auth/signup/", {"password1": PW, "password2": PW})
    victim.refresh_from_db()
    assert victim.check_password("victims-own-passphrase-1")
    assert not signed_in(client)
    assert User.objects.filter(email__iexact="anne@sparkmicrogrants.org").count() == 1
