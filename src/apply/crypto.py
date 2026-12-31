from __future__ import annotations

import json

from cryptography.fernet import Fernet, InvalidToken


class InvalidKeyError(Exception):
    """The configured secret key is not a valid Fernet key."""


class DecryptError(Exception):
    """The token could not be decrypted (wrong key or corrupted data)."""


class SecretBox:
    """Encrypts small JSON documents with a Fernet key."""

    def __init__(self, fernet: Fernet) -> None:
        self._fernet = fernet

    @classmethod
    def from_key(cls, key: str) -> "SecretBox":
        try:
            return cls(Fernet(key.strip().encode("ascii")))
        except (ValueError, TypeError, UnicodeEncodeError) as error:
            raise InvalidKeyError("APPLY_SECRET_KEY is not a valid Fernet key") from error

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode("ascii")

    def encrypt_json(self, value: dict) -> bytes:
        return self._fernet.encrypt(json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def decrypt_json(self, token: bytes) -> dict:
        try:
            return json.loads(self._fernet.decrypt(token).decode("utf-8"))
        except (InvalidToken, ValueError) as error:
            raise DecryptError("could not decrypt stored data") from error
