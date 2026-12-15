"""Service-account credentials at rest are keyed from FIELD_ENCRYPTION_KEY.

Rows under the legacy SECRET_KEY key still open."""

import pytest
from cryptography.fernet import InvalidToken
from django.test import override_settings

from apps.common import field_keys
from apps.service_accounts.encryption import decrypt, encrypt
from apps.service_accounts.models import ServiceAccount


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
        sa = ServiceAccount.objects.create(
            name="drive", credential_type="api_key", credential_encrypted=encrypt("sa-k")
        )

    # New key, old one as a fallback: the row still reads, and re-keying moves it.
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEY_FALLBACKS=[OLD_KEY]):
        assert ServiceAccount.objects.get(pk=sa.pk).credential_json == "sa-k"
        assert field_keys.reencrypt_service_accounts(ServiceAccount)["moved"] == 1
        assert field_keys.reencrypt_service_accounts(ServiceAccount)["already"] == 1

    # Fallback dropped: the moved row opens under the new key alone.
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEY_FALLBACKS=[]):
        assert ServiceAccount.objects.get(pk=sa.pk).credential_json == "sa-k"


@pytest.mark.django_db
def test_without_the_fallback_an_old_key_row_is_unreadable_not_corrupted():
    with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY):
        sa = ServiceAccount.objects.create(
            name="lost", credential_type="api_key", credential_encrypted=encrypt("sa-k")
        )
    before = ServiceAccount.objects.get(pk=sa.pk).credential_encrypted
    with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY):
        assert field_keys.reencrypt_service_accounts(ServiceAccount)["unreadable"] == 1
    assert ServiceAccount.objects.get(pk=sa.pk).credential_encrypted == before


@pytest.mark.django_db
def test_legacy_rows_survive_secret_key_rotation_via_secret_key_fallbacks():
    sa = ServiceAccount.objects.create(
        name="old",
        credential_type="api_key",
        credential_encrypted=field_keys.legacy_token_fernet().encrypt(b"k").decode(),
    )
    from django.conf import settings

    old_secret = settings.SECRET_KEY
    with override_settings(SECRET_KEY="rotated", SECRET_KEY_FALLBACKS=[old_secret]):
        assert ServiceAccount.objects.get(pk=sa.pk).credential_json == "k"
        assert field_keys.reencrypt_service_accounts(ServiceAccount)["moved"] == 1
