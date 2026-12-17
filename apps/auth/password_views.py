"""Email + password: allauth's own views, with ace-web's additions.

allauth.account does sign-in, reset, mailbox verification (by code) and password
change; allauth.mfa does the second factor. What is ace-web's:

- **The sign-in page** (`AceLoginView`): allauth's form beside the Connect and Google
  buttons, at the address people already use (/auth/login/).
- **Password accounts come only from invites** (`invite_signup`, `forms.InviteSignupForm`):
  an invite makes a NEW account for its own address, never sets a password on an
  existing one. Accepting the invite stays the SPA's explicit step (/invite/<token>).
- **A password only behind a second factor** (`set_password`): adding a password to a
  Google/Connect account needs a factor enrolled first — a password with no factor lets
  whoever first signs in with it enrol THEIR authenticator.
- **No password for an allowlisted address** (`login_gate.must_sign_in_with_google`): no
  password account from an invite, no "set a password" — the organisation's Google account
  (or Connect) is how those people sign in. The same rule as canopy-web's USE_GOOGLE.
- **The account page** (`account`): every way into this account, in one place.

Policy (admission, mail, rate limits) is the adapter's: apps/auth/allauth_adapter.py.
The second factor's enforcement: apps/auth/mfa_enforcement.py.
"""
from __future__ import annotations

import logging

from allauth.account.internal.flows.login import record_authentication
from allauth.account.views import LoginView
from allauth.account.views import password_set as allauth_password_set
from allauth.mfa.models import Authenticator
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import urlencode

from apps.auth import google_oauth, identity, login_gate
from apps.auth.mfa_adapter import has_second_factor
from apps.workspaces.models import WorkspaceInvite

logger = logging.getLogger(__name__)

#: The invite a browser came through to make a password account (its token).
SIGNUP_INVITE_SESSION_KEY = "ace_signup_invite"


def script_prefix() -> str:
    return settings.FORCE_SCRIPT_NAME or ""


def home_url() -> str:
    return reverse("home")


class AceLoginView(LoginView):
    """The one sign-in page: Connect, Google, and allauth's email + password form."""

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # The address is the account's username to a password manager; never
        # auto-capitalised or spell-checked on a phone.
        form.fields["login"].widget.attrs.update(
            autocomplete="username", autocapitalize="off", spellcheck="false")
        # allauth's "Forgot your password?" help text: the page has its own link, and
        # Django would otherwise point aria-describedby at a help element never rendered.
        form.fields["password"].help_text = ""
        return form

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            next=ctx.get("redirect_field_value") or home_url(),
            google_enabled=google_oauth.is_configured(),
            show_test_login=bool(
                getattr(settings, "DEBUG", False)
                and getattr(settings, "ACE_ALLOW_TEST_LOGIN", False)
            ),
            test_login_url=f"{script_prefix()}/auth/test-login/",
            post_login_url=home_url(),
        )
        return ctx


login = AceLoginView.as_view()


# --- password accounts come from invites ---------------------------------------------

def _invite(token: str | None) -> WorkspaceInvite | None:
    if not token:
        return None
    return WorkspaceInvite.objects.select_related("workspace").filter(token=token).first()


def _live(invite: WorkspaceInvite | None) -> bool:
    return invite is not None and invite.is_pending()


def signup_invite(request) -> WorkspaceInvite | None:
    """The live invite this browser may make a password account from, or None — which
    closes allauth's signup (`AceAccountAdapter.is_open_for_signup`)."""
    session = getattr(request, "session", None)
    invite = _invite(session.get(SIGNUP_INVITE_SESSION_KEY) if session is not None else None)
    if not _live(invite) or identity.account_exists(invite.email):
        return None
    if login_gate.must_sign_in_with_google(invite.email):
        return None
    return invite


def spa_invite_path(token: str) -> str:
    return f"{script_prefix()}/invite/{token}"


def invite_signup(request, token: str):
    """`/auth/invite/<token>/password/`: make a password account to accept this invite."""
    invite = _invite(token)
    if request.user.is_authenticated:
        return HttpResponseRedirect(spa_invite_path(token))
    if not _live(invite):
        return render(request, "auth/invite.html", {"invalid": True}, status=410)
    if login_gate.must_sign_in_with_google(invite.email):
        # An allowlisted address signs in with its organisation's Google account: the
        # invite page offers that (and Connect) instead of a password account.
        return HttpResponseRedirect(reverse("auth:invite", kwargs={"token": token}))
    if identity.account_exists(invite.email):
        # Setting a password here would let anyone holding the link take the account
        # over: its owner signs in the way they already do and adds a password from
        # their account page.
        return HttpResponseRedirect(reverse("auth:invite", kwargs={"token": token}))
    request.session[SIGNUP_INVITE_SESSION_KEY] = token
    return HttpResponseRedirect(
        f"{reverse('account_signup')}?{urlencode({'next': spa_invite_path(token)})}")


def on_signed_up(sender, request=None, user=None, **kwargs):
    """A password signup is a password sign-in: record it, so the session it opens is
    held to a second factor like any other (`mfa_enforcement.session_needs_second_factor`)."""
    if request is None or user is None:
        return
    request.session.pop(SIGNUP_INVITE_SESSION_KEY, None)
    record_authentication(request, user, method="password", signup=True)
    logger.info("Created a password account for %s from an invite", user.email)


# --- the account page ----------------------------------------------------------------

def _use_google(request):
    """No password for this account: say why, and offer the way it does sign in."""
    return render(request, "auth/use_google.html", {
        "message": login_gate.use_google_message(request.user.email),
        "back_url": reverse("auth:account"),
    }, status=403)


@login_required
def set_password(request):
    """allauth's "set a password" page, behind a second factor already enrolled — and
    never for an allowlisted address, which signs in with its organisation's Google."""
    if login_gate.must_sign_in_with_google(request.user.email):
        return _use_google(request)
    if not request.user.has_usable_password() and not has_second_factor(request.user):
        messages.info(request, "Set up two-step sign-in first: a password always needs "
                               "a second factor behind it.")
        return HttpResponseRedirect(reverse("mfa_index"))
    return allauth_password_set(request)


@login_required
def password_change(request):
    """The old /auth/password/ address: change the password, or set the first one."""
    if login_gate.must_sign_in_with_google(request.user.email):
        return _use_google(request)
    if request.user.has_usable_password():
        return HttpResponseRedirect(reverse("account_change_password"))
    return HttpResponseRedirect(reverse("account_set_password"))


@login_required
def account(request):
    """Ways into this account: a password, its second factor, Google."""
    user = request.user
    factors = set(Authenticator.objects.filter(user=user).values_list("type", flat=True))
    return render(request, "auth/account.html", {
        "has_password": user.has_usable_password(),
        "use_google": login_gate.must_sign_in_with_google(user.email),
        "use_google_message": login_gate.use_google_message(user.email),
        "has_totp": Authenticator.Type.TOTP in factors,
        "has_webauthn": Authenticator.Type.WEBAUTHN in factors,
        "has_recovery_codes": Authenticator.Type.RECOVERY_CODES in factors,
        "google_linked": bool(user.google_sub),
        "google_enabled": google_oauth.is_configured(),
        "home_url": home_url(),
    })
