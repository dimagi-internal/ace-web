"""Keys for ace-web's encrypted column, independent of Django's SECRET_KEY.

``ServiceAccount.credential_encrypted`` (a Fernet token, apps/service_accounts)
used to be keyed from SHA256(SECRET_KEY), so rotating SECRET_KEY, the
session-signing key, would have silently destroyed every stored credential.

Now every write uses a key derived from FIELD_ENCRYPTION_KEY, and every read
tries that first and then the legacy SECRET_KEY key, so rows written before the
migration (or by an old task during a rolling deploy) still open.
``reencrypt_service_accounts`` moves rows between them; the data migration runs
it, and ``manage.py reencrypt_field_keys`` re-runs it.

The field key is versioned: ``FIELD_ENCRYPTION_KEY_FALLBACKS``
(``ACE_FIELD_ENCRYPTION_KEY_FALLBACKS``, comma-separated, newest first) are older field
keys that still READ but never write. To rotate the field key: set the new key as
``ACE_FIELD_ENCRYPTION_KEY`` and the old one as a fallback, deploy, run
``manage.py reencrypt_field_keys`` (it reports ``unreadable: 0`` when every row opened),
then drop the fallback. The legacy path likewise tries ``SECRET_KEY`` and each
``SECRET_KEY_FALLBACKS`` entry, so rotating SECRET_KEY cannot strand a row an old task
wrote under the pre-#956 scheme.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.utils.encoding import force_bytes


def _subkey(secret: bytes, label: bytes) -> bytes:
    """A 32-byte key for one purpose, so no two uses share a key."""
    return hmac.new(secret, b"ace-web field keys v1|" + label, hashlib.sha256).digest()


def _field_secret() -> bytes:
    return force_bytes(settings.FIELD_ENCRYPTION_KEY)


def _fallback_field_secrets() -> list[bytes]:
    """Older field keys, newest first: read, never written."""
    return [force_bytes(s) for s in getattr(settings, "FIELD_ENCRYPTION_KEY_FALLBACKS", []) if s]


def _legacy_secrets() -> list:
    """SECRET_KEY, then each SECRET_KEY_FALLBACKS entry: the pre-#956 scheme's keys."""
    return [settings.SECRET_KEY, *[s for s in getattr(settings, "SECRET_KEY_FALLBACKS", []) if s]]


# --- ServiceAccount.credential_encrypted (Fernet token text) ----------------


def _token_fernet(secret: bytes) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_subkey(secret, b"service-account fernet")))


def current_token_fernet() -> Fernet:
    return _token_fernet(_field_secret())


def legacy_token_fernet(secret=None) -> Fernet:
    secret = settings.SECRET_KEY if secret is None else secret
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(force_bytes(secret)).digest()))


def _readable_token_fernets() -> list[Fernet]:
    return [
        current_token_fernet(),
        *[_token_fernet(s) for s in _fallback_field_secrets()],
        *[legacy_token_fernet(s) for s in _legacy_secrets()],
    ]


def token_keyring() -> MultiFernet:
    """Encrypts with the current key; decrypts with current, fallbacks, then legacy."""
    return MultiFernet(_readable_token_fernets())


def reencrypt_token(token: str, *, to_legacy: bool = False) -> str | None:
    """The token under the target key, or None when it is already there."""
    target = legacy_token_fernet() if to_legacy else current_token_fernet()
    try:
        target.decrypt(token.encode())
        return None
    except InvalidToken:
        pass
    ring = MultiFernet([target, *_readable_token_fernets()])
    return ring.rotate(token.encode()).decode()


# --- bulk, for the data migration and the management command ---------------


def reencrypt_service_accounts(model, *, to_legacy: bool = False) -> dict:
    moved = already = failed = 0
    for sa in model.objects.all().only("id", "credential_encrypted"):
        try:
            new = reencrypt_token(sa.credential_encrypted, to_legacy=to_legacy)
        except InvalidToken:
            failed += 1
            continue
        if new is None:
            already += 1
            continue
        model.objects.filter(pk=sa.pk).update(credential_encrypted=new)
        moved += 1
    return {"moved": moved, "already": already, "unreadable": failed}
