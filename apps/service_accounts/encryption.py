"""Fernet encryption for service account credentials.

The key comes from FIELD_ENCRYPTION_KEY (ACE_FIELD_ENCRYPTION_KEY in prod), not
SECRET_KEY; tokens written under the old SHA256(SECRET_KEY) key still decrypt and
are moved over by the service_accounts 0002 migration. See apps/common/field_keys.py.
"""

from apps.common.field_keys import token_keyring


def encrypt(plaintext: str) -> str:
    """Encrypt a string. Returns a Fernet token (URL-safe base64)."""
    return token_keyring().encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    """Decrypt a Fernet token back to the original string."""
    return token_keyring().decrypt(ciphertext.encode()).decode()
