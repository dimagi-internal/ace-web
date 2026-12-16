"""allauth's account adapter: email + password held to ace-web's ONE admission gate and
a second factor. The same design as canopy-web's `CustomAccountAdapter`
(apps/common/auth_adapter.py there).

- **Every password sign-in passes the same gate as Google and Connect** (`pre_login` →
  `identity.admit`, i.e. `login_gate.admission_rule`), and an inactive account is
  refused. An address on an allowlisted domain is refused too: it signs in with its
  organisation's Google account (`login_gate.must_sign_in_with_google`) and gets no
  reset mail. Then mailbox verification (by code), then the second factor
  (allauth.mfa's stage; `mfa_enforcement` confines a session that has none yet).
- **Signup is invite-only** (`is_open_for_signup`): open only to a browser that came
  through a live invite's link (`password_views.invite_signup`), for that invite's
  address only, never onto an existing account.
- **Mail is an allowlist** (`send_mail`): a new allauth message fails closed.
- **Rate limits key on the real client** (`get_client_ip` → `rate_limit.client_ip`, the
  one X-Forwarded-For reader): behind the ALB, allauth's REMOTE_ADDR would make every
  per-IP limit one global one.
- **Redirects keep the /ace prefix and stay on this host** (`is_safe_url`).
"""
from __future__ import annotations

import logging

from allauth.account import app_settings as account_settings
from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.internal.stagekit import clear_login
from allauth.core import context
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from apps.auth import google_oauth, identity, login_gate
from apps.auth.mfa_enforcement import signed_in_recently
from apps.common.rate_limit import client_ip

logger = logging.getLogger(__name__)


def admits_password_sign_in(user) -> bool:
    """The login gate for a password sign-in — the SAME rule Google and Connect are held
    to (`identity.admit`). Run on EVERY password sign-in, so removing someone's standing
    closes their next sign-in exactly as it does for the other doors."""
    if user is None or not user.is_active:
        return False
    email = identity.normalize_email(user.email)
    return bool(email) and identity.admit(email, method=identity.METHOD_EMAIL)


#: allauth mail ace-web sends, and nothing else: each password flow's own message (a
#: reset link, a mailbox code) and the security notices about a change to a sign-in
#: method. Never "no account with that address" or "that account already exists".
SENT_MAIL = frozenset({
    "account/email/password_reset_key",
    "account/email/email_confirmation",
    "account/email/email_confirmation_signup",
    "account/email/password_changed",
    "account/email/password_set",
    "account/email/password_reset",
    "mfa/email/totp_activated",
    "mfa/email/totp_deactivated",
    "mfa/email/webauthn_added",
    "mfa/email/webauthn_removed",
    "mfa/email/recovery_codes_generated",
})

#: allauth's chatter that would pile up unread: the SPA never renders Django messages.
_QUIET_MESSAGES = frozenset({
    "account/messages/logged_in.txt",
    "account/messages/logged_out.txt",
})


class AceAccountAdapter(DefaultAccountAdapter):

    def is_open_for_signup(self, request):
        from apps.auth.password_views import signup_invite

        return signup_invite(request) is not None

    def pre_login(self, request, user, **kwargs):
        response = super().pre_login(request, user, **kwargs)  # inactive → allauth's page
        if response is not None:
            return response
        if not admits_password_sign_in(user):
            logger.warning("password sign-in refused by the login gate: user=%s", user.pk)
            clear_login(request)
            return render(request, "account/not_admitted.html", {
                "message": identity.not_admitted_message(),
            }, status=403)
        if login_gate.must_sign_in_with_google(user.email):
            # An allowlisted address signs in with its organisation's Google account;
            # a password (one set before this rule) is kept but never opens a session.
            logger.warning("password sign-in refused: user=%s is on an allowlisted domain",
                           user.pk)
            clear_login(request)
            return render(request, "auth/use_google.html", {
                "message": login_gate.use_google_message(user.email),
                "next": request.POST.get("next") or request.GET.get("next") or "",
            }, status=403)
        return None

    # --- re-authentication ------------------------------------------------------------

    def is_reauthentication_required(self, *, app: str, **kwargs) -> bool:
        """A sign-in in the last few minutes (any door) is a fresh proof; otherwise ask
        for one (`get_reauthentication_methods`)."""
        request = context.request
        if request is not None and signed_in_recently(
                request, account_settings.REAUTHENTICATION_TIMEOUT):
            return False
        return True

    def get_reauthentication_methods(self, user):
        """allauth's (password, second factor), plus signing in again through Google or
        Connect — the only proof a person who has neither can give."""
        # allauth appends `?next=` to these itself (suspend_request, and the
        # alternatives on the re-authentication page), so the URLs are bare.
        methods = super().get_reauthentication_methods(user)
        if not user.is_authenticated:
            return methods
        if google_oauth.is_configured() and user.google_sub:
            methods.append({"id": "google", "description": "Sign in with Google again",
                            "url": reverse("auth:google_initiate")})
        if settings.CONNECT_OAUTH_CLIENT_ID and settings.CONNECT_OAUTH_CLIENT_SECRET:
            methods.append({"id": "connect", "description": "Sign in with Connect again",
                            "url": reverse("auth:initiate")})
        return methods

    # --- the real client, this host -------------------------------------------------

    def get_client_ip(self, request):
        ip = client_ip(request)
        if not ip or ip == "unknown":
            raise PermissionDenied("Unable to determine client IP address")
        return ip

    def is_safe_url(self, url):
        # allauth's own check trusts every host in ALLOWED_HOSTS. Trust a relative URL
        # and the host this request came in on, nothing else.
        request = context.request
        allowed = set()
        if request is not None:
            try:
                allowed.add(request.get_host())
            except Exception:  # noqa: BLE001 — a bad Host header earns no trust
                pass
        return url_has_allowed_host_and_scheme(url, allowed_hosts=allowed)

    # --- mail -----------------------------------------------------------------------

    def send_password_reset_mail(self, user, email, context):
        # A reset changes a password; it never makes one. An account that signs in only
        # with Google/Connect adds a password from its account page, signed in and behind
        # a second factor — never through its inbox. The page reads the same either way.
        if not user.has_usable_password():
            logger.info("password reset not sent: user=%s has no password", user.pk)
            return None
        if login_gate.must_sign_in_with_google(user.email):
            # Its password can no longer sign in: a reset link would be a dead end.
            logger.info("password reset not sent: user=%s signs in with Google", user.pk)
            return None
        return super().send_password_reset_mail(user, email, context)

    def send_mail(self, template_prefix, email, context):
        if template_prefix not in SENT_MAIL:
            logger.warning("suppressed allauth mail %r", template_prefix)
            return None
        return super().send_mail(template_prefix, email, context)

    def add_message(self, request, level, message_template=None, message_context=None,
                    extra_tags="", message=None):
        if message_template in _QUIET_MESSAGES:
            return
        return super().add_message(request, level, message_template=message_template,
                                   message_context=message_context, extra_tags=extra_tags,
                                   message=message)
