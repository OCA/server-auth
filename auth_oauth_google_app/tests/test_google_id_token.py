# Copyright 2026 mytime.click
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import time
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa

from odoo.tests import BaseCase, tagged

from .. import google_id_token
from . import token_fixtures as fx


@tagged("post_install", "-at_install")
class TestGoogleIdToken(BaseCase):
    def setUp(self):
        super().setUp()
        google_id_token._cache.update(keys={}, expires=0.0, fetched=0.0)
        patcher = patch.object(
            google_id_token, "_fetch_keys", side_effect=fx.fetch_keys
        )
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)

    def verify(self, token):
        return google_id_token.verify(token, [fx.AUDIENCE])

    def test_valid_token(self):
        claims = self.verify(fx.make_token())
        self.assertEqual(claims["sub"], "1234567890")
        self.assertEqual(claims["email"], "anna@example.com")

    def test_keys_are_cached(self):
        self.verify(fx.make_token())
        self.verify(fx.make_token())
        self.assertEqual(self.fetch.call_count, 1)

    def test_rejected(self):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = int(time.time())
        tokens = {
            "signed by another key": fx.make_token(private_key=other_key),
            "unknown key id": fx.make_token(kid="other"),
            "other algorithm": fx.make_token(alg="HS256"),
            "other audience": fx.make_token(aud="someone-else"),
            "other issuer": fx.make_token(iss="https://evil.example.com"),
            "expired": fx.make_token(exp=now - 3600),
            "no expiry": fx.make_token(exp=None),
            "no subject": fx.make_token(sub=None),
            "garbage": "not-a-token",
            "bad base64": "a.b.c",
        }
        for case, token in tokens.items():
            with self.subTest(case), self.assertRaises(google_id_token.TokenError):
                self.verify(token)

    def test_tampered_payload(self):
        header, _payload, signature = fx.make_token().split(".")
        _header, payload, _signature = fx.make_token(sub="someone-else").split(".")
        with self.assertRaises(google_id_token.TokenError):
            self.verify(f"{header}.{payload}.{signature}")
