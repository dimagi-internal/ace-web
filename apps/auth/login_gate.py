"""Who may sign in to ace-web.

Connect OAuth proves who someone is; this decides whether ace-web lets them
in. Workspace membership is the real access-control gate, so beyond the
`ACE_ALLOWED_EMAIL_DOMAINS` list we also admit anyone a workspace has
invited, and anyone who already belongs to a workspace. The membership rule
matters because accepting an invite uses it up — without it an invited
partner could sign in exactly once. Removing someone's last membership is
therefore how a partner is cut off.

An address on an allowlisted domain is the organisation's own, so it signs in
the way the organisation vouches for it: its Google Workspace account (or
Connect) — never a password, and never a consumer Google account
(`must_sign_in_with_google`, `google_account_vouches_for`). The same rule as
canopy-web (`password_auth.refusal_for` → USE_GOOGLE, and the `hd` check in its
`auth_adapter.pre_social_login`).

Spec: docs/specs/2026-09-28-clone-and-release-design.md § A;
docs/specs/2026-10-08-normal-login-design.md § Allowlisted domains.
"""
from __future__ import annotations

from django.conf import settings
from django.db.models import Q
from django.utils import timezone


def allowed_domains() -> list[str]:
    """`ACE_ALLOWED_EMAIL_DOMAINS`, lowercased. Empty = no allowlist (anyone)."""
    raw = getattr(settings, "ACE_ALLOWED_EMAIL_DOMAINS", []) or []
    return [d.strip().lower().lstrip("@") for d in raw if d and d.strip()]


def email_domain(email: str) -> str:
    return (email or "").strip().lower().rpartition("@")[2]


def on_allowed_domain(email: str) -> bool:
    """`email` is at an allowlisted domain. False when there is no allowlist: then no
    domain belongs to an organisation, and nothing below applies."""
    domain = email_domain(email)
    return bool(domain) and domain in allowed_domains()


def must_sign_in_with_google(email: str) -> bool:
    """An allowlisted address gets no password: no password account from an invite, no
    password added in account settings, no password sign-in (an old password is kept,
    unused). A password would be a door around the Google Workspace check below.

    Only while Google sign-in is configured: without it there is no door to send the
    person to, and refusing the password would lock them out.
    """
    from apps.auth import google_oauth

    return on_allowed_domain(email) and google_oauth.is_configured()


def google_account_vouches_for(email: str, hd: str) -> bool:
    """A Google sign-in may stand for `email`. For an allowlisted address the account
    must be one the domain's own Google Workspace issued — its `hd` (hosted domain)
    claim names an allowlisted domain. Anyone who can receive mail at the address can
    register a CONSUMER Google account for it and verify it; only the Workspace admin
    can make one that carries `hd`. Other addresses (invited partners) need no `hd`."""
    if not on_allowed_domain(email):
        return True
    return (hd or "").strip().lower() in allowed_domains()


def use_google_message(email: str) -> str:
    """Why an allowlisted address cannot use a password, for every page that refuses one."""
    return (
        f"@{email_domain(email)} accounts sign in with their organisation's Google "
        "account (or with Connect), not a password."
    )


def admission_rule(email: str) -> str | None:
    """Return the rule that admits `email`, or None to reject it.

    Rules, checked in order: ``"open"`` (the domain list is empty),
    ``"domain"``, ``"invite"`` (a pending workspace invite), ``"membership"``.
    """
    from apps.workspaces.models import WorkspaceInvite, WorkspaceMembership

    email = (email or "").strip().lower()
    if not allowed_domains():
        return "open"
    if not email:
        return None
    if on_allowed_domain(email):
        return "domain"

    pending_invite = WorkspaceInvite.objects.filter(
        Q(email__iexact=email),
        accepted_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    )
    if pending_invite.exists():
        return "invite"
    if WorkspaceMembership.objects.filter(user__email__iexact=email).exists():
        return "membership"
    return None


def is_internal(user) -> bool:
    """True for Dimagi staff: ``is_staff``, or an email on the domain list.

    Invite-only login (`admission_rule`'s "invite" / "membership" rules) lets
    outside reviewers sign in, so "signed in" no longer means "Dimagi". Any
    endpoint that was written assuming it did — plugin refresh, the system
    overview, workspace creation — checks this instead.
    """
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_staff", False):
        return True
    if not allowed_domains():
        return True
    return on_allowed_domain(getattr(user, "email", "") or "")
