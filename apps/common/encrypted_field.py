"""The encrypted text column: ``UserCredential.blob_encrypted``.

Replaces django-cryptography-django5 (no release since 2024) with the same stored
format on top of ``cryptography``, so rows need no migration and either version
of the code reads what the other wrote:

    0x80 | timestamp (8 bytes, big-endian) | IV (16) | AES-256-CBC ciphertext | HMAC-SHA256 (32)

The HMAC covers everything before it and is checked before anything is decrypted.
The plaintext is a pickled ``str``, which is what the old package wrote; it is
read with an unpickler that refuses every class and function, so it can only ever
produce plain data.

Key choice (current key, then the legacy one) lives in ``field_keys``.
"""

from __future__ import annotations

import io
import os
import pickle
import struct
import time

from cryptography.exceptions import InvalidSignature
from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.hmac import HMAC
from django.db import models

_VERSION = b"\x80"
_HEADER = struct.Struct(">cQ")
_IV_SIZE = 16
_MAC_SIZE = 32


class FieldCipher:
    """Encrypt-then-MAC with separate AES and HMAC keys."""

    def __init__(self, aes_key: bytes, hmac_key: bytes) -> None:
        self._aes_key = aes_key
        self._hmac_key = hmac_key

    def _mac(self, payload: bytes) -> HMAC:
        mac = HMAC(self._hmac_key, hashes.SHA256())
        mac.update(payload)
        return mac

    def encrypt(self, data: bytes) -> bytes:
        iv = os.urandom(_IV_SIZE)
        padder = padding.PKCS7(algorithms.AES.block_size).padder()
        padded = padder.update(data) + padder.finalize()
        encryptor = Cipher(algorithms.AES(self._aes_key), modes.CBC(iv)).encryptor()
        ciphertext = encryptor.update(padded) + encryptor.finalize()
        payload = _HEADER.pack(_VERSION, int(time.time())) + iv + ciphertext
        return payload + self._mac(payload).finalize()

    def decrypt(self, data: bytes) -> bytes:
        """The plaintext, or ``InvalidToken`` if it was not written under these keys."""
        if len(data) < _HEADER.size + _IV_SIZE + _MAC_SIZE or data[:1] != _VERSION:
            raise InvalidToken
        payload, mac = data[:-_MAC_SIZE], data[-_MAC_SIZE:]
        try:
            self._mac(payload).verify(mac)
        except InvalidSignature as err:
            raise InvalidToken from err
        body = payload[_HEADER.size :]
        iv, ciphertext = body[:_IV_SIZE], body[_IV_SIZE:]
        decryptor = Cipher(algorithms.AES(self._aes_key), modes.CBC(iv)).decryptor()
        unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
        try:
            padded = decryptor.update(ciphertext) + decryptor.finalize()
            return unpadder.update(padded) + unpadder.finalize()
        except ValueError as err:
            raise InvalidToken from err


class _PlainDataUnpickler(pickle.Unpickler):
    def find_class(self, module_name: str, global_name: str):
        raise pickle.UnpicklingError(f"refusing to load {module_name}.{global_name}")


class EncryptedTextField(models.TextField):
    """Text encrypted at rest in a binary column. Only ``isnull`` can be queried."""

    description = "Encrypted text"

    def get_internal_type(self) -> str:
        return "BinaryField"

    def get_lookup(self, lookup_name):
        return super().get_lookup(lookup_name) if lookup_name == "isnull" else None

    def get_transform(self, lookup_name):
        return None

    def get_db_prep_value(self, value, connection, prepared=False):
        from apps.common.field_keys import encrypt_blob

        value = super().get_db_prep_value(value, connection, prepared)
        if value is None:
            return None
        return connection.Database.Binary(encrypt_blob(pickle.dumps(value)))

    def from_db_value(self, value, expression, connection):
        from apps.common.field_keys import decrypt_blob

        if value is None:
            return None
        return _PlainDataUnpickler(io.BytesIO(decrypt_blob(bytes(value)))).load()
