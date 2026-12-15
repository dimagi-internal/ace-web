"""Credentials at rest are keyed from FIELD_ENCRYPTION_KEY; legacy SECRET_KEY rows still open."""

import json
import pickle

import pytest
from cryptography.fernet import InvalidToken
from django.contrib.auth import get_user_model
from django.core.signing import BadSignature
from django.db import connection
from django.test import override_settings

from apps.common import field_keys
from apps.common.models import UserCredential
from apps.service_accounts.encryption import decrypt, encrypt
from apps.service_accounts.models import ServiceAccount

TABLE = UserCredential._meta.db_table
BLOB = json.dumps({"claudeAiOauth": {"accessToken": "sk-ant-oat01-abcdefghijklmno"}})


def _raw_blob(pk) -> bytes:
    with connection.cursor() as cur:
        cur.execute(f"SELECT blob_encrypted FROM {TABLE} WHERE id = %s", [pk])
        return bytes(cur.fetchone()[0])


def _legacy_row() -> UserCredential:
    """A row exactly as the pre-key-ring code wrote it."""
    cred = UserCredential.objects.create(
        user=get_user_model().objects.create_user(email="legacy@dimagi.com"),
        blob_encrypted="placeholder",
        token_prefix="sk-ant-oat01-ab",
    )
    legacy = field_keys.legacy_field_cipher().encrypt(pickle.dumps(BLOB))
    with connection.cursor() as cur:
        cur.execute(f"UPDATE {TABLE} SET blob_encrypted = %s WHERE id = %s", [legacy, cred.pk])
    return cred


def _opens(cipher, blob) -> bool:
    try:
        cipher.decrypt(blob)
        return True
    except (BadSignature, Exception):
        return False


@pytest.mark.django_db
def test_new_writes_use_the_field_key_not_secret_key():
    cred = UserCredential.objects.create(
        user=get_user_model().objects.create_user(email="new@dimagi.com"),
        blob_encrypted=BLOB,
        token_prefix="sk-ant-oat01-ab",
    )
    raw = _raw_blob(cred.pk)
    assert _opens(field_keys.current_field_cipher(), raw)
    assert not _opens(field_keys.legacy_field_cipher(), raw)


@pytest.mark.django_db
def test_legacy_rows_still_read():
    cred = _legacy_row()
    assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB


@pytest.mark.django_db
def test_reencrypt_moves_legacy_rows_and_is_idempotent_and_reversible():
    cred = _legacy_row()

    assert field_keys.reencrypt_user_credentials(connection, TABLE) == {
        "moved": 1,
        "already": 0,
        "unreadable": 0,
    }
    raw = _raw_blob(cred.pk)
    assert _opens(field_keys.current_field_cipher(), raw)
    assert not _opens(field_keys.legacy_field_cipher(), raw)
    assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB

    assert field_keys.reencrypt_user_credentials(connection, TABLE) == {
        "moved": 0,
        "already": 1,
        "unreadable": 0,
    }

    field_keys.reencrypt_user_credentials(connection, TABLE, to_legacy=True)
    assert _opens(field_keys.legacy_field_cipher(), _raw_blob(cred.pk))
    assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB


@pytest.mark.django_db
def test_rekeyed_rows_survive_a_secret_key_rotation():
    cred = _legacy_row()
    field_keys.reencrypt_user_credentials(connection, TABLE)
    with override_settings(SECRET_KEY="a-rotated-session-signing-key"):
        assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB


def test_service_account_tokens_use_the_field_key_and_legacy_still_decrypts():
    token = encrypt("sa-secret")
    with pytest.raises(InvalidToken):
        field_keys.legacy_token_fernet().decrypt(token.encode())

    legacy = field_keys.legacy_token_fernet().encrypt(b"old-secret").decode()
    assert decrypt(legacy) == "old-secret"

    moved = field_keys.reencrypt_token(legacy)
    assert decrypt(moved) == "old-secret"
    assert field_keys.reencrypt_token(moved) is None
    with override_settings(SECRET_KEY="a-rotated-session-signing-key"):
        assert decrypt(moved) == "old-secret"
    back = field_keys.reencrypt_token(moved, to_legacy=True)
    assert field_keys.legacy_token_fernet().decrypt(back.encode()) == b"old-secret"


@pytest.mark.django_db
def test_reencrypt_service_accounts():
    sa = ServiceAccount.objects.create(
        name="drive",
        credential_type="api_key",
        credential_encrypted=field_keys.legacy_token_fernet().encrypt(b"k").decode(),
    )
    assert field_keys.reencrypt_service_accounts(ServiceAccount) == {
        "moved": 1,
        "already": 0,
        "unreadable": 0,
    }
    sa.refresh_from_db()
    assert sa.credential_json == "k"
    assert field_keys.reencrypt_service_accounts(ServiceAccount)["moved"] == 0


# --- rotating the field key itself (ACE_FIELD_ENCRYPTION_KEY_FALLBACKS) ------

OLD_KEY = b"the-old-field-key"
NEW_KEY = b"the-new-field-key"


@pytest.mark.django_db
def test_field_key_rotation_reads_through_fallback_then_reencrypt_moves_rows():
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY):
        cred = UserCredential.objects.create(
            user=get_user_model().objects.create_user(email="rot@dimagi.com"),
            blob_encrypted=BLOB,
            token_prefix="sk-ant-oat01-ab",
        )
        sa = ServiceAccount.objects.create(
            name="drive", credential_type="api_key", credential_encrypted=encrypt("sa-k")
        )

    # New key, old one as a fallback: everything still reads.
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEY_FALLBACKS=[OLD_KEY]):
        assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB
        assert ServiceAccount.objects.get(pk=sa.pk).credential_json == "sa-k"
        assert field_keys.reencrypt_user_credentials(connection, TABLE)["moved"] == 1
        assert field_keys.reencrypt_service_accounts(ServiceAccount)["moved"] == 1
        assert field_keys.reencrypt_user_credentials(connection, TABLE)["already"] == 1

    # Fallback dropped: the moved rows open under the new key alone.
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEY_FALLBACKS=[]):
        assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB
        assert ServiceAccount.objects.get(pk=sa.pk).credential_json == "sa-k"


@pytest.mark.django_db
def test_without_the_fallback_an_old_key_row_is_unreadable_not_corrupted():
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY):
        cred = UserCredential.objects.create(
            user=get_user_model().objects.create_user(email="lost@dimagi.com"),
            blob_encrypted=BLOB,
            token_prefix="sk-ant-oat01-ab",
        )
    before = _raw_blob(cred.pk)
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY):
        assert field_keys.reencrypt_user_credentials(connection, TABLE)["unreadable"] == 1
    assert _raw_blob(cred.pk) == before


@pytest.mark.django_db
def test_legacy_rows_survive_secret_key_rotation_via_secret_key_fallbacks():
    cred = _legacy_row()  # written under the pre-#956 SECRET_KEY scheme, never moved
    sa = ServiceAccount.objects.create(
        name="old",
        credential_type="api_key",
        credential_encrypted=field_keys.legacy_token_fernet().encrypt(b"k").decode(),
    )
    from django.conf import settings

    old_secret = settings.SECRET_KEY
    with override_settings(SECRET_KEY="rotated", SECRET_KEY_FALLBACKS=[old_secret]):
        assert UserCredential.objects.get(pk=cred.pk).blob_encrypted == BLOB
        assert ServiceAccount.objects.get(pk=sa.pk).credential_json == "k"
        assert field_keys.reencrypt_user_credentials(connection, TABLE)["moved"] == 1
