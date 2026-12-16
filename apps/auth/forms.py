"""allauth's signup form, for exactly an invite's address (canopy-web's InviteSignupForm)."""
from __future__ import annotations

from allauth.account.forms import SignupForm
from allauth.core import context
from django import forms

from apps.auth import identity


class InviteSignupForm(SignupForm):
    """allauth's signup form, for exactly the invited address.

    allauth's signup is open only to a browser holding a live invite
    (`AceAccountAdapter.is_open_for_signup`); this fixes the address to the invite's
    and refuses one that already has an account — an invite makes a NEW account,
    never sets a password on an existing one (the takeover guard).
    """

    def __init__(self, *args, **kwargs):
        from apps.auth.password_views import signup_invite

        super().__init__(*args, **kwargs)
        self.invite = signup_invite(context.request) if context.request is not None else None
        if "email" in self.fields:
            # Disabled: the posted value is ignored and the invite's address used, so the
            # form can never make an account at any other address.
            self.fields["email"].disabled = True
            self.initial["email"] = self.invite.email if self.invite else ""

    def clean_email(self):
        if self.invite is None:
            raise forms.ValidationError("This invite can no longer make an account.")
        email = identity.normalize_email(self.invite.email)
        if identity.account_exists(email):
            raise forms.ValidationError(
                "An account for this address already exists. Sign in the way you usually "
                "do, then add a password from your account page.")
        self.account_already_exists = False
        return email
