"""The public invite page: choose how to sign in — Connect, Google, or a new password account.

`/invite/<token>` (the SPA route) sends anonymous visitors here, because the
invitee may have no CommCare account and the SPA shell is login-gated. A password
account is made by allauth's signup, for the invite's address only
(`password_views.invite_signup`) — never on an address that already has an account,
and never on an allowlisted address (it signs in with its organisation's Google).
"""
from __future__ import annotations

import logging

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.generic import TemplateView

from apps.auth import google_oauth, identity, login_gate
from apps.auth.password_views import spa_invite_path
from apps.workspaces.models import WorkspaceInvite

logger = logging.getLogger(__name__)


def invite_entry(request: HttpRequest, token: str) -> HttpResponse:
    """`/invite/<token>`: signed in → the SPA accept page; anonymous → choose a method."""
    if request.user.is_authenticated:
        return TemplateView.as_view(template_name="index.html")(request)
    return redirect("auth:invite", token=token)


def _pending(token: str) -> WorkspaceInvite | None:
    invite = WorkspaceInvite.objects.select_related("workspace").filter(token=token).first()
    return invite if invite and invite.is_pending() else None


def invite_page(request: HttpRequest, token: str) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect(spa_invite_path(token))
    invite = _pending(token)
    if invite is None:
        return render(request, "auth/invite.html", {"invalid": True}, status=410)
    return render(request, "auth/invite.html", {
        "invite": invite,
        # An account with this email already exists: setting a password here would
        # let anyone holding the link take it over, so the existing owner signs in
        # (any method) and adds a password from their account page.
        "existing_account": identity.account_exists(invite.email),
        # An allowlisted address signs in with its organisation's Google account (or
        # Connect): no password account, nor "sign in with email" (login_gate).
        "use_google": login_gate.must_sign_in_with_google(invite.email),
        "use_google_message": login_gate.use_google_message(invite.email),
        "next": spa_invite_path(token),
        "google_enabled": google_oauth.is_configured(),
    })
