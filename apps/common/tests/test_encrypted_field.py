"""EncryptedTextField keeps the stored format of the package it replaced."""

import io
import os
import pickle

import pytest
from cryptography.fernet import InvalidToken
from django.db import connection
from django.test import override_settings

from apps.common import field_keys
from apps.common.encrypted_field import EncryptedTextField, FieldCipher, _PlainDataUnpickler

TEXT = "not a real credential é"
# Written by django-cryptography-django5 2.2 under the two keys in `fixture_keys`.
WRITTEN_BY_OLD_PACKAGE = bytes.fromhex(
    "80000000006b20471140879fa4d5a6aa1b8262e17d4df7f89927faaf8d52a259a3cb3e3919a16325"
    "6bff6d379f0220821d1df94fd4216d33fa5f21acedb32be41c5163b96498083f7a2c35e3707a07e5"
    "c0a4bd0f4872de20851c9fe7cde884b06f92415efa41fc6165"
)
WRITTEN_BY_OLD_PACKAGE_LEGACY_KEY = bytes.fromhex(
    "80000000006b2047116a97aeac41885e05c948c367586b9a5d8ea72aa7df20e39ca0885c1715d1f5"
    "5d9b6e15ff40cc795bfe75c1bf8980c6e54a7aafa1fca7fc46338d1c9f36a3e647d80c8835de3232"
    "4dc1ca96d1e6a19b38a529584c935db5496f0821464a270e39"
)


@pytest.fixture
def fixture_keys():
    with override_settings(
        SECRET_KEY="fixture-secret-key", FIELD_ENCRYPTION_KEY=b"fixture-field-key"
    ):
        yield


@pytest.mark.parametrize("stored", [WRITTEN_BY_OLD_PACKAGE, WRITTEN_BY_OLD_PACKAGE_LEGACY_KEY])
def test_reads_what_the_old_package_wrote(fixture_keys, stored):
    assert EncryptedTextField().from_db_value(stored, None, connection) == TEXT


def test_every_altered_byte_is_refused(fixture_keys):
    for i in range(len(WRITTEN_BY_OLD_PACKAGE)):
        altered = bytearray(WRITTEN_BY_OLD_PACKAGE)
        altered[i] ^= 1
        with pytest.raises(InvalidToken):
            field_keys.decrypt_blob(bytes(altered))
    for n in (0, 1, 56, len(WRITTEN_BY_OLD_PACKAGE) - 1):
        with pytest.raises(InvalidToken):
            field_keys.decrypt_blob(WRITTEN_BY_OLD_PACKAGE[:n])


@pytest.mark.parametrize("size", [0, 1, 15, 16, 17, 5000])
def test_round_trip(size):
    cipher = FieldCipher(os.urandom(32), os.urandom(32))
    data = os.urandom(size)
    assert cipher.decrypt(cipher.encrypt(data)) == data
    assert cipher.encrypt(data) != cipher.encrypt(data)


def test_stored_data_cannot_name_code():
    with pytest.raises(pickle.UnpicklingError):
        _PlainDataUnpickler(io.BytesIO(pickle.dumps(os.system))).load()


def test_null_stays_null_and_the_value_cannot_be_queried():
    field = EncryptedTextField(null=True)
    assert field.get_db_prep_value(None, connection) is None
    assert field.from_db_value(None, None, connection) is None
    assert field.get_lookup("exact") is None
    assert field.get_lookup("isnull") is not None
