"""Keys for ace-web's encrypted columns, independent of Django's SECRET_KEY.

Two columns hold credentials at rest:

- ``UserCredential.blob_encrypted`` (django-cryptography's ``encrypt()`` field);
- ``ServiceAccount.credential_encrypted`` (a Fernet token, apps/service_accounts).

Both used to be keyed from SECRET_KEY: django-cryptography derives its AES key
from ``CRYPTOGRAPHY_KEY`` (unset here, so SECRET_KEY) and HMACs with the raw
SECRET_KEY whatever key it is given, and the service-account Fernet key was
SHA256(SECRET_KEY). ``ACE_FIELD_ENCRYPTION_KEY`` (FIELD_ENCRYPTION_KEY) was set
in prod but read by nothing. So rotating SECRET_KEY, the session-signing key,
would have silently destroyed every stored credential, and the two secrets could
never be handled separately.

Now every write uses keys derived from FIELD_ENCRYPTION_KEY, and every read tries
those first and then the exact legacy SECRET_KEY scheme, so rows written before
the migration (or by an old task during a rolling deploy) still open. The
``reencrypt_*`` functions move a row from the legacy keys to the current ones;
the data migrations run them, and ``manage.py reencrypt_field_keys`` re-runs them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from django.conf import settings
from django.core.signing import BadSignature
from django.utils.encoding import force_bytes
from django_cryptography.core.signing import FernetSigner
from django_cryptography.utils.crypto import FernetBytes
from django_cryptography.utils.crypto import InvalidToken as DCInvalidToken

_FAILED = (BadSignature, DCInvalidToken)


def _subkey(secret: bytes, label: bytes) -> bytes:
    """A 32-byte key for one purpose, so no two uses share a key."""
    return hmac.new(secret, b"ace-web field keys v1|" + label, hashlib.sha256).digest()


def _django_cryptography_aes_key(secret: bytes | str) -> bytes:
    """django-cryptography's own derivation of CRYPTOGRAPHY_KEY from a secret."""
    return PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=force_bytes(settings.CRYPTOGRAPHY_SALT),
        iterations=30000,
    ).derive(force_bytes(secret))


def _field_secret() -> bytes:
    return force_bytes(settings.FIELD_ENCRYPTION_KEY)


# --- UserCredential.blob_encrypted (django-cryptography bytes) ---------------


def current_field_cipher() -> FernetBytes:
    secret = _field_secret()
    return FernetBytes(_subkey(secret, b"blob aes"), FernetSigner(_subkey(secret, b"blob hmac")))


def legacy_field_cipher() -> FernetBytes:
    """What ``encrypt()`` used before: AES from PBKDF2(SECRET_KEY), HMAC with SECRET_KEY."""
    return FernetBytes(
        _django_cryptography_aes_key(settings.SECRET_KEY), FernetSigner(settings.SECRET_KEY)
    )


class KeyringFernetBytes:
    """Stands in for a field's FernetBytes: writes current, reads current then legacy."""

    def encrypt(self, data: bytes | str) -> bytes:
        return current_field_cipher().encrypt(data)

    def decrypt(self, data: bytes, ttl: int | None = None) -> bytes:
        try:
            return current_field_cipher().decrypt(data, ttl)
        except _FAILED:
            return legacy_field_cipher().decrypt(data, ttl)


def keyring(field):
    """Wrap a django-cryptography ``encrypt()`` field so it uses the key ring.

    Only the field's cipher changes; its deconstruction (and so its migrations)
    stays exactly ``encrypt(models.TextField())``.
    """
    field._fernet = KeyringFernetBytes()
    return field


def reencrypt_field_blob(blob: bytes, *, to_legacy: bool = False) -> bytes | None:
    """The blob under the target keys, or None when it is already there."""
    target, source = (
        (legacy_field_cipher(), current_field_cipher())
        if to_legacy
        else (current_field_cipher(), legacy_field_cipher())
    )
    try:
        target.decrypt(blob)
        return None
    except _FAILED:
        pass
    return target.encrypt(source.decrypt(blob))


# --- ServiceAccount.credential_encrypted (Fernet token text) ----------------


def current_token_fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_subkey(_field_secret(), b"service-account fernet")))


def legacy_token_fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest()))


def token_keyring() -> MultiFernet:
    """Encrypts with the current key; decrypts with current, then legacy."""
    return MultiFernet([current_token_fernet(), legacy_token_fernet()])


def reencrypt_token(token: str, *, to_legacy: bool = False) -> str | None:
    """The token under the target key, or None when it is already there."""
    target = legacy_token_fernet() if to_legacy else current_token_fernet()
    try:
        target.decrypt(token.encode())
        return None
    except InvalidToken:
        pass
    ring = MultiFernet([target, current_token_fernet(), legacy_token_fernet()])
    return ring.rotate(token.encode()).decode()


# --- bulk, for the data migrations and the management command ---------------


def reencrypt_user_credentials(
    connection, table: str = "common_user_credential", *, to_legacy: bool = False
) -> dict:
    """Re-key every UserCredential row in place. Raw SQL, so it is model-state free."""
    moved = already = failed = 0
    with connection.cursor() as cur:
        cur.execute(f"SELECT id, blob_encrypted FROM {table} WHERE blob_encrypted IS NOT NULL")
        rows = cur.fetchall()
        for pk, blob in rows:
            try:
                new = reencrypt_field_blob(bytes(blob), to_legacy=to_legacy)
            except _FAILED:
                failed += 1  # opens under neither key; left as it was
                continue
            if new is None:
                already += 1
                continue
            cur.execute(f"UPDATE {table} SET blob_encrypted = %s WHERE id = %s", [new, pk])
            moved += 1
    return {"moved": moved, "already": already, "unreadable": failed}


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
