"""Email + password (allauth): the same admission gate as Google and Connect, and never
without a second factor.

apps/auth/allauth_adapter.py (the gate, mail, rate limits), apps/auth/mfa_enforcement.py
(the second factor), apps/auth/password_views.py (invite-only accounts), mfa_adapter.py
(a password keeps a factor behind it). Ported from canopy-web's tests/test_password_login.py;
each test names one rule.
"""
import re
import time
from unittest.mock import patch

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal.auth import TOTP
from django.contrib.auth.hashers import check_password, make_password
from django.core import mail
from django.test import Client

from apps.auth.mfa_enforcement import session_is_unfinished, session_needs_second_factor
from apps.auth.models import MfaEvent, PersonalToken, User
from apps.workspaces.models import WorkspaceMembership

from .conftest import (
    PASSWORD,
    SECRET,
    idp_session,
    invite,
    password_user,
    pw_login,
    signed_in,
    totp_code,
    with_totp,
    wrong_code,
)

pytestmark = pytest.mark.django_db

ME = "/api/auth/me"


def connect_signin(client, settings, email):
    """The real Connect (CommCare) callback, with only Connect's network faked."""
    settings.CONNECT_OAUTH_CLIENT_ID = "cid"
    settings.CONNECT_OAUTH_CLIENT_SECRET = "csecret"
    session = client.session
    session.update({"oauth_state": "s", "oauth_code_verifier": "v", "oauth_next": "/"})
    session.save()
    with patch("apps.auth.oauth_views.httpx.post") as post, \
         patch("apps.auth.oauth_views.introspect_token",
               return_value={"id": 1, "username": "u", "email": email}), \
         patch("apps.auth.oauth_views.fetch_userinfo", return_value=None):
        post.return_value.raise_for_status = lambda: None
        post.return_value.json.return_value = {"access_token": "t", "expires_in": 60}
        return client.get("/auth/callback/?state=s&code=c")


# --- hashers + validators: existing passwords keep working --------------------------

def test_argon2_is_first_hasher_and_pbkdf2_still_verifies(settings):
    from config.settings import base

    assert base.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.Argon2PasswordHasher"
    assert "django.contrib.auth.hashers.PBKDF2PasswordHasher" in base.PASSWORD_HASHERS
    settings.PASSWORD_HASHERS = base.PASSWORD_HASHERS
    assert make_password("x" * 12).startswith("argon2$")
    legacy = make_password("legacy-password-1", hasher="pbkdf2_sha256")
    assert check_password("legacy-password-1", legacy)


def test_old_pbkdf2_hash_signs_in_and_is_upgraded_to_argon2(client, settings):
    from config.settings import base

    settings.PASSWORD_HASHERS = base.PASSWORD_HASHERS
    user = password_user(password=None)
    user.password = make_password(PASSWORD, hasher="pbkdf2_sha256")
    user.save()
    pw_login(client)
    assert signed_in(client)
    user.refresh_from_db()
    assert user.password.startswith("argon2$")


def test_stock_password_validators_are_configured():
    from config.settings import base

    names = {v["NAME"].rsplit(".", 1)[1] for v in base.AUTH_PASSWORD_VALIDATORS}
    assert names == {
        "UserAttributeSimilarityValidator", "MinimumLengthValidator",
        "CommonPasswordValidator", "NumericPasswordValidator",
    }


# --- the sign-in page ---------------------------------------------------------------

def test_login_page_offers_all_three_ways_and_no_signup(client, google_cfg):
    body = client.get("/auth/login/").content.decode()
    assert "Sign in with email" in body and 'name="login"' in body and 'name="password"' in body
    assert "Sign in with Google" in body
    assert "Sign in with Connect" in body
    assert "Forgot your password?" in body
    assert "/auth/signup/" not in body


def test_password_sign_in_lands_home_then_on_enrolment(client):
    user = password_user()
    resp = pw_login(client)
    assert resp.status_code == 302 and resp.url == "/"
    assert client.session["_auth_user_id"] == str(user.pk)
    assert client.get("/").url == "/auth/2fa/"


def test_email_is_case_insensitive(client):
    password_user(email="pat@dimagi.com")
    pw_login(client, email="Pat@Dimagi.COM")
    assert signed_in(client)


def test_session_key_rotates_on_login(client):
    password_user()
    client.get("/auth/login/")
    before = client.session.session_key
    pw_login(client)
    assert client.session.session_key != before


def test_wrong_password_and_unknown_email_look_identical(client):
    password_user()
    wrong = pw_login(client, password="nope-nope-nope-1")
    unknown = pw_login(client, email="ghost@dimagi.com")
    assert wrong.status_code == unknown.status_code == 200
    assert not signed_in(client)
    err = lambda r: re.sub(r"\s+", " ", " ".join(r.context["form"].non_field_errors()))  # noqa: E731
    assert err(wrong) == err(unknown) != ""


def test_connect_only_account_has_no_password_to_guess(client):
    password_user(password=None)  # unusable password
    pw_login(client, password="anything-at-all-1")
    assert not signed_in(client)


def test_next_honoured_open_redirect_not(client):
    password_user()
    assert pw_login(client, next="/w/spark/opps").url == "/w/spark/opps"
    client.logout()
    assert pw_login(client, next="https://evil.example/").url == "/"


@pytest.fixture
def ace_prefix(settings):
    """Served under /ace, as on labs. The ASGI handler sets the script prefix from
    FORCE_SCRIPT_NAME on every request; the test client's handler does not, so set it."""
    from django.urls import set_script_prefix

    settings.FORCE_SCRIPT_NAME = "/ace"
    set_script_prefix("/ace/")
    yield
    set_script_prefix("/")


def test_default_destination_carries_the_script_prefix(client, ace_prefix):
    password_user()
    assert pw_login(client).url == "/ace/"
    # ...and the enrolment it is sent to does too.
    assert client.get("/").url == "/ace/auth/2fa/"


def test_login_required_pages_send_anonymous_visitors_to_the_prefixed_sign_in(client, ace_prefix):
    resp = client.get("/w/spark/opps")
    assert resp.status_code == 302 and resp.url.startswith("/ace/auth/login/?next=")


def test_already_signed_in_visitor_skips_the_form(client):
    idp_session(client, password_user())
    assert client.get("/auth/login/?next=/w/x").status_code == 302


# --- one gate (identity.admit), every password sign-in ------------------------------

def test_uninvited_outsider_with_a_password_is_refused(client, restricted):
    password_user(email="stranger@elsewhere.org")
    resp = pw_login(client, email="stranger@elsewhere.org")
    assert resp.status_code == 403
    assert "Access is restricted to @dimagi.com accounts" in resp.content.decode()
    assert not signed_in(client)


def test_invited_and_member_outsiders_are_admitted(client, restricted, workspace):
    password_user(email="anne@sparkmicrogrants.org")
    invite(workspace, "anne@sparkmicrogrants.org")
    pw_login(client, email="anne@sparkmicrogrants.org")
    assert signed_in(client)
    client.logout()
    bob = password_user(email="bob@partner.org")
    WorkspaceMembership.objects.create(workspace=workspace, user=bob, role="viewer")
    pw_login(client, email="bob@partner.org")
    assert signed_in(client)


def test_removing_someones_standing_closes_their_next_password_sign_in(restricted, workspace):
    carol = password_user(email="carol@partner.org")
    WorkspaceMembership.objects.create(workspace=workspace, user=carol, role="viewer")
    c = Client()
    pw_login(c, email=carol.email)
    assert signed_in(c)
    WorkspaceMembership.objects.filter(user=carol).delete()
    c2 = Client()
    pw_login(c2, email=carol.email)
    assert not signed_in(c2)


def test_an_inactive_account_is_refused_at_every_door(client, settings, google_signin):
    password_user(active=False)
    pw_login(client)
    assert not signed_in(client)
    google_signin(client, email="pat@dimagi.com")
    assert not signed_in(client)
    connect_signin(client, settings, "pat@dimagi.com")
    assert not signed_in(client)


# --- the second factor ----------------------------------------------------------------

def test_a_password_session_without_a_second_factor_reaches_only_enrolment(client, settings):
    from apps.common.channels_auth import _resolve_user_sync

    settings.ACE_ALLOWED_EMAIL_DOMAINS = []
    user = password_user()
    user.is_staff = user.is_superuser = True
    user.save()
    pw_login(client)
    assert signed_in(client)
    assert session_needs_second_factor(client.session, user)

    page = client.get("/w/spark/opps")
    assert page.status_code == 302 and page.url == "/auth/2fa/"
    api = client.get(ME)
    assert api.status_code == 403 and api.json()["error"] == "mfa_required"
    # The WebSocket handshake resolves no one from it.
    assert not _resolve_user_sync(client.session.session_key).is_authenticated
    # Nor the admin, nor the page that mints a CLI token.
    assert client.get("/admin/").url == "/auth/2fa/"
    assert client.get("/auth/cli/authorize/?cb=http://127.0.0.1:5000/cb&state=s").url == \
        "/auth/2fa/"
    assert client.get("/auth/account/").url == "/auth/2fa/"
    # What it may reach: the two-step pages (app, security key / passkey) and sign-out.
    assert client.get("/auth/2fa/").status_code == 200
    assert client.get("/auth/2fa/totp/activate/").status_code == 200
    assert client.get("/auth/2fa/webauthn/add/").status_code == 200
    assert client.get("/auth/logout/").status_code == 200
    client.post("/auth/logout/")
    assert not signed_in(client)


# A real commit: allauth announces the new factor on commit, inside the request.
@pytest.mark.django_db(transaction=True)
def test_enrolling_a_factor_completes_the_session_and_returns_where_it_was_going(client):
    from apps.common.channels_auth import _resolve_user_sync

    user = password_user()
    pw_login(client)
    client.get("/w/spark/opps")  # where they were going
    assert client.get("/auth/2fa/totp/activate/").status_code == 200
    secret = client.session["mfa.totp.secret"]
    client.post("/auth/2fa/totp/activate/", {"code": totp_code(secret)})
    assert Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists()
    assert client.get(ME).status_code == 200
    assert _resolve_user_sync(client.session.session_key) == user
    assert 'href="/w/spark/opps"' in client.get("/auth/2fa/").content.decode()
    # ...and the change is on the audit trail.
    assert MfaEvent.objects.filter(user=user, action=MfaEvent.ADDED,
                                   authenticator_type="totp").exists()


def test_with_an_authenticator_the_sign_in_needs_its_code(client):
    password_user(totp=True)
    resp = pw_login(client)
    assert resp.status_code == 302 and resp.url == "/auth/2fa/authenticate/"
    assert not signed_in(client)
    client.post("/auth/2fa/authenticate/", {"code": wrong_code()})
    assert not signed_in(client)
    client.post("/auth/2fa/authenticate/", {"code": totp_code()})
    assert signed_in(client)
    assert client.get(ME).status_code == 200


def test_a_recovery_code_signs_in_once():
    user = password_user(totp=True)
    code = RecoveryCodes.activate(user).get_unused_codes()[0]
    c = Client()
    pw_login(c)
    c.post("/auth/2fa/authenticate/", {"code": code})
    assert signed_in(c) and c.get(ME).status_code == 200
    again = Client()
    pw_login(again)
    again.post("/auth/2fa/authenticate/", {"code": code})
    assert not signed_in(again)


def test_a_bearer_token_is_untouched_by_the_second_factor_rule():
    user = password_user()  # a password, no factor
    raw, _ = PersonalToken.create_for_user(user=user, label="cli")
    bearer = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert bearer.get(ME).status_code == 200
    # A page route the bearer middleware serves, too.
    assert bearer.get("/w/spark/opps").status_code == 200


def test_a_bearer_token_cannot_mint_another_token_or_open_the_admin():
    user = password_user()
    user.is_staff = user.is_superuser = True
    user.save()
    raw, _ = PersonalToken.create_for_user(user=user, label="cli")
    bearer = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert bearer.get("/auth/cli/authorize/?cb=http://127.0.0.1:5000/cb&state=s"
                      ).status_code == 403
    assert bearer.post("/auth/cli/authorize/?cb=http://127.0.0.1:5000/cb&state=s"
                       ).status_code == 403
    assert PersonalToken.objects.filter(user=user).count() == 1
    assert bearer.get("/admin/").status_code == 302  # to /admin/login/ ...
    assert bearer.get("/admin/login/?next=/admin/").status_code == 403  # ... which refuses


def test_google_and_connect_sessions_are_not_asked_for_a_second_factor(
        settings, google_signin):
    user = password_user()  # even an account that has a password
    user.google_sub = "google-sub-1"
    user.save()
    g = Client()
    google_signin(g, email="pat@dimagi.com")
    assert signed_in(g) and not session_needs_second_factor(g.session, user)
    assert g.get(ME).status_code == 200
    c = Client()
    connect_signin(c, settings, "pat@dimagi.com")
    assert signed_in(c) and not session_needs_second_factor(c.session, user)
    assert c.get(ME).status_code == 200
    # ...and the recorded method is allauth's own name for an identity provider.
    assert c.session["account_authentication_methods"][-1]["method"] == "socialaccount"


def test_a_google_user_who_also_has_a_password_needs_the_factor_on_password_sign_in(
        client, google_signin):
    user = password_user()
    google_signin(Client(), email="pat@dimagi.com")  # links Google to the account
    user.refresh_from_db()
    assert user.google_sub and user.has_usable_password()
    pw_login(client)
    assert signed_in(client) and session_needs_second_factor(client.session, user)
    assert client.get(ME).status_code == 403


def test_re_authenticating_with_a_password_keeps_an_idp_session_the_idps(client):
    user = password_user()
    idp_session(client, user)
    session = client.session
    session["account_authentication_methods"] = [
        *session["account_authentication_methods"],
        {"method": "password", "at": time.time(), "reauthenticated": True}]
    session.save()
    assert not session_needs_second_factor(client.session, user)


def test_a_password_session_from_before_second_factors_is_signed_out_once(client):
    user = password_user()
    client.force_login(user)
    session = client.session
    session["ace_login_method"] = "password"  # how the pre-allauth login marked it
    session.save()
    assert session_is_unfinished(client.session, user)
    assert client.get(ME).status_code == 401
    assert not signed_in(client)
    # A Connect / Google session from before is left alone.
    other = Client()
    other.force_login(user)
    session = other.session
    session["ace_login_method"] = "connect"
    session.save()
    assert other.get(ME).status_code == 200


# --- reset ----------------------------------------------------------------------------

def _reset_form_url(client, body):
    link = re.search(r"https?://[^/\s]+(/auth/password/reset/key/\S+/)", body).group(1)
    return client.get(link)["Location"]


def test_a_reset_never_signs_in_and_the_next_sign_in_still_needs_the_factor(client):
    user = password_user(totp=True)
    client.post("/auth/password/reset/", {"email": user.email})
    assert len(mail.outbox) == 1
    form_url = _reset_form_url(client, mail.outbox[0].body)
    new = "a-new-long-password-77"
    client.post(form_url, {"password1": new, "password2": new})
    user.refresh_from_db()
    assert user.check_password(new)
    assert not signed_in(client)
    resp = pw_login(client, password=new)
    assert resp["Location"] == "/auth/2fa/authenticate/" and not signed_in(client)


def test_a_reset_of_an_account_with_no_factor_still_lands_on_enrolment(client):
    user = password_user()
    client.post("/auth/password/reset/", {"email": user.email})
    form_url = _reset_form_url(client, mail.outbox[0].body)
    new = "a-new-long-password-78"
    client.post(form_url, {"password1": new, "password2": new})
    assert not signed_in(client)
    pw_login(client, password=new)
    assert client.get(ME).status_code == 403


def test_a_reset_answers_the_same_whether_or_not_the_account_exists(client, restricted):
    password_user()                                                     # real, admitted
    password_user(email="connect.only@dimagi.com", password=None)       # no password
    results = []
    for email in ("pat@dimagi.com", "ghost@dimagi.com", "connect.only@dimagi.com"):
        r = Client().post("/auth/password/reset/", {"email": email})
        results.append((r.status_code, r.headers.get("Location")))
    assert len(set(results)) == 1
    assert [m.to for m in mail.outbox] == [["pat@dimagi.com"]]


def test_reset_rejects_weak_passwords(client):
    password_user()
    client.post("/auth/password/reset/", {"email": "pat@dimagi.com"})
    form_url = _reset_form_url(client, mail.outbox[0].body)
    r = client.post(form_url, {"password1": "12345678", "password2": "12345678"})
    assert r.status_code == 200 and r.context["form"].errors


# --- brute force: allauth's limits, keyed on the real client ----------------------------

def test_repeated_failures_lock_the_address_even_for_the_right_password(client):
    password_user()
    for i in range(5):
        # A fresh client address each time: only the per-address limit can be tripping.
        pw_login(client, password="wrong-wrong-1", HTTP_X_FORWARDED_FOR=f"10.0.0.{i}")
    pw_login(client, HTTP_X_FORWARDED_FOR="10.0.9.9")
    assert not signed_in(client)


def test_the_per_ip_limit_reads_the_client_behind_the_alb():
    password_user()
    for i in range(10):
        Client().post("/auth/login/", {"login": f"user{i}@dimagi.com", "password": "x"},
                      HTTP_X_FORWARDED_FOR="203.0.113.7, 10.0.0.1")
    blocked = Client()
    pw_login(blocked, HTTP_X_FORWARDED_FOR="203.0.113.7, 10.0.0.1")
    assert not signed_in(blocked)
    elsewhere = Client()  # same ALB hop, a different client: not one global limit
    pw_login(elsewhere, HTTP_X_FORWARDED_FOR="198.51.100.2, 10.0.0.1")
    assert signed_in(elsewhere)


# --- accounts come from invites -------------------------------------------------------

def test_an_invite_makes_a_password_account_for_its_address_only(client, workspace):
    inv = invite(workspace, "new@partner.org")
    page = client.get(f"/auth/invite/{inv.token}/")
    assert "Create a password account" in page.content.decode()
    entry = client.get(f"/auth/invite/{inv.token}/password/")
    assert entry.status_code == 302 and entry.url.startswith("/auth/signup/")
    assert client.get(entry.url).status_code == 200
    client.post(entry.url, {"email": "someone-else@partner.org",  # ignored: the field is fixed
                            "password1": PASSWORD, "password2": PASSWORD})
    user = User.objects.get(email="new@partner.org")
    assert not User.objects.filter(email="someone-else@partner.org").exists()
    assert not signed_in(client)  # not until the mailbox is proved, in this browser
    assert mail.outbox[-1].to == ["new@partner.org"]
    assert mail.outbox[-1].subject.startswith("[ACE]")
    code = re.search(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b", mail.outbox[-1].body).group(1)
    done = client.post("/auth/confirm-email/", {"code": code})
    assert signed_in(client)
    assert done.url == f"/invite/{inv.token}"  # back to accept the invite
    assert EmailAddress.objects.filter(user=user, email="new@partner.org", verified=True).exists()
    # Signed up with a password: held to a second factor like any password sign-in.
    assert client.get(ME).status_code == 403
    # The invite is accepted by the person, in the SPA, once complete — not by signup.
    inv.refresh_from_db()
    assert inv.accepted_at is None


def test_an_invite_never_sets_a_password_on_an_existing_account(client, workspace):
    connect_only = password_user(email="bob@partner.org", password=None)
    inv = invite(workspace, "bob@partner.org")
    page = client.get(f"/auth/invite/{inv.token}/")
    assert "You already have an account" in page.content.decode()
    assert "Create a password account" not in page.content.decode()
    entry = client.get(f"/auth/invite/{inv.token}/password/")
    assert entry.url == f"/auth/invite/{inv.token}/"
    # Even a browser that reached the form while the address was free cannot use it now.
    session = client.session
    session["ace_signup_invite"] = inv.token
    session.save()
    client.post("/auth/signup/", {"password1": PASSWORD, "password2": PASSWORD})
    connect_only.refresh_from_db()
    assert not connect_only.has_usable_password()
    assert User.objects.filter(email__iexact="bob@partner.org").count() == 1


def test_signup_is_closed_without_a_live_invite(client, workspace):
    from django.utils import timezone

    inv = invite(workspace, "new@partner.org")
    inv.revoked_at = timezone.now()
    inv.save()
    assert client.get(f"/auth/invite/{inv.token}/password/").status_code == 410
    client.post("/auth/signup/", {"email": "new@partner.org", "password1": PASSWORD,
                                  "password2": PASSWORD})
    assert not User.objects.filter(email="new@partner.org").exists()


def test_adding_a_password_needs_a_second_factor_first(client):
    user = password_user(password=None)  # Connect / Google only
    idp_session(client, user, provider="connect")
    resp = client.get("/auth/password/set/")
    assert resp.status_code == 302 and resp.url == "/auth/2fa/"
    assert client.get("/auth/password/").url == "/auth/password/set/"  # the old address
    TOTP.activate(user, SECRET)
    assert client.get("/auth/password/set/").status_code == 200  # fresh sign-in: no re-auth


def test_a_stale_idp_session_re_authenticates_through_its_provider(client, settings, google_cfg):
    settings.CONNECT_OAUTH_CLIENT_ID = settings.CONNECT_OAUTH_CLIENT_SECRET = ""
    user = password_user(password=None)
    user.google_sub = "g-1"
    user.save()
    idp_session(client, user)
    session = client.session
    session["account_authentication_methods"] = [
        {"method": "socialaccount", "at": time.time() - 3600, "provider": "google"}]
    session.save()
    resp = client.get("/auth/2fa/totp/activate/")
    assert resp.status_code == 302
    assert resp.url.startswith("/auth/google/initiate/?next=")


def test_a_google_sign_in_drops_a_password_whose_mailbox_was_never_proved(google_signin):
    squatted = password_user(email="person@example.com", verified=False)
    g = Client()
    google_signin(g, email="person@example.com")
    squatted.refresh_from_db()
    assert signed_in(g)
    assert not squatted.has_usable_password()
    assert EmailAddress.objects.get(user=squatted).verified


# --- a password always keeps a factor behind it -----------------------------------------

def test_a_password_account_cannot_deactivate_its_only_authenticator():
    from apps.auth.mfa_adapter import AceMFAAdapter

    user = password_user(totp=True)
    totp = Authenticator.objects.get(user=user, type=Authenticator.Type.TOTP)
    assert AceMFAAdapter().can_delete_authenticator(totp) is False
    other = Authenticator.objects.create(user=user, type=Authenticator.Type.WEBAUTHN, data={})
    assert AceMFAAdapter().can_delete_authenticator(totp) is True
    other.delete()
    user.set_unusable_password()
    user.save()
    totp = Authenticator.objects.get(pk=totp.pk)  # its cached `user` predates the change
    assert AceMFAAdapter().can_delete_authenticator(totp) is True


def test_the_deactivate_page_refuses_the_last_factor_of_a_password_account(client):
    user = password_user(totp=True)
    with_totp(client, user)
    client.post("/auth/2fa/totp/deactivate/", {})
    assert Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists()


def test_the_webauthn_remove_page_refuses_the_last_factor_of_a_password_account(client):
    user = password_user(totp=True)
    with_totp(client, user)
    Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).delete()
    key = Authenticator.objects.create(user=user, type=Authenticator.Type.WEBAUTHN, data={})
    response = client.post(f"/auth/2fa/webauthn/keys/{key.pk}/remove/")
    assert response.status_code == 302
    assert Authenticator.objects.filter(pk=key.pk).exists()


def test_the_webauthn_rp_id_is_pinned_when_configured(rf, settings):
    from allauth.core import context

    from apps.auth.mfa_adapter import AceMFAAdapter

    request = rf.get("/", HTTP_HOST="testserver")
    with context.request_context(request):
        assert AceMFAAdapter().get_public_key_credential_rp_entity()["id"] == "testserver"
        settings.ACE_WEBAUTHN_RP_ID = "labs.connect.dimagi.com"
        assert AceMFAAdapter().get_public_key_credential_rp_entity()["id"] == \
            "labs.connect.dimagi.com"


# --- admin ---------------------------------------------------------------------------

def test_admin_login_goes_through_the_one_sign_in_page(client):
    resp = client.get("/admin/login/")
    assert resp.status_code == 302 and resp.url.startswith("/auth/login/?next=")


def test_admin_login_does_not_loop_for_signed_in_non_staff(client):
    idp_session(client, password_user())
    assert client.get("/admin/login/").status_code == 403


def test_admin_opens_to_a_complete_staff_session(client):
    user = password_user(totp=True)
    user.is_staff = user.is_superuser = True
    user.save()
    with_totp(client, user)
    assert client.get("/admin/").status_code == 200


def test_admin_creates_a_user_whose_password_then_needs_a_factor(client):
    admin = password_user(email="root@dimagi.com")
    admin.is_staff = admin.is_superuser = True
    admin.save()
    idp_session(client, admin)
    pw = "admin-set-passphrase-55"
    r = client.post("/admin/ace_auth/user/add/", {
        "email": "Agent@Dimagi-AI.com", "display_name": "Agent",
        "password1": pw, "password2": pw,
    })
    assert r.status_code == 302, r.context["adminform"].form.errors if r.context else r
    created = User.objects.get(email="agent@dimagi-ai.com")
    assert created.check_password(pw)
    assert EmailAddress.objects.filter(user=created, verified=True).exists()
    c = Client()
    pw_login(c, email="agent@dimagi-ai.com", password=pw)
    assert signed_in(c) and c.get(ME).status_code == 403  # now enrol a factor


def test_admin_can_reset_a_locked_out_persons_factors(client):
    admin = password_user(email="root@dimagi.com")
    admin.is_staff = admin.is_superuser = True
    admin.save()
    locked_out = password_user(email="lost@dimagi.com", totp=True)
    RecoveryCodes.activate(locked_out)
    idp_session(client, admin)
    r = client.post("/admin/ace_auth/user/", {
        "action": "reset_two_step", "_selected_action": [locked_out.pk]})
    assert r.status_code == 302
    assert not Authenticator.objects.filter(user=locked_out).exists()
    event = MfaEvent.objects.get(user=locked_out, action=MfaEvent.ADMIN_RESET)
    assert event.actor == admin
    # Their next password sign-in enrols from scratch.
    c = Client()
    pw_login(c, email="lost@dimagi.com")
    assert c.get(ME).status_code == 403


# --- mail, settings, the data migration -----------------------------------------------

def test_allauth_mail_is_an_allowlist(rf):
    from allauth.core import context

    from apps.auth.allauth_adapter import AceAccountAdapter

    request = rf.get("/")
    with context.request_context(request):
        AceAccountAdapter(request).send_mail("account/email/unknown_account",
                                             "x@example.com", {})
    assert mail.outbox == []


def test_the_settings_that_hold_the_line():
    from django.conf import settings

    assert settings.ACCOUNT_LOGIN_ON_PASSWORD_RESET is False
    assert settings.ACCOUNT_EMAIL_VERIFICATION == "mandatory"
    assert settings.ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED is True
    assert settings.ACCOUNT_PREVENT_ENUMERATION is True
    assert "code" not in settings.ACCOUNT_REAUTHENTICATION_METHODS
    assert settings.MFA_TRUST_ENABLED is False and settings.MFA_PASSKEY_LOGIN_ENABLED is False
    assert set(settings.MFA_SUPPORTED_TYPES) == {"totp", "recovery_codes", "webauthn"}
    assert not hasattr(settings, "ACE_PASSWORD_RESET_ENABLED")


def test_the_migration_verifies_every_existing_accounts_address():
    from importlib import import_module

    from django.apps import apps

    migration = import_module("apps.auth.migrations.0007_verified_email_addresses")
    old_pw = User.objects.create_user(email="old@dimagi.com")
    old_pw.set_password(PASSWORD)
    old_pw.save()
    connect = User.objects.create_user(email="Connect.User@Partner.org")
    already = password_user(email="already@dimagi.com")
    migration.add_verified_addresses(apps, None)
    migration.add_verified_addresses(apps, None)  # idempotent
    for user in (old_pw, connect):
        row = EmailAddress.objects.get(user=user)
        assert row.verified and row.primary and row.email == user.email.lower()
    assert EmailAddress.objects.filter(user=already).count() == 1
    # The existing hash keeps working; the sign-in it opens still needs a factor.
    c = Client()
    pw_login(c, email="old@dimagi.com")
    assert signed_in(c) and c.get(ME).status_code == 403
