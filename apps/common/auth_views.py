"""Who may make instance-wide changes: staff and ACE automation accounts.

Used by ``apps/api/deps.py``.
"""
from __future__ import annotations

# Domain reserved for ACE automation identities (e.g. ace@dimagi-ai.com).
_AUTOMATION_EMAIL_DOMAIN = "@dimagi-ai.com"


def _can_write_global(user) -> bool:
    """Return True for staff users and automation accounts on @dimagi-ai.com."""
    if user.is_staff:
        return True
    email = (user.email or "").lower()
    return email.endswith(_AUTOMATION_EMAIL_DOMAIN)
