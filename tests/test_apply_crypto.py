from __future__ import annotations

import unittest

from src.apply.crypto import DecryptError, InvalidKeyError, SecretBox


class SecretBoxTests(unittest.TestCase):
    def test_round_trip_unicode(self) -> None:
        box = SecretBox.from_key(SecretBox.generate_key())
        token = box.encrypt_json({"full_name": "Zoë Brühl"})
        self.assertNotIn("Brühl".encode("utf-8"), token)
        self.assertEqual(box.decrypt_json(token), {"full_name": "Zoë Brühl"})

    def test_bad_key_rejected(self) -> None:
        for key in ("", "not-a-key"):
            with self.assertRaises(InvalidKeyError):
                SecretBox.from_key(key)

    def test_other_key_cannot_decrypt(self) -> None:
        token = SecretBox.from_key(SecretBox.generate_key()).encrypt_json({"a": "b"})
        with self.assertRaises(DecryptError):
            SecretBox.from_key(SecretBox.generate_key()).decrypt_json(token)
