"""Who changed whose second factor, and when (`MfaEvent`).

allauth.mfa announces every change as a signal; this writes one row per change, plus
one for an admin's "reset two-step sign-in". Never raises into the request: an audit
row that fails to write is logged, the change itself stands.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def record(user, action: str, *, authenticator_type: str = "", actor=None) -> None:
    from apps.auth.models import MfaEvent

    try:
        MfaEvent.objects.create(
            user=user, email=getattr(user, "email", "") or "", action=action,
            authenticator_type=authenticator_type or "", actor=actor,
        )
    except Exception:  # noqa: BLE001 — the audit never fails the change it records
        logger.exception("mfa_audit: could not record %s for user=%s", action,
                         getattr(user, "pk", None))
    logger.info("mfa %s %s user=%s actor=%s", action, authenticator_type,
                getattr(user, "pk", None), getattr(actor, "pk", None))


def _actor(request, user):
    acting = getattr(request, "user", None) if request is not None else None
    return acting if getattr(acting, "is_authenticated", False) else user


def on_added(sender, request=None, user=None, authenticator=None, **kwargs):
    if user is not None and authenticator is not None:
        from apps.auth.models import MfaEvent

        record(user, MfaEvent.ADDED, authenticator_type=authenticator.type,
               actor=_actor(request, user))


def on_removed(sender, request=None, user=None, authenticator=None, **kwargs):
    if user is not None and authenticator is not None:
        from apps.auth.models import MfaEvent

        record(user, MfaEvent.REMOVED, authenticator_type=authenticator.type,
               actor=_actor(request, user))


def on_reset(sender, request=None, user=None, authenticator=None, **kwargs):
    if user is not None and authenticator is not None:
        from apps.auth.models import MfaEvent

        record(user, MfaEvent.RESET, authenticator_type=authenticator.type,
               actor=_actor(request, user))


def admin_reset(user, *, actor) -> int:
    """Remove every authenticator a person has (TOTP, WebAuthn, recovery codes): their
    next password sign-in enrols from scratch. For a locked-out person; recorded."""
    from allauth.mfa.models import Authenticator

    from apps.auth.models import MfaEvent

    deleted, _ = Authenticator.objects.filter(user=user).delete()
    record(user, MfaEvent.ADMIN_RESET, actor=actor)
    return deleted
